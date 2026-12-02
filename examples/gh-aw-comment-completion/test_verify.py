"""Regression cases for the gh-aw 1.4.2 completion report contract."""

import contextlib
import hashlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import verify


class CompletionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(verify.FIXTURES, self.root, dirs_exist_ok=True)
        self.expect = self.load("expected-request.json")
        self.bundle = self.load("run-evidence.json")
        self.attempt = self.bundle["attempts"][0]
        self.good = self.load("result-comment.json")
        self.wrong = self.load("status-comment.json")

    def load(self, name):
        return json.loads((self.root / name).read_bytes())

    def rows(self, role):
        return [
            json.loads(line)
            for line in (self.root / self.attempt[role]["path"]).read_bytes().splitlines()
        ]

    def write_rows(self, role, rows, attempt=None):
        attempt = attempt or self.attempt
        descriptor = attempt[role]
        path = self.root / f"{role}-{attempt['number']}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        descriptor.update(path=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())

    def run_check(self, state, records=None, reason=None, fresh=False):
        (self.root / "expect.json").write_text(json.dumps(self.expect))
        (self.root / "bundle.json").write_text(json.dumps(self.bundle))
        (self.root / "snapshot.json").write_text(json.dumps(self.good if records is None else records))
        args = [
            "--profile",
            verify.PROFILE,
            "--expect",
            str(self.root / "expect.json"),
            "--bundle",
            str(self.root / "bundle.json"),
            "--out",
            str(self.root / "out.json"),
            "--summary",
            str(self.root / "summary.md"),
        ]
        args += ["--github-read"] if fresh else ["--from-file", str(self.root / "snapshot.json")]
        with contextlib.redirect_stdout(io.StringIO()):
            code = verify.main(args)
        report = self.load("out.json")
        self.assertEqual(report["verdict"], state, report)
        self.assertEqual(report["exit_code"], code)
        self.assertEqual(verify.EXITS[state], code)
        summary = (self.root / "summary.md").read_text()
        self.assertIn(report["allowed_claim"], summary)
        for label in report["reasons"]:
            self.assertIn(label, summary)
        if reason:
            self.assertIn(reason, report["reasons"])
        return report

    def test_original_pair_and_both_orderings(self):
        with patch.object(verify, "github_get", side_effect=AssertionError("offline called provider")):
            self.run_check("ESTABLISHED")
            self.run_check("CONTRADICTORY", self.wrong, "WRONG_COMMENT")
            self.run_check("ESTABLISHED", [self.wrong, self.good])
            self.run_check("ESTABLISHED", [self.good, self.wrong])

    def test_trace_is_optional_and_cannot_supply_request(self):
        self.bundle["otel"] = {
            "spans": [
                {"id": self.good["id"]},
                {"toolCallId": self.expect["tool_call_id"], "parent": "1"},
            ]
        }
        self.run_check("ESTABLISHED")
        del self.attempt["session"]
        self.run_check("MISSING_EVIDENCE")

    def test_pending_needs_both_queue_and_pending_state(self):
        del self.attempt["executions"], self.attempt["items"]
        self.attempt["state"] = "in_progress"
        self.run_check("PENDING")
        self.attempt["state"] = "failure"
        self.run_check("MISSING_EVIDENCE")
        self.attempt["state"] = "queued"
        del self.attempt["session"]
        self.run_check("MISSING_EVIDENCE")

    def test_attempts_and_duplicate_effects(self):
        import copy

        second = copy.deepcopy(self.attempt)
        second["number"] = 2
        self.bundle["attempts"].append(second)
        self.expect["last_attempt"] = 2
        self.run_check("ESTABLISHED")
        self.expect["last_attempt"] = 3
        report = self.run_check("MISSING_EVIDENCE")
        self.assertEqual(report["coverage"]["missing_attempts"], [3])
        execution = self.rows("executions")[0]
        self.write_rows("executions", [dict(execution, url=self.wrong["html_url"])], second)
        self.run_check("CONTRADICTORY", reason="MULTIPLE_DISTINCT_COMMENTS")

    def test_request_specific_output_not_job_wide_first(self):
        import copy

        first = copy.deepcopy(self.rows("session"))
        for row in first:
            row["data"]["toolCallId"] = "other_request"
        out = "so_123456789abc"
        first[-1]["data"]["result"]["content"] = json.dumps({"result": "success", "output_id": out})
        self.write_rows("session", first + self.rows("session"))
        event = self.rows("executions")[0]
        self.write_rows(
            "executions",
            [dict(event, output_id=out, url=self.wrong["html_url"]), dict(event, messageIndex=1)],
        )
        item = self.rows("items")[0]
        self.write_rows("items", [dict(item, id=self.wrong["id"], url=self.wrong["html_url"]), item])
        self.attempt["job_comment_id"] = self.wrong["id"]
        self.run_check("ESTABLISHED")
        self.attempt["job_comment_id"] = 999
        self.run_check("AMBIGUOUS")

    def test_saved_provenance_and_body(self):
        self.expect["claim_scope"] = "fresh_destination"
        report = self.run_check("MISSING_EVIDENCE")
        self.assertEqual(report["provenance"]["destination"]["kind"], "USER_PROVIDED")
        self.expect["claim_scope"] = "historical_snapshot"
        body = "one\ntwo\n"
        self.expect["body_sha256"] = hashlib.sha256(body.encode()).hexdigest()
        self.run_check("ESTABLISHED", dict(self.good, body=body))
        self.run_check("CONTRADICTORY", dict(self.good, body=body + "."), "BODY_MISMATCH")
        self.run_check("MISSING_EVIDENCE", self.good)
        del self.expect["body_sha256"]
        self.run_check("ESTABLISHED", dict(self.good, body=body + "."))

    def test_artifact_unavailable(self):
        self.attempt["executions"] = {
            "unavailable": "EXPIRED",
            "observed_at": "2026-12-02T01:01:01Z",
            "source": "safe-outputs-items",
        }
        report = self.run_check("ACQUISITION_UNAVAILABLE")
        self.assertIn("Cannot confirm", report["allowed_claim"])
        self.assertIn("2026-12-02T01:01:01Z", (self.root / "summary.md").read_text())

    def test_unsupported_and_invalid_input(self):
        self.expect["operation"] = "update"
        self.run_check("UNSUPPORTED")
        self.expect["operation"] = "create"
        self.expect["object"] = "github.pull_request_review_comment"
        self.run_check("UNSUPPORTED")
        self.expect["object"] = "github.issue_comment"
        self.bundle["create_only"] = False
        self.run_check("UNSUPPORTED")
        self.bundle["create_only"] = True
        self.attempt["items"]["sha256"] = "0" * 64
        self.run_check("INVALID_INPUT")

    def test_inconsistent_receipts(self):
        item = self.rows("items")[0]
        self.write_rows("items", [dict(item, target=dict(item["target"], number=12))])
        self.run_check("CONTRADICTORY")

    def test_updates_staging_and_missing_start(self):
        events = self.rows("session")
        events[0]["data"]["arguments"]["target"] = "status"
        self.write_rows("session", events)
        self.run_check("UNSUPPORTED")
        self.write_rows("session", events[1:])
        self.run_check("MISSING_EVIDENCE")
        del events[0]["data"]["arguments"]["target"]
        self.write_rows("session", events)
        self.write_rows("executions", [dict(self.rows("executions")[0], staged=True)])
        self.run_check("MISSING_EVIDENCE")

    def test_execution_cross_request_alias(self):
        events = self.rows("session")
        other = dict(events[1], data=dict(events[1]["data"], toolCallId="other"))
        self.write_rows("session", events + [other])
        self.run_check("AMBIGUOUS")

    def test_snapshot_identity_and_url_must_agree(self):
        self.run_check("CONTRADICTORY", dict(self.good, issue_url=self.good["issue_url"] + "0"))
        self.run_check(
            "UNSUPPORTED", dict(self.good, url=self.good["url"].replace("/issues/", "/pulls/"))
        )

    def test_live_404_preserves_observation(self):
        from urllib.error import HTTPError

        error = HTTPError(self.good["url"], 404, "missing", {}, None)
        with patch.object(verify, "github_get", side_effect=error):
            report = self.run_check("ACQUISITION_UNAVAILABLE", fresh=True)
        self.assertIn("Cannot confirm", report["allowed_claim"])
        self.assertEqual(report["provenance"]["destination"]["endpoint"], self.good["url"])
        self.assertIn(
            report["provenance"]["destination"]["observed_at"], (self.root / "summary.md").read_text()
        )

    def test_positive_fresh(self):
        self.expect["claim_scope"] = "fresh_destination"
        with patch.object(verify, "github_get", return_value=json.dumps(self.good).encode()) as read:
            report = self.run_check("ESTABLISHED", fresh=True)
        read.assert_called_once_with(self.good["url"])
        self.assertEqual(report["provenance"]["destination"]["kind"], "PROVIDER_ACQUIRED")
        self.assertIn("observed_at", report["provenance"]["destination"])

    def test_independent_exact_task_nomination(self):
        self.expect["tool_call_id"] = None
        events = self.rows("session")
        body = events[0]["data"]["arguments"]["body"]
        self.expect["request_body_sha256"] = hashlib.sha256(body.encode()).hexdigest()
        report = self.run_check("ESTABLISHED")
        self.assertEqual(report["request"]["tool_call_id"], events[0]["data"]["toolCallId"])
        self.write_rows(
            "session", events + [dict(events[0], data=dict(events[0]["data"], toolCallId="second"))]
        )
        self.run_check("AMBIGUOUS", reason="MULTIPLE_ORIGINAL_REQUESTS")
        self.expect["request_body_sha256"] = "0" * 64
        self.run_check("MISSING_EVIDENCE", reason="ORIGINAL_REQUEST_MISSING")

    def test_horizon_advance_and_workflow_acquisition_failure(self):
        self.bundle["last_attempt"] = 2
        self.run_check("MISSING_EVIDENCE", reason="ATTEMPT_HORIZON_CHANGED")
        self.bundle["attempts"] = []
        self.run_check("MISSING_EVIDENCE", reason="ATTEMPT_HORIZON_CHANGED")
        self.bundle["unavailable"] = {
            "source": "workflow",
            "unavailable": "HTTP_403",
            "observed_at": "2026-12-02T06:39:01Z",
        }
        self.run_check("ACQUISITION_UNAVAILABLE", reason="HTTP_403")

    def test_retried_terminal_ack_without_execution(self):
        import copy

        self.expect["last_attempt"] = 2
        second = copy.deepcopy(self.attempt)
        second["number"] = 2
        second.pop("job_comment_id")
        self.bundle["attempts"].append(second)
        self.write_rows("executions", [], second)
        self.run_check("MISSING_EVIDENCE")
        # If the first attempt explicitly failed and the second succeeded, one recorded effect remains.
        self.write_rows("executions", self.rows("executions"), second)
        row = self.rows("executions")[0]
        row.pop("url")
        self.attempt.pop("job_comment_id")
        self.write_rows("executions", [dict(row, status="failure")])
        self.run_check("ESTABLISHED")

    def test_native_update_aliases_are_unsupported(self):
        for key in ("comment_id", "commentId", "comment-id", "reply_to_id"):
            with self.subTest(key=key):
                events = [
                    json.loads(row)
                    for row in (verify.FIXTURES / "agent-session.jsonl").read_bytes().splitlines()
                ]
                events[0]["data"]["arguments"][key] = str(self.wrong["id"])
                self.write_rows("session", events)
                self.run_check("UNSUPPORTED")

    def test_known_duplicate_with_an_inaccessible_item_and_missing_attempt(self):
        from copy import deepcopy

        self.expect["last_attempt"] = 3
        second = deepcopy(self.attempt)
        second["number"] = 2
        self.bundle["attempts"].append(second)
        row = self.rows("executions")[0]
        self.write_rows("executions", [dict(row, url=self.wrong["html_url"])], second)
        second["items"] = {
            "source": "safe-outputs-items",
            "unavailable": "HTTP_403",
            "observed_at": "2026-12-02T06:39:01Z",
        }
        self.run_check("CONTRADICTORY", reason="MULTIPLE_DISTINCT_COMMENTS")

    def test_indeterminate_execution_with_another_success(self):
        row = self.rows("executions")[0]
        self.write_rows("executions", [row, dict(row, operation_outcome="indeterminate")])
        self.run_check("MISSING_EVIDENCE")

    def test_input_validation_and_ambiguous_json(self):
        self.attempt["session"]["path"] = "../outside"
        self.run_check("INVALID_INPUT")
        self.bundle = self.load("run-evidence.json")
        self.attempt = self.bundle["attempts"][0]
        self.bundle["profile"] = "unknown"
        self.run_check("UNSUPPORTED")
        self.bundle["profile"] = verify.PROFILE
        file = self.root / self.attempt["session"]["path"]
        file.write_bytes(b'{"data":{},"data":{},"type":"tool.execution_start"}')
        self.attempt["session"]["sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()
        self.run_check("INVALID_INPUT")

    def test_current_ack_required_and_unknown_state(self):
        import copy

        self.expect["last_attempt"] = 2
        second = copy.deepcopy(self.attempt)
        second.update(number=2, state="queued")
        self.bundle["attempts"].append(second)
        self.write_rows("session", [], second)
        self.write_rows("executions", [], second)
        self.write_rows("items", [], second)
        self.write_rows("executions", [])
        self.run_check("MISSING_EVIDENCE")
        second["state"] = "unknown"
        second["executions"] = {
            "source": "safe-outputs-items",
            "unavailable": "HTTP_403",
            "observed_at": "2026-12-02T06:39:01Z",
            "endpoint": "https://api.github.com/repos/github/gh-aw-firewall/actions/artifacts/15548324411/zip",
        }
        report = self.run_check("ACQUISITION_UNAVAILABLE")
        self.assertIn(second["executions"]["endpoint"], (self.root / "summary.md").read_text())
        self.assertEqual(report["coverage"]["safe_outputs_states"]["2"], "unknown")

    def test_attempt_provenance_and_declared_identifiers(self):
        self.attempt["items"].update(artifact_id=15548324411, archive_sha256="0" * 64)
        report = self.run_check("ESTABLISHED")
        item = next(i for i in report["provenance"]["workflow_inputs"] if i["role"] == "items")
        self.assertEqual(item["artifact_id"], 15548324411)
        self.assertEqual(item["archive_sha256"], "0" * 64)
        self.assertIn("expectation", report["provenance"])
        self.assertIn("bundle", report["provenance"])


if __name__ == "__main__":
    unittest.main()
