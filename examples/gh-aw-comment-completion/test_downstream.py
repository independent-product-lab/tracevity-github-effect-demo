"""Exercise the emitted downstream command with in-memory native artifact ZIPs."""

import base64
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import downstream as runner
import verify

HERE = Path(__file__).resolve().parent
LOCK_PATH = ".github/workflows/comment-producer.lock.yml"
LOCK = (HERE / "consumer" / LOCK_PATH).read_bytes()
JOB = LOCK.decode().split("\n  verify_comment:\n")[1].split("\n  # ", 1)[0]
FIXTURES = HERE / "fixtures"
REPO = "github/gh-aw-firewall"
RUN = "46764076028"
PR = 12481
STAMP = "2026-12-01T23:06:56Z"
HEAD = "a" * 40


def zip_rows(members):
    result = io.BytesIO()
    with ZipFile(result, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return result.getvalue()


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lock = self.root / LOCK_PATH
        self.lock.parent.mkdir(parents=True)
        self.lock.write_bytes(LOCK)
        self.jobs = []
        self.archives = []
        self.blobs = {}
        self.reads = []
        for n, (asset, (job, upload, roles)) in enumerate(runner.FILES.items(), 10):
            members = {name: (FIXTURES / name).read_bytes() for name in roles.values()}
            if asset == "agent":
                rows = [
                    json.loads(line)
                    for line in members["agent-session.jsonl"].splitlines()
                ]
                rows[0]["data"]["arguments"]["body"] = (
                    f"Receipt check for run {RUN} on PR #{PR}."
                )
                members["agent-session.jsonl"] = b"".join(
                    json.dumps(r).encode() + b"\n" for r in rows
                )
            blob = zip_rows(members)
            self.blobs[n] = blob
            self.archives.append(
                {
                    "name": asset,
                    "workflow_run": {"id": int(RUN)},
                    "id": n,
                    "created_at": STAMP,
                    "size_in_bytes": len(blob),
                    "expired": False,
                    "digest": "sha256:" + runner.sha256(blob),
                }
            )
            self.jobs.append(
                {
                    "name": job,
                    "run_attempt": 1,
                    "status": "completed",
                    "conclusion": "success",
                    "steps": [
                        {
                            "name": upload,
                            "started_at": STAMP,
                            "completed_at": STAMP,
                            "conclusion": "success",
                        }
                    ],
                }
            )
        self.env = {
            "GITHUB_REPOSITORY": REPO,
            "GITHUB_RUN_ID": RUN,
            "GITHUB_RUN_ATTEMPT": "1",
            "EXPECTED_PR": str(PR),
            "GITHUB_WORKFLOW_REF": f"{REPO}/{LOCK_PATH}@refs/heads/main",
            "GITHUB_WORKFLOW_SHA": HEAD,
            "RUNNER_TEMP": str(self.root),
            "GITHUB_STEP_SUMMARY": str(self.root / "summary.md"),
            "SAFE_OUTPUTS_STATE": "success",
        }

    def api(self, url, *, binary=False):
        self.reads.append(url)
        prefix = f"repos/{REPO}"
        base = f"{prefix}/actions/runs/{RUN}"
        if url == base:
            return {
                "id": int(RUN),
                "path": LOCK_PATH,
                "run_attempt": 1,
                "head_sha": HEAD,
                "repository": {"full_name": REPO},
            }
        if url == f"{prefix}/contents/{LOCK_PATH}?ref={HEAD}":
            return {"content": base64.b64encode(LOCK).decode()}
        if url == base + "/artifacts?per_page=100&page=1":
            return {"total_count": len(self.archives), "artifacts": self.archives}
        if url == base + "/attempts/1/jobs?per_page=100&page=1":
            return {"total_count": len(self.jobs), "jobs": self.jobs}
        match = re.fullmatch(re.escape(prefix) + r"/actions/artifacts/(\d+)/zip", url)
        if match and binary:
            return self.blobs[int(match[1])]
        self.fail(f"Unexpected API operation {url}")

    def run_emitted(self, verdict, code, *, wrong=False, reads=1):
        self.assertIn("    if: ${{ always() }}", JOB)
        self.assertIn("    needs:\n      - agent\n      - safe_outputs\n", JOB)
        self.assertIn(
            "ref: ${{ github.event.pull_request.base.sha || github.workflow_sha }}", JOB
        )
        permissions = JOB.split("    permissions:\n")[1].split("    timeout-minutes:")[
            0
        ]
        self.assertEqual(
            re.findall(r"^      ([\w-]+): (\w+)", permissions, re.M),
            [("actions", "read"), ("contents", "read"), ("issues", "read")],
        )
        self.assertNotIn("continue-on-error:", JOB)
        self.assertIn(
            "      - name: Preserve the agent's completion report\n        if: ${{ always() }}",
            JOB,
        )
        step = JOB.split("        id: completion\n        run: |\n")[1].split(
            "\n        env:"
        )[0]
        report = self.root / "completion-report.json"
        summary = Path(self.env["GITHUB_STEP_SUMMARY"])
        saved = "status-comment.json" if wrong else "result-comment.json"
        with (
            patch.dict(os.environ, self.env, clear=True),
            contextlib.chdir(self.root),
            patch.object(runner, "api", side_effect=self.api),
            patch.object(
                verify, "github_get", return_value=(FIXTURES / saved).read_bytes()
            ) as get,
        ):
            command = shlex.split(os.path.expandvars(step.replace("\\\n", " ")))
            self.assertEqual(
                command[:2],
                ["python3", "examples/gh-aw-comment-completion/downstream.py"],
            )
            self.assertEqual(runner.main(command[2:]), code)
        obj = json.loads(report.read_bytes())
        self.assertEqual((obj["verdict"], obj["exit_code"]), (verdict, code))
        self.assertIn(obj["allowed_claim"], summary.read_text())
        self.assertIn(obj["reasons"][0], summary.read_text())
        self.assertEqual(get.call_count, reads)
        if reads:
            get.assert_called_once_with(
                "https://api.github.com/repos/github/gh-aw-firewall/issues/comments/7328836108"
            )
        return obj

    def test_compiled_command_positive(self):
        self.run_emitted("ESTABLISHED", 0)

    def test_compiled_command_wrong_same_pr(self):
        report = self.run_emitted("CONTRADICTORY", 2, wrong=True)
        self.assertIn("WRONG_COMMENT", report["reasons"])

    def test_expired_artifact_after_failed_create(self):
        self.env["SAFE_OUTPUTS_STATE"] = "failure"
        self.archives[1]["expired"] = True
        self.run_emitted("ACQUISITION_UNAVAILABLE", 3, reads=0)

    def test_no_cross_attempt_fallback(self):
        self.jobs[0]["run_attempt"] = 2
        self.run_emitted("MISSING_EVIDENCE", 3, reads=0)

    def test_artifact_name_collision(self):
        self.archives.append(dict(self.archives[0], id=99))
        self.run_emitted("MISSING_EVIDENCE", 3, reads=0)

    def test_corrupt_archive(self):
        self.archives[0]["digest"] = "sha256:" + "0" * 64
        self.run_emitted("ACQUISITION_UNAVAILABLE", 3, reads=0)

    def test_unreviewed_producer(self):
        self.lock.write_bytes(LOCK + b"# local revision\n")
        self.run_emitted("UNSUPPORTED", 5, reads=0)


if __name__ == "__main__":
    unittest.main()
