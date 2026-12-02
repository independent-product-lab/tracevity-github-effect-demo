"""Process-bound decisions and the independent disposable checklist consumer."""

import argparse
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import decision
import offline
from validate_contract import decode, validate

F = offline.F
HERE = offline.HERE


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = os.environ.copy()
        for name in (
            "GITHUB_OUTPUT",
            "GITHUB_STEP_SUMMARY",
            "GH_TOKEN",
            "GITHUB_TOKEN",
        ):
            self.env.pop(name, None)

    def run_case(
        self, name, *, expect=None, comment=None, policy=(), bundle=None, env=None
    ):
        output = self.root / name
        command = [
            sys.executable,
            str(HERE / "decision.py"),
            "--expect",
            str(expect or F / "expected-request.json"),
            "--bundle",
            str(bundle or F / "run-evidence.json"),
            "--from-file",
            str(comment or F / "result-comment.json"),
            "--policy",
            "historical",
            *policy,
            "--out-dir",
            str(output),
        ]
        run = subprocess.run(command, capture_output=True, env=env or self.env)
        result = decode((output / decision.DECISION).read_bytes())
        validate(result, decision.DECISION_SCHEMA)
        return run.returncode, result, output

    def test_two_policies_one_real_verifier_and_one_checklist_per_policy(self):
        output = self.root / "evidence"
        run = subprocess.run(
            [sys.executable, str(HERE / "offline.py"), "--out-dir", str(output)],
            capture_output=True,
            env=self.env,
        )
        self.assertEqual(run.returncode, 0, run.stderr.decode())
        pairs = []
        for case in (
            "saved",
            "wrong",
            "pending",
            "terminal-missing",
            "saved-requires-fresh",
        ):
            folder = output / case
            obj = decode((folder / decision.DECISION).read_bytes())
            validate(obj, decision.DECISION_SCHEMA)
            receipt = decode((folder / "checklist-action.json").read_bytes())
            self.assertEqual(receipt["exit"], obj["consumer_exit"])
            state = (folder / "release-checklist.json").read_bytes()
            self.assertEqual(receipt["state_sha256"], decision.digest(state))
            self.assertEqual(receipt["state"], decode(state)["state"])
            self.assertEqual(
                obj["report_sha256"],
                decision.digest((folder / decision.REPORT).read_bytes()),
            )
            if case in ("saved", "saved-requires-fresh"):
                pairs.append(
                    (
                        obj["invocation_id"],
                        obj["report_sha256"],
                        obj["expectation_sha256"],
                    )
                )
            if case == "wrong":
                self.assertEqual(
                    (obj["verifier_exit"], obj["reasons"]), (2, ["WRONG_COMMENT"])
                )
            if case == "pending":
                self.assertEqual(receipt["recheck"]["maximum_reads"], 1)
                self.assertIs(receipt["recheck"]["write_allowed"], False)
        self.assertEqual(pairs[0], pairs[1])

    def test_step_outputs_and_real_ci_exit(self):
        path = self.root / "outputs"
        rc, result, folder = self.run_case(
            "wrong",
            comment=F / "status-comment.json",
            env={**self.env, "GITHUB_OUTPUT": str(path)},
        )
        self.assertEqual(rc, 2)
        values = dict(row.split("=", 1) for row in path.read_text().splitlines())
        self.assertEqual(
            values,
            {
                "advance_allowed": "false",
                "action": "INVESTIGATE",
                "verifier_exit": "2",
                "consumer_exit": "2",
                "verdict": "CONTRADICTORY",
                "reasons": '["WRONG_COMMENT"]',
                "invocation_id": result["invocation_id"],
                "decision_sha256": decision.digest(
                    (folder / decision.DECISION).read_bytes()
                ),
            },
        )
        first = (folder / decision.NOTE).read_text().splitlines()[0]
        self.assertIn("supplied comment differs", first)

    def test_invalid_after_success_and_unusable_contracts(self):
        _, _, folder = self.run_case("good")
        inv = decode((folder / decision.INVOCATION).read_bytes())
        raw = (folder / decision.REPORT).read_bytes()
        self.assertEqual(
            inv["expectation_sha256"],
            decision.digest((F / "expected-request.json").read_bytes()),
        )
        for changed in (None, raw + b" ", b"{", b'{"schema_version":"2"}'):
            self.assertFalse(
                decision.decision_for(inv, changed, offline.HISTORY)["advance_allowed"]
            )
        for mutation in (
            {"schema_version": "2"},
            {"unknown": 1},
            {"exit_code": 3},
            {"request_to_record": "NOT_ESTABLISHED"},
        ):
            obj = decode(raw)
            obj.update(mutation)
            modified = json.dumps(obj).encode()
            bound = {**inv, "report_sha256": decision.digest(modified)}
            self.assertEqual(
                decision.decision_for(bound, modified, offline.HISTORY)[
                    "consumer_exit"
                ],
                4,
            )
        for key, value in (
            ("tool_call_id", "another-call"),
            ("run_id", "9944"),
            ("last_attempt", 2),
        ):
            bound = copy.deepcopy(inv)
            bound["expectation"][key] = value
            self.assertEqual(
                decision.decision_for(bound, raw, offline.HISTORY)["consumer_exit"], 4
            )
        # An unstarted child cannot lend the previous success to this invocation.
        self.assertEqual(
            decision.decision_for({**inv, "verifier_exit": None}, raw, offline.HISTORY)[
                "consumer_exit"
            ],
            4,
        )
        rc, result, _ = self.run_case("new-invalid", expect=self.root / "no-file")
        self.assertNotEqual(rc, 0)
        self.assertIs(result["advance_allowed"], False)
        rc, _, _ = self.run_case("good")
        self.assertEqual(rc, 4)

    def test_report_writer_can_leave_positive_json_and_exit_70(self):
        folder = self.root / "inv"
        folder.mkdir()
        args = argparse.Namespace(
            expect=F / "expected-request.json",
            bundle=F / "run-evidence.json",
            from_file=F / "result-comment.json",
            workflow_task=False,
            github_read=False,
        )
        # Passing a directory as the summary destination exercises the actual writer's I/O failure.
        inv, raw = decision.execute(args, folder, [offline.HISTORY], summary=folder)
        result = decision.persist_result(folder, inv, raw, offline.HISTORY)
        self.assertEqual(decode(raw)["exit_code"], 0)
        self.assertEqual(
            (inv["verifier_exit"], result["consumer_exit"], result["verdict"]),
            (70, 70, "ESTABLISHED"),
        )
        self.assertEqual(result["decision_reason"], "VERIFIER_EXIT_MISMATCH")
        observed = offline.witness(folder, 70)
        self.assertEqual((observed["state"], observed["checklist_exit"]), ("OPEN", 70))

    def test_local_witness_after_reused_or_skipped_invocation(self):
        code, _, folder = self.run_case("good")
        initial = offline.witness(folder, code)
        first_bytes = (folder / "checklist-action.json").read_bytes()
        self.assertEqual(initial["state"], "ADVANCED")
        duplicate, _, _ = self.run_case("good")
        self.assertEqual(duplicate, 4)
        for path, actual_exit in (
            (folder, duplicate),
            (self.root / "not-started", None),
        ):
            result = offline.witness(path, actual_exit)
            self.assertEqual(
                (result["action"], result["state"], result["checklist_exit"]),
                ("INVESTIGATE", "OPEN", 4),
            )
            self.assertIsNone(result["verifier_exit"])
            self.assertTrue((self.root / result["receipt"]).is_file())
        self.assertEqual(first_bytes, (folder / "checklist-action.json").read_bytes())

    def test_exact_bytes_and_origin_policy(self):
        rc, result, _ = self.run_case(
            "identity-only", policy=["--require-exact-content"]
        )
        self.assertEqual(
            (rc, result["verifier_exit"], result["decision_reason"]),
            (3, 0, "POLICY_NOT_SATISFIED"),
        )
        rc, result, _ = self.run_case(
            "origin", policy=["--producer-origin", "provider"]
        )
        self.assertEqual((rc, result["verifier_exit"]), (3, 0))
        e = decode((F / "expected-request.json").read_bytes())
        record = decode((F / "result-comment.json").read_bytes())
        record["body"] = "A controlled test result.\n\n<!-- versioned footer -->\n"
        content = self.root / "content.json"
        decision.write(content, record)
        e["body_sha256"] = decision.digest(record["body"].encode())
        path = self.root / "exact.json"
        decision.write(path, e)
        rc, result, _ = self.run_case(
            "body", expect=path, comment=content, policy=["--require-exact-content"]
        )
        self.assertEqual((rc, result["advance_allowed"]), (0, True))
        e["body_sha256"] = decision.digest((record["body"] + "\n").encode())
        decision.write(path, e)
        rc, _, _ = self.run_case(
            "extra-newline",
            expect=path,
            comment=content,
            policy=["--require-exact-content"],
        )
        self.assertEqual(rc, 2)

    def test_saved_snapshot_can_include_other_comments(self):
        records = [
            decode((F / name).read_bytes())
            for name in ("status-comment.json", "result-comment.json")
        ]
        path = self.root / "observations.json"
        decision.write(path, records)
        rc, _, _ = self.run_case("snapshot", comment=path)
        self.assertEqual(rc, 0)

    def test_ambiguous_hosted_preflight_is_in_this_invocation(self):
        env = {
            **self.env,
            "GITHUB_REPOSITORY": "github/gh-aw-firewall",
            "EXPECTED_PR": "12481",
            "GITHUB_RUN_ID": "46764076028",
            "GITHUB_RUN_ATTEMPT": "1",
            "SELECTION_STATUS": "AMBIGUOUS",
            "TRUSTED_EXPECTATION_JSON": "",
            "GITHUB_WORKFLOW_REF": "github/gh-aw-firewall/.github/workflows/producer.lock.yml@refs/heads/main",
        }
        out = self.root / "ambiguous"
        cmd = [
            sys.executable,
            str(HERE / "decision.py"),
            "--workflow-task",
            "--github-read",
            "--out-dir",
            str(out),
        ]
        rc = subprocess.run(cmd, env=env, capture_output=True).returncode
        obj = decode((out / decision.DECISION).read_bytes())
        self.assertEqual(
            (rc, obj["verifier_exit"], obj["verdict"], obj["reasons"]),
            (3, 3, "AMBIGUOUS", ["ORIGINAL_REQUEST_AMBIGUOUS"]),
        )
        self.assertIsNone(obj["expectation_sha256"])
        self.assertEqual(decode((out / decision.REPORT).read_bytes())["request"], {})
        self.assertEqual(obj["scope"]["run_id"], env["GITHUB_RUN_ID"])

    def test_missing_or_false_job_outputs_cannot_apply_positive(self):
        _, obj, folder = self.run_case("good")
        raw = (folder / decision.DECISION).read_bytes()
        for index, (status, advance, code, ident, sha) in enumerate(
            [
                ("success", "false", "0", obj["invocation_id"], decision.digest(raw)),
                ("skipped", "", "", obj["invocation_id"], decision.digest(raw)),
                ("failure", "true", "0", obj["invocation_id"], decision.digest(raw)),
                ("success", "true", "3", obj["invocation_id"], decision.digest(raw)),
                ("success", "true", "0", "another-invocation", decision.digest(raw)),
                ("success", "true", "0", obj["invocation_id"], "a" * 64),
            ]
        ):
            state, receipt = self.root / f"state-{index}", self.root / f"action-{index}"
            cmd = [
                sys.executable,
                str(HERE / "checklist.py"),
                "--decision-dir",
                str(folder),
                "--state",
                str(state),
                "--receipt",
                str(receipt),
                "--advance-output",
                advance,
                "--consumer-exit-output",
                code,
                "--decision-result",
                status,
                "--invocation-id",
                ident,
                "--decision-sha256",
                sha,
            ]
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 4)
            self.assertEqual(decode(state.read_bytes())["state"], "OPEN")


if __name__ == "__main__":
    unittest.main()
