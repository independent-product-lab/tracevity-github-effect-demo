import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import lifecycle
import test_downstream
from test_downstream import PR, RUN, REPO, HEAD, LOCK_PATH, LOCK
import verify

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


class OfficialCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.output = self.root / "reused-output"

    def command(self, *args):
        return [
            sys.executable,
            str(HERE / "check_comment.py"),
            *map(str, args),
            "--output",
            str(self.output),
        ]

    def call(self, *args, env=None):
        child = subprocess.run(
            self.command(*args), capture_output=True, text=True, env=env
        )
        return self.observe(child.stdout, child.returncode)

    def observe(self, stdout, code):
        result = json.loads(stdout.splitlines()[-1])
        folder = Path(result["invocation_dir"])
        d = Path(result["decision_dir"])
        receipt = read(folder / "checklist-action.json")
        self.assertEqual(
            (code, receipt["exit"], receipt["state"]),
            (result["checklist_exit"], code, result["state"]),
        )
        self.assertEqual(receipt["invocation_id"], result["invocation_id"])
        report = read(d / "completion-report.v1.json")
        audit = read(d / "acquisition.v1.json")
        note = (folder / "note.txt").read_text()
        self.assertEqual(note.splitlines()[0], (d / "note.md").read_text().splitlines()[0])
        horizon = report["expected"].get("last_attempt")
        if (code == 70 or horizon is None or report["verdict"] in ("INVALID_INPUT", "INTERNAL_ERROR")
                or "ATTEMPT_HORIZON_CHANGED" in report["reasons"]):
            prefix = "With attempt scope unverified, "
        elif audit.get("provider_as_of"):
            count = "the one attempt" if horizon == 1 else f"all {horizon} attempts"
            prefix = f"Across {count} GitHub reported as of {audit['provider_as_of']}, "
        elif report["verdict"] == "ESTABLISHED":
            prefix = f"Through attempt {horizon} in the supplied evidence (later attempts were not checked), "
        else:
            prefix = f"For supplied evidence declared through attempt {horizon}, "
        self.assertTrue(note.startswith(prefix), note)
        return result, report, audit, note

    def original(self, name):
        root = self.root / name
        root.mkdir()
        lifecycle.inputs(root, name)
        (root / "assignments.example.json").unlink()
        return root

    def test_offline_matrix(self):
        for name, _, reason, vc, dc, action in lifecycle.CASES:
            if name in (
                "body-required",
                "exact-body",
                "producer-origin",
                "saved-needs-fresh",
            ):
                continue
            with self.subTest(name=name):
                source = self.original(name)
                r, report, audit, note = self.call(
                    "--evidence-dir",
                    source,
                    "--saved-comment",
                    source / "destination.json",
                    "--policy",
                    "historical",
                )
                self.assertEqual(
                    (
                        r["verifier_exit"],
                        r["consumer_exit"],
                        r["checklist_exit"],
                        r["action"],
                    ),
                    (vc, dc, dc, action),
                )
                self.assertIn(reason, report["reasons"])
                self.assertEqual(audit["destination_gets"], [])
                if vc == 0:
                    self.assertIn("Through attempt", note.splitlines()[0])
                if name in ("terminal-missing", "acknowledged-queue"):
                    self.assertIn("safe-outputs-items/safe-output-items.jsonl", note)
                if name == "wrong-same-pr":
                    self.assertIn("7328433959", note)

    def test_policy_and_destination_order(self):
        source = self.original("intended")
        dest = source / "destination.json"
        valid = read(source / "result-comment.json")
        other = read(source / "status-comment.json")
        for obj, policy, extra, expected in [
            ([other, valid], "historical", [], 0),
            ([valid, other], "historical", [], 0),
            (valid, "fresh", [], 3),
            (valid, "historical", ["--producer-origin", "provider"], 3),
            (valid, "historical", ["--require-exact-content"], 3),
        ]:
            dest.write_text(json.dumps(obj))
            r, _, a, _ = self.call(
                "--evidence-dir",
                source,
                "--saved-comment",
                dest,
                "--policy",
                policy,
                *extra,
            )
            self.assertEqual(r["checklist_exit"], expected)
            self.assertEqual(a["destination_gets"], [])
        body = self.root / "expected-body"
        body.write_text("independently specified complete text\n")
        for actual, expected in [(body.read_text(), 0), ("different text", 2)]:
            dest.write_text(json.dumps({**valid, "body": actual}))
            r, report, _, _ = self.call(
                "--evidence-dir",
                source,
                "--saved-comment",
                dest,
                "--policy",
                "historical",
                "--expected-body-file",
                body,
            )
            self.assertEqual(r["checklist_exit"], expected)
            self.assertEqual("exact_content" in report["checked"], expected == 0)

    def test_understated_horizon_and_reused_session(self):
        source = self.original("intended")
        (source / "attempt-2").mkdir()
        a = self.call("--evidence-dir", source, "--policy", "historical")
        self.assertEqual(
            (a[0]["checklist_exit"], a[1]["reasons"], a[2]["destination_gets"]),
            (3, ["ATTEMPT_HORIZON_CHANGED"], []),
        )
        (source / "attempt-2").rmdir()
        (source / "run.json").write_text(
            json.dumps(
                {
                    "run_attempt": 2,
                    "run_id": RUN,
                    "workflow": read(source / "expected-request.json")["workflow"],
                    "repository": REPO,
                }
            )
        )
        r = self.call("--evidence-dir", source, "--policy", "historical")
        self.assertEqual(r[1]["reasons"], ["ATTEMPT_HORIZON_CHANGED"])
        (source / "run.json").unlink()
        b = read(source / "run-evidence.json")
        s = read(source / "expected-request.json")
        s["last_attempt"] = 2
        b["attempts"].append({**b["attempts"][0], "number": 2})
        (source / "run-evidence.json").write_text(json.dumps(b))
        (source / "expected-request.json").write_text(json.dumps(s))
        r = self.call("--evidence-dir", source, "--policy", "historical")
        self.assertEqual(r[1]["reasons"], ["REUSED_ORIGINAL_SESSION"])

    def test_actual_post_report_failure_and_reused_root(self):
        source = self.original("intended")
        args = (
            "--evidence-dir",
            source,
            "--saved-comment",
            source / "destination.json",
            "--policy",
            "historical",
        )
        good = self.call(*args)[0]
        prior = set(self.output.iterdir())
        p = subprocess.Popen(
            self.command(*args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            for _ in range(2000):
                dirs = set(self.output.iterdir()) - prior
                if dirs and (next(iter(dirs)) / "decision").is_dir():
                    (next(iter(dirs)) / "decision" / "detail.md").mkdir()
                    break
                time.sleep(0.001)
            else:
                self.fail("Could not arrange real unwritable summary path")
            stdout, stderr = p.communicate(timeout=20)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
        bad, report, _, note = self.observe(stdout, p.returncode)
        self.assertEqual(
            (
                report["verdict"],
                report["exit_code"],
                bad["verifier_exit"],
                bad["consumer_exit"],
                bad["checklist_exit"],
                bad["state"],
            ),
            ("ESTABLISHED", 0, 70, 70, 70, "OPEN"),
        )
        self.assertNotEqual(good["invocation_id"], bad["invocation_id"])
        self.assertIn("could not authorize", note)
        detail_dir = Path(bad["decision_dir"])
        fault_note = (detail_dir / "note.md").read_text()
        self.assertNotIn("](detail.md)", fault_note)
        self.assertIn("did not produce a detailed summary", fault_note)
        targets = re.findall(r"\[[^\]]+\]\(([^)]+)\)", fault_note)
        self.assertEqual(targets, ["completion-report.v1.json"])
        self.assertTrue(all((detail_dir / name).is_file() for name in targets))
        self.assertEqual(
            read(Path(good["invocation_dir"]) / "release-checklist.json")["state"],
            "ADVANCED",
        )

    def test_provider_horizon_changes_after_exact_get(self):
        fx = test_downstream.RunnerTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        route = self.root / "responses"
        route.mkdir()

        def put(key, raw):
            (route / verify.digest(key.encode())).write_bytes(
                raw if isinstance(raw, bytes) else json.dumps(raw).encode()
            )

        base = f"repos/{REPO}/actions/runs/{RUN}"
        for path in [
            base,
            f"repos/{REPO}/contents/{LOCK_PATH}?ref={HEAD}",
            base + "/artifacts?per_page=100&page=1",
            base + "/attempts/1/jobs?per_page=100&page=1",
        ]:
            put(path, fx.api(path))
        for k, blob in fx.blobs.items():
            put(f"repos/{REPO}/actions/artifacts/{k}/zip", blob)
        cid = read(HERE / "fixtures/result-comment.json")["id"]
        put(
            f"repos/{REPO}/issues/comments/{cid}",
            read(HERE / "fixtures/result-comment.json"),
        )
        lock = self.root / "producer.lock.yml"
        lock.write_bytes(LOCK)
        exe = route / "gh"
        exe.write_text("""#!/usr/bin/env python3
import hashlib,json,os,pathlib,sys
r=pathlib.Path(__file__).parent
path=sys.argv[-1];log=r/'seen';seen=log.read_text().splitlines() if log.exists() else []
with log.open('a') as f:f.write(path+'\\n')
assert '--method' in sys.argv and sys.argv[sys.argv.index('--method')+1]=='GET'
raw=(r/hashlib.sha256(path.encode()).hexdigest()).read_bytes()
if path==os.environ['QUALIFICATION_RUN'] and ((os.getenv('QUALIFICATION_DRIFT') and any('/issues/comments/' in k for k in seen)) or (os.getenv('QUALIFICATION_QUEUE_DRIFT') and seen.count(path) >= 2)):
 x=json.loads(raw);x['run_attempt']=2;raw=json.dumps(x).encode()
sys.stdout.buffer.write(raw)
""")
        exe.chmod(0o755)
        cfg = {
            **os.environ,
            "PATH": str(route) + os.pathsep + os.environ["PATH"],
            "QUALIFICATION_RUN": base,
        }
        call_id = read(HERE / "fixtures/expected-request.json")["tool_call_id"]
        for flags, reason in [
            (["--tool-call-id", call_id], "EXPECTED_PR_REQUIRED"),
            (["--pr", str(PR)], "ORIGINAL_SELECTOR_REQUIRED"),
        ]:
            (route / "seen").unlink(missing_ok=True)
            r, report, audit, note = self.call(
                "--run-url",
                f"https://github.com/{REPO}/actions/runs/{RUN}",
                "--reviewed-lock",
                lock,
                *flags,
                env=cfg,
            )
            self.assertEqual(
                (r["checklist_exit"], audit["destination_gets"]), (3, []), report
            )
            self.assertIn(reason, report["reasons"])
            self.assertIn(call_id, note)
            self.assertFalse(
                any(
                    "/issues/comments/" in x
                    for x in (route / "seen").read_text().splitlines()
                )
            )
        # A legitimate assignment can resolve the run's PR during discovery but may never
        # turn a request listing into a fresh comment read or checklist advancement.
        handoff = self.root / "assigned-handoff.json"
        handoff.write_text(json.dumps({
            "schema_version": "tracevity-task-handoff.v1", "repository": REPO, "pr": PR,
            "run_id": str(RUN), "attempt": 1, "workflow": LOCK_PATH, "workflow_sha": HEAD,
            "reviewed_lock_sha256": verify.digest(LOCK), "operation": "create",
            "object": "github.issue_comment", "assignment": {"kind": "first_line_marker", "value": "Assigned task"},
            "selection_status": "SELECTED", "original_tool_call_id": call_id,
        }))
        for flag, expected in [([], 0), (["--list-requests"], 3)]:
            (route / "seen").unlink(missing_ok=True)
            result, report, audit, note = self.call(
                "--run-url", f"https://github.com/{REPO}/actions/runs/{RUN}", "--reviewed-lock", lock,
                "--task-handoff", handoff, *flag, env=cfg)
            self.assertEqual(result["checklist_exit"], expected, report)
            comments = [p for p in (route / "seen").read_text().splitlines() if "/issues/comments/" in p]
            self.assertEqual(len(comments), int(not flag))
            if flag:
                self.assertEqual((result["state"], audit["destination_gets"]), ("OPEN", []))
                self.assertEqual(report["reasons"], ["ORIGINAL_SELECTOR_REQUIRED"])
                self.assertIn(call_id, note)
        for drift, code in [(False, 0), (True, 3)]:
            (route / "seen").unlink(missing_ok=True)
            env = dict(cfg)
            if drift:
                env["QUALIFICATION_DRIFT"] = "1"
            r, report, audit, _ = self.call(
                "--run-url",
                f"https://github.com/{REPO}/actions/runs/{RUN}",
                "--tool-call-id",
                call_id,
                "--pr",
                PR,
                "--reviewed-lock",
                lock,
                "--producer-origin",
                "provider",
                env=env,
            )
            self.assertEqual(r["checklist_exit"], code, report)
            self.assertEqual(len(audit["destination_gets"]), 1)
            self.assertEqual((route / "seen").read_text().splitlines()[-1], base)
            if drift:
                self.assertEqual(report["reasons"], ["ATTEMPT_HORIZON_CHANGED"])
        jobs_path = base + "/attempts/1/jobs?per_page=100&page=1"
        queue_jobs = fx.api(jobs_path)
        for job in queue_jobs["jobs"]:
            if job["name"] == "safe_outputs":
                job.update(status="in_progress", conclusion=None, steps=[])
        put(jobs_path, queue_jobs)
        artifacts_path = base + "/artifacts?per_page=100&page=1"
        queue_artifacts = fx.api(artifacts_path)
        queue_artifacts["artifacts"] = [row for row in queue_artifacts["artifacts"] if row["name"] == "agent"]
        queue_artifacts["total_count"] = len(queue_artifacts["artifacts"])
        put(artifacts_path, queue_artifacts)
        for drift in (False, True):
            (route / "seen").unlink(missing_ok=True)
            env = dict(cfg)
            if drift:
                env["QUALIFICATION_QUEUE_DRIFT"] = "1"
            r, report, audit, note = self.call(
                "--run-url", f"https://github.com/{REPO}/actions/runs/{RUN}",
                "--tool-call-id", call_id, "--pr", PR, "--reviewed-lock", lock,
                "--producer-origin", "provider", env=env,
            )
            self.assertEqual((r["checklist_exit"], audit["destination_gets"]), (3, []))
            self.assertEqual(report["reasons"], ["ATTEMPT_HORIZON_CHANGED" if drift else "QUEUED_ACKNOWLEDGED"])
            self.assertEqual(bool(audit.get("provider_as_of")), not drift)
            self.assertEqual(note.startswith("Across the one attempt GitHub reported as of "), not drift)



if __name__ == "__main__":
    unittest.main()
