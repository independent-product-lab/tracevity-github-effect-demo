"""Regression cases for the gh-aw 1.4.2 completion report contract."""

import contextlib
from copy import deepcopy
import hashlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile
from dataclasses import replace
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

    def run_check(self, state, records=None, reason=None, fresh=False, **runtime):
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
            code = verify.main(args, **runtime)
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
        for role in ("executions", "items", "session"):
            self.write_rows(role, list(reversed(self.rows(role))))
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

    def add_attempt(self, state="success"):
        second = deepcopy(self.attempt)
        second.update(number=2, state=state)
        self.expect["last_attempt"] = 2
        self.bundle["attempts"].append(second)
        return second

    def assert_withheld(self, report, attempts):
        self.assertNotEqual(report["exit_code"], 0)
        self.assertEqual(report["request_to_record"], "NOT_ESTABLISHED")
        self.assertTrue(report["allowed_claim"].startswith("Cannot confirm."))
        self.assertEqual(report["coverage"]["attempts_inspected"], attempts)
        self.assertEqual(report["coverage"]["missing_attempts"], [])
        self.assertEqual(report["provenance"]["destination"], {"kind": "NOT_ACQUIRED"})

    def test_attempt_without_the_selected_request_cannot_supply_its_execution(self):
        later = self.add_attempt(state="failure")
        self.assertEqual(later.pop("job_comment_id"), self.good["id"])
        row = self.rows("executions")[0]
        selected = verify.AttemptRequest(starts={"selected"}, outputs={row["output_id"]})
        self.write_rows("executions", [dict(row, status="failure", url=None)], later)
        self.write_rows("items", [], later)
        # Exercise the corrected join with already-decoded, attempt-local request facts.
        for earlier, reason in [
            (verify.AttemptRequest(), "INCOMPLETE_RECEIPTS"),
            (verify.AttemptRequest(other_outputs={row["output_id"]}), "NO_SUCCESSFUL_EXECUTION"),
        ]:
            with (
                self.subTest(reason=reason),
                patch.object(verify, "inspect_request_attempt", side_effect=[earlier, selected]),
            ):
                report = self.run_check("MISSING_EVIDENCE", reason=reason)
                self.assert_withheld(report, [1, 2])
                self.assertEqual(report["candidates"]["comment_ids"], [])

    def test_request_requires_start_and_ack_in_same_attempt(self):
        self.add_attempt()
        output = self.rows("executions")[0]["output_id"]
        start = verify.AttemptRequest(starts={"selected"})
        ack = verify.AttemptRequest(outputs={output})
        for request_facts in ((start, ack), (ack, start)):
            with (
                self.subTest(request_facts=request_facts),
                patch.object(verify, "inspect_request_attempt", side_effect=request_facts),
            ):
                report = self.run_check("MISSING_EVIDENCE", reason="ORIGINAL_REQUEST_MISSING")
                self.assert_withheld(report, [1, 2])
                for n in (1, 2):
                    self.assertIn(
                        f"attempt {n} original request start and queue acknowledgment",
                        report["coverage"]["input_gaps"],
                    )
                self.assertNotIn("original_request_and_queue_ack", report["checked"])

    def test_destination_has_only_one_create_owner_across_covered_attempts(self):
        # Test the corrected ownership index independently of provider transport.
        row = self.rows("executions")[0]
        selected = verify.AttemptRequest(starts={"selected"}, outputs={row["output_id"]})
        other = "so_zzzzzzzzzzzz"
        unrelated = verify.AttemptRequest(other_outputs={other})
        competing_receipt = dict(row, output_id=other)
        selection = verify.partition_executions(
            [row, competing_receipt], selected, selected.outputs, 1, []
        )
        self.assertEqual(selection, ([row], {self.good["id"]}))
        with patch.object(verify, "partition_executions", return_value=selection):
            report = self.run_check("CONTRADICTORY", reason="CONFLICTING_COMMENT_OWNERSHIP")
            self.assert_withheld(report, [1])

        self.add_attempt()
        earlier = verify.partition_executions([row], selected, selected.outputs, 1, [])
        later = verify.partition_executions([competing_receipt], unrelated, selected.outputs, 2, [])
        self.assertEqual(later, ([], {self.good["id"]}))
        with (
            patch.object(verify, "inspect_request_attempt", side_effect=[selected, unrelated]),
            patch.object(verify, "partition_executions", side_effect=[earlier, later]),
        ):
            report = self.run_check("CONTRADICTORY", reason="CONFLICTING_COMMENT_OWNERSHIP")
            self.assert_withheld(report, [1, 2])

    def test_independent_requests_in_different_attempts(self):
        later = self.add_attempt()
        events = self.rows("session")
        for event in events:
            event["data"]["toolCallId"] = "independent_request"
        self.write_rows("session", events, later)
        result = self.rows("executions")[0]
        self.write_rows("executions", [dict(result, url=self.wrong["html_url"])], later)
        item = self.rows("items")[0]
        self.write_rows("items", [dict(item, url=self.wrong["html_url"], id=self.wrong["id"])], later)
        later["job_comment_id"] = self.wrong["id"]

        for call, destination in (
            (self.expect["tool_call_id"], self.good),
            ("independent_request", self.wrong),
        ):
            with self.subTest(call=call):
                self.expect["tool_call_id"] = call
                report = self.run_check("ESTABLISHED", destination)
                self.assertEqual(report["candidates"]["comment_ids"], [destination["id"]])
                self.assertIn(str(destination["id"]), report["allowed_claim"])
                self.assertEqual(report["coverage"]["attempts_inspected"], [1, 2])

    def test_authenticated_forward_handoff_and_coverage(self):
        # A successful rerun consumes one identified archive from a known failed attempt.
        later = self.add_attempt()
        del later["session"]
        original = self.rows("executions")[0]
        out = original["output_id"]
        self.attempt.pop("job_comment_id")
        self.attempt["state"] = "failure"
        self.write_rows("executions", [dict(original, status="failure", url=None)])
        self.write_rows("items", [])
        contents = io.BytesIO()
        descriptor = self.attempt["session"]
        with ZipFile(contents, "w") as archive:
            archive.writestr("agent-session.jsonl", (self.root / descriptor["path"]).read_bytes())
            args = self.rows("session")[0]["data"]["arguments"]
            queue = {"items": [dict(args, type="add_comment", output_id=out)], "errors": []}
            archive.writestr("agent_output.json", json.dumps(queue))
        archive_bytes = contents.getvalue()
        checksum = verify.digest(archive_bytes)
        descriptor.update(artifact_id=123, archive_sha256=checksum)
        native_log = (
            f"Preparing to download the following artifacts:\n"
            f"- agent (ID: 123, Size: 99, Expected Digest: sha256:{checksum})\n"
            "Total of 1 artifact(s) downloaded\nDownload artifact has finished successfully\n"
        ).encode()
        prefix = "repos/" + self.expect["repository"]
        run_id = self.expect["run_id"]

        def job(name, attempt, identifier, step):
            return dict(
                name=name,
                run_attempt=attempt,
                run_id=int(run_id),
                id=identifier,
                steps=[dict(name=step, number=4, conclusion="success")],
            )

        uploader = job("agent", 1, 1001, "Upload agent artifacts")
        consumer = job("safe_outputs", 2, 1002, "Download agent output artifact")
        reads = {
            f"{prefix}/actions/jobs/1002/steps/4/logs": native_log,
            f"{prefix}/actions/runs/{run_id}/attempts/1/jobs?per_page=100&page=1": {
                "total_count": 1,
                "jobs": [uploader],
            },
            f"{prefix}/actions/jobs/1001/steps/4/logs": b"Artifact agent has been successfully uploaded! Final size is 99 bytes. Artifact ID is 123\n",
            f"{prefix}/actions/artifacts/123/zip": archive_bytes,
        }
        lock = (
            verify.FIXTURES.parent / "consumer/.github/workflows/comment-producer.lock.yml"
        ).read_bytes()

        def acquire():
            return verify.read_attempt_handoff(
                self.expect, 2, [consumer], [self.attempt], lock, lambda path, **_: reads[path]
            )

        edge = acquire()
        self.assertIsNotNone(edge)
        proof = self.run_check("ESTABLISHED", attempt_handoffs={2: edge})
        sources = proof["provenance"]["workflow_inputs"]
        self.assertTrue(
            any(
                s.get("reason") == "VERIFIED_HANDOFF_FROM_ATTEMPT_1" and s["attempt"] == 2
                for s in sources
            )
        )
        self.assertIn(str(self.good["id"]), proof["allowed_claim"])
        self.assertEqual(proof["coverage"]["attempts_inspected"], [1, 2])
        for changed in (
            replace(edge, source_attempt=2),
            replace(edge, source_attempt=3),
            replace(edge, run_id=str(int(run_id) + 1)),
            replace(edge, archive_sha256="0" * 64),
            replace(edge, queue={out: "0" * 64}),
        ):
            with self.subTest(changed=changed):
                self.assert_withheld(
                    self.run_check("MISSING_EVIDENCE", attempt_handoffs={2: changed}), [1, 2]
                )
        # Offline caller assertions do not authorize importing an earlier archive.
        self.bundle["handoffs"] = {"2": {"source_attempt": 1, "artifact_id": 123}}
        self.assert_withheld(self.run_check("MISSING_EVIDENCE"), [1, 2])
        endpoint = f"{prefix}/actions/jobs/1002/steps/4/logs"
        for altered in (
            native_log.replace(b"Total of 1 ", b"Total of 2 "),
            native_log.replace(b"Download artifact has finished successfully", b"partial"),
            native_log.replace(checksum.encode(), b"0" * 64),
        ):
            reads[endpoint] = altered
            self.assertIsNone(acquire())
        reads[endpoint] = native_log
        reads[f"{prefix}/actions/jobs/1001/steps/4/logs"] = b""
        self.assertIsNone(acquire())

    def test_retry_with_new_output_after_definitive_failure(self):
        second = self.add_attempt()
        original = self.rows("executions")[0]
        self.attempt.pop("job_comment_id")
        self.attempt["state"] = "failure"
        self.write_rows("executions", [dict(original, status="failure", url=None)])
        self.write_rows("items", [])
        events = self.rows("session")
        out = "so_zzzzzzzzzzzz"
        events[1]["data"]["result"]["content"] = json.dumps({"result": "success", "output_id": out})
        self.write_rows("session", events, second)
        self.write_rows("executions", [dict(original, output_id=out)] * 2, second)
        report = self.run_check("ESTABLISHED")
        self.assertEqual(report["request"]["output_id"], out)
        self.assertEqual(report["coverage"]["attempts_inspected"], [1, 2])
        self.assertIn(str(self.good["id"]), report["allowed_claim"])
        second["state"] = "in_progress"
        self.write_rows("executions", [], second)
        self.write_rows("items", [], second)
        second.pop("job_comment_id")
        report = self.run_check("PENDING")
        self.assertEqual(report["request_to_record"], "AWAITING_EXECUTION")
        self.assertEqual(report["coverage"]["attempts_inspected"], [1, 2])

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
