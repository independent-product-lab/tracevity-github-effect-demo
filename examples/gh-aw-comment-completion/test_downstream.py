"""Exercise the emitted downstream command with in-memory native artifact ZIPs."""

import base64
import contextlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import downstream as runner
import select_request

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
    def test_compiler_145_requires_registered_bytes_and_exact_origin(self):
        repo, path = runner.SMOKE_WORKFLOW
        newer = LOCK.replace(b"v1.4.2", b"v1.4.5").replace(
            runner.SETUP.encode(), runner.SMOKE_145_SETUP.encode()
        )
        self.assertEqual(runner.pinned_create_compiler(LOCK), "v1.4.2")
        self.assertFalse(runner.pinned_create_profile(newer, repo, path))
        with patch.object(runner, "registered_lock", return_value=True) as registered:
            self.assertEqual(runner.pinned_create_compiler(newer, repo, path), "v1.4.5")
            registered.assert_called_once_with(repo, path, runner.sha256(newer))
            self.assertFalse(runner.pinned_create_profile(newer, "other/repo", path))
            self.assertFalse(runner.pinned_create_profile(newer, repo, LOCK_PATH))
            self.assertFalse(runner.pinned_create_profile(newer.replace(
                runner.SMOKE_145_SETUP.encode(), runner.SETUP.encode()
            ), repo, path))
            self.assertFalse(runner.pinned_create_profile(newer.replace(
                b"v1.4.5", b"v1.4.6"
            ), repo, path))

    def test_unreadable_compiled_profile_remains_unsupported(self):
        self.assertFalse(runner.pinned_create_profile(b""))
        self.assertFalse(runner.pinned_create_profile(b"not metadata"))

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
                    f"Build report for run {RUN} on PR #{PR}\n\nThe report text is dynamic."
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
        self.expected = json.loads((FIXTURES / "expected-request.json").read_bytes())
        self.expected.update(workflow=LOCK_PATH, claim_scope="fresh_destination")
        self.env = {
            "TRUSTED_EXPECTATION_JSON": json.dumps(self.expected),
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

    def test_compiled_job_selects_verified_fresh_policy(self):
        self.assertIn("    if: ${{ always() }}", JOB)
        self.assertIn(
            "    needs:\n      - agent\n      - safe_outputs\n      - select_request\n",
            JOB,
        )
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
        self.assertIn("examples/gh-aw-comment-completion/check_comment.py", step)
        self.assertIn(
            '--run-url "https://github.com/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID"',
            step,
        )
        self.assertIn('--reviewed-lock "${workflow_lock%@*}"', step)
        self.assertIn(
            '--policy fresh --producer-origin provider --output "$RUNNER_TEMP/comment-checks"',
            step,
        )
        self.assertIn("path: ${{ steps.completion.outputs.decision_dir }}", JOB)
        self.assertIn("--allow-tool safeoutputs", LOCK.decode())
        self.assertNotIn("GH_AW_MCP_CLI_SERVERS_LIST", LOCK.decode())

    def run_adapter(self, verdict, code, *, wrong=False, reads=1):
        report = self.root / "completion-report.json"
        summary = Path(self.env["GITHUB_STEP_SUMMARY"])
        saved = "status-comment.json" if wrong else "result-comment.json"
        with (
            patch.dict(os.environ, self.env, clear=True),
            contextlib.chdir(self.root),
            patch.object(runner, "api", side_effect=self.api),
            patch.object(
                runner,
                "authenticated_comment",
                return_value=(FIXTURES / saved).read_bytes(),
            ) as get,
        ):
            args = [
                "--workflow-task",
                "--github-read",
                "--out",
                str(report),
                "--summary",
                str(summary),
            ]
            self.assertEqual(runner.main(args), code)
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

    def test_workflow_task_positive(self):
        self.run_adapter("ESTABLISHED", 0)

    def test_workflow_task_wrong_same_pr(self):
        report = self.run_adapter("CONTRADICTORY", 2, wrong=True)
        self.assertIn("WRONG_COMMENT", report["reasons"])

    def test_expired_artifact_after_failed_create(self):
        self.env["SAFE_OUTPUTS_STATE"] = "failure"
        self.archives[1]["expired"] = True
        self.run_adapter("ACQUISITION_UNAVAILABLE", 3, reads=0)

    def test_no_cross_attempt_fallback(self):
        self.jobs[0]["run_attempt"] = 2
        self.run_adapter("MISSING_EVIDENCE", 3, reads=0)

    def test_artifact_name_collision(self):
        self.archives.append(dict(self.archives[0], id=99))
        self.run_adapter("MISSING_EVIDENCE", 3, reads=0)

    def test_trusted_expectation_fails_before_any_read(self):
        cases = [
            ({"EXPECTED_PR": ""}, "MISSING_EVIDENCE", 3),
            ({"EXPECTED_PR": "3.7"}, "INVALID_INPUT", 4),
            ({"TRUSTED_EXPECTATION_JSON": ""}, "MISSING_EVIDENCE", 3),
            (
                {"TRUSTED_EXPECTATION_JSON": "", "SELECTION_STATUS": "AMBIGUOUS"},
                "AMBIGUOUS",
                3,
            ),
            (
                {"TRUSTED_EXPECTATION_JSON": "", "SELECTION_STATUS": "INVALID"},
                "INVALID_INPUT",
                4,
            ),
            (
                {"TRUSTED_EXPECTATION_JSON": "", "SELECTION_STATUS": "UNAVAILABLE"},
                "ACQUISITION_UNAVAILABLE",
                3,
            ),
            (
                {"TRUSTED_EXPECTATION_JSON": '{"repository":1,"repository":2}'},
                "INVALID_INPUT",
                4,
            ),
        ]
        for field, value in (
            ("pr", PR + 1),
            ("workflow", ".github/workflows/other.lock.yml"),
            ("repository", "other/repo"),
            ("run_id", "1"),
            ("last_attempt", 2),
            ("operation", "update"),
        ):
            cases.append(
                (
                    {
                        "TRUSTED_EXPECTATION_JSON": json.dumps(
                            dict(self.expected, **{field: value})
                        )
                    },
                    "CONTRADICTORY",
                    2,
                )
            )
        for selector, state in (
            ({"request_body_sha256": "1" * 64}, "AMBIGUOUS"),
            ({"tool_call_id": None}, "MISSING_EVIDENCE"),
        ):
            cases.append(
                (
                    {
                        "TRUSTED_EXPECTATION_JSON": json.dumps(
                            {**self.expected, **selector}
                        )
                    },
                    state,
                    3,
                )
            )
        for changes, state, code in cases:
            with self.subTest(changes=changes), patch.dict(self.env, changes):
                result = self.run_adapter(state, code, reads=0)
                self.assertTrue(result["next_evidence"])
                self.assertEqual(self.reads, [])

    def test_invalid_local_arguments_produce_both_outputs(self):
        output, summary = self.root / "report.json", self.root / "summary.md"
        with patch.object(runner, "api") as api:
            code = runner.main(
                [
                    "--expect",
                    "a.json",
                    "--workflow-task",
                    "--github-read",
                    "--out",
                    str(output),
                    "--summary",
                    str(summary),
                ]
            )
            api.assert_not_called()
        report = json.loads(output.read_bytes())
        self.assertEqual((code, report["verdict"]), (4, "INVALID_INPUT"))
        self.assertIn(report["allowed_claim"], summary.read_text())

    def test_dynamic_original_nomination_and_static_handoffs(self):
        output = self.root / "job-output"
        self.env["GITHUB_OUTPUT"] = str(output)
        marker = f"Build report for run {RUN} on PR #{PR}"
        with (
            patch.dict(os.environ, self.env, clear=True),
            patch.object(runner, "api", side_effect=self.api),
        ):
            for mode, value, field in [
                ("--marker", marker, "tool_call_id"),
                ("--tool-call-id", self.expected["tool_call_id"], "tool_call_id"),
                ("--request-body-sha256", "a" * 64, "request_body_sha256"),
            ]:
                output.unlink(missing_ok=True)
                self.reads.clear()
                self.assertEqual(select_request.main([mode, value]), 0)
                lines = output.read_text().splitlines()
                chosen = json.loads(lines[1].split("=", 1)[1])
                self.assertEqual(lines[0], "selection_status=SELECTED")
                self.assertEqual(
                    chosen[field],
                    "a" * 64
                    if field == "request_body_sha256"
                    else self.expected["tool_call_id"],
                )
                self.assertEqual(chosen["last_attempt"], 1)
                self.assertFalse(
                    any("issues/comments" in r or "/11/zip" in r for r in self.reads)
                )
                self.assertEqual(bool(self.reads), mode == "--marker")
            for count, status in ((0, "MISSING"), (2, "AMBIGUOUS")):
                with self.subTest(count=count):
                    source = json.loads(
                        (FIXTURES / "agent-session.jsonl").read_text().splitlines()[0]
                    )
                    matching = []
                    for n in range(count):
                        source["data"].update(toolCallId=f"bounded_call_{n}")
                        source["data"]["arguments"]["body"] = (
                            marker + "\nUnique report " + str(n)
                        )
                        matching.append(json.dumps(source))
                    blob = zip_rows({"agent-session.jsonl": "\n".join(matching)})
                    self.blobs[10] = blob
                    self.archives[0].update(
                        digest="sha256:" + runner.sha256(blob), size_in_bytes=len(blob)
                    )
                    output.unlink()
                    self.assertEqual(select_request.main(["--marker", marker]), 3)
                    self.assertEqual(
                        output.read_text().splitlines(),
                        [f"selection_status={status}", "expectation_json="],
                    )

    def test_local_artifact_and_comment_get_use_same_gh_authentication(self):
        with patch.object(runner.subprocess, "run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = b"{}"
            path = "repos/example/private/actions/runs/1"
            dest = "repos/example/private/issues/comments/2"
            self.assertEqual(runner.api(path), {})
            self.assertEqual(
                runner.authenticated_comment("https://api.github.com/" + dest), b"{}"
            )
            self.assertEqual(
                [call.args[0] for call in run.call_args_list],
                [
                    ["gh", "api", "--hostname", "github.com", "--method", "GET", p]
                    for p in (path, dest)
                ],
            )

    def test_corrupt_archive(self):
        self.archives[0]["digest"] = "sha256:" + "0" * 64
        self.run_adapter("ACQUISITION_UNAVAILABLE", 3, reads=0)

    def test_unreviewed_producer(self):
        self.lock.write_bytes(LOCK + b"# local revision\n")
        self.run_adapter("UNSUPPORTED", 5, reads=0)


if __name__ == "__main__":
    unittest.main()
