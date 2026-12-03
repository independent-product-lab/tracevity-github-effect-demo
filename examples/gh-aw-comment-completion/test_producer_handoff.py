"""Exercise the task handoff without any destination access."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import downstream
import producer_handoff as handoff
import verify

REPO = "owned/example"
RUN, REV, LOCK = "123", "a" * 40, "b" * 64
WF = ".github/workflows/comment-producer.lock.yml"
STAMP = "2026-12-02T08:00:00Z"
COORDS = (REPO, RUN, 2, WF, REV, LOCK)


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.doc = {
            "schema_version": handoff.SCHEMA,
            "repository": REPO,
            "pr": 19,
            "run_id": RUN,
            "attempt": 2,
            "workflow": WF,
            "workflow_sha": REV,
            "reviewed_lock_sha256": LOCK,
            "operation": "create",
            "object": "github.issue_comment",
            "assignment": {
                "kind": "first_line_marker",
                "value": "Assigned report for PR 19",
            },
            "selection_status": "SELECTED",
            "original_tool_call_id": "task_call_03",
        }
        self.zip = self.pack({handoff.FILENAME: json.dumps(self.doc)})
        self.archive = {
            "id": 717,
            "name": "tracevity-task-handoff-2",
            "workflow_run": {"id": 123},
            "created_at": STAMP,
            "size_in_bytes": len(self.zip),
            "expired": False,
            "digest": "sha256:" + downstream.sha256(self.zip),
        }
        self.job = {
            "id": 861,
            "name": handoff.JOB_NAME,
            "run_attempt": 2,
            "run_id": 123,
            "steps": [
                {
                    "name": handoff.UPLOAD_STEP,
                    "conclusion": "success",
                    "started_at": STAMP,
                    "completed_at": STAMP,
                },
                {"name": handoff.RECEIPT_STEP, "number": 5, "conclusion": "success"},
            ],
        }
        self.logs = f"{STAMP} TRACEVITY_HANDOFF_UPLOAD 717 {self.archive['digest'][7:]}\n".encode()
        self.reads = []

    @staticmethod
    def pack(documents):
        out = io.BytesIO()
        with ZipFile(out, "w") as archive:
            for name, contents in documents.items():
                archive.writestr(name, contents)
        return out.getvalue()

    def read(self, named=None, jobs=None):
        def transport(path, *, binary=False):
            self.reads.append(path)
            if path == f"repos/{REPO}/actions/runs/{RUN}/artifacts?per_page=100&page=1":
                rows = [self.archive] if named is None else named
                return {"artifacts": rows, "total_count": len(rows)}
            if (
                path
                == f"repos/{REPO}/actions/runs/{RUN}/attempts/2/jobs?per_page=100&page=1"
            ):
                rows = [self.job] if jobs is None else jobs
                return {"jobs": rows, "total_count": len(rows)}
            if binary and path == f"repos/{REPO}/actions/jobs/861/steps/5/logs":
                return self.logs
            if binary and path == f"repos/{REPO}/actions/artifacts/717/zip":
                return self.zip
            self.fail(f"Unexpected endpoint {path}")

        with patch.object(downstream, "api", side_effect=transport):
            return handoff.load_handoff(*COORDS)

    def test_assignment_attested_to_physical_upload_and_attempt_before_destination(
        self,
    ):
        self.assertEqual(self.read(), self.doc)
        self.assertEqual(len(self.reads), 4)
        self.assertFalse(any("issues/comments" in url for url in self.reads))

    def test_existing_producer_with_no_handoff(self):
        self.assertIsNone(self.read(named=[]))
        self.assertEqual(len(self.reads), 1)

    def test_ambiguous_upload_missing_job_or_wrong_attempt(self):
        for rows, jobs in [
            ([self.archive] * 2, None),
            (None, []),
            (None, [dict(self.job, run_attempt=1)]),
        ]:
            with (
                self.subTest(duplicate=len(rows or [])),
                self.assertRaises(verify.Decision),
            ):
                self.read(named=rows, jobs=jobs)
        self.assertFalse(any(url.endswith("/zip") for url in self.reads))

    def test_provider_must_bind_job_step_artifact_id_and_digest(self):
        for bad in [b"", self.logs.replace(b"717", b"718"), self.logs + self.logs]:
            with (
                self.subTest(log=bad[:20]),
                patch.object(self, "logs", bad),
                self.assertRaises(verify.Decision),
            ):
                self.read()
        with (
            patch.dict(self.archive, created_at="2026-12-01T08:00:00Z"),
            self.assertRaises(verify.Decision),
        ):
            self.read()
        self.assertFalse(any(url.endswith("/zip") for url in self.reads))

    def test_expiration_hash_mismatch_and_extra_members(self):
        with (
            patch.dict(self.archive, expired=True),
            self.assertRaises(downstream.Unavailable) as caught,
        ):
            self.read()
        self.assertEqual(caught.exception.reason, "EXPIRED")
        with (
            patch.object(self, "zip", self.zip + b"x"),
            self.assertRaises(verify.Decision),
        ):
            self.read()
        self.zip = self.pack(
            {handoff.FILENAME: json.dumps(self.doc), "unexpected": "data"}
        )
        self.archive["digest"] = "sha256:" + downstream.sha256(self.zip)
        self.logs = (
            f"TRACEVITY_HANDOFF_UPLOAD 717 {self.archive['digest'][7:]}\n".encode()
        )
        with self.assertRaises(verify.Decision):
            self.read()

    def test_closed_fields_scope_and_nonselection(self):
        for extra in [
            dict(destination_id=1),
            dict(pr=True),
            dict(attempt=1),
            dict(reviewed_lock_sha256="0" * 64),
            dict(selection_status="AMBIGUOUS"),
            dict(original_tool_call_id=None),
        ]:
            with self.subTest(extra=extra), self.assertRaises(verify.Decision):
                handoff.validate_handoff({**self.doc, **extra}, *COORDS)
        held = dict(self.doc, selection_status="AMBIGUOUS", original_tool_call_id=None)
        self.assertIs(handoff.validate_handoff(held, *COORDS), held)

    def test_selector_writes_the_task_before_any_destination_is_known(self):
        lock = Path(__file__).parent / "consumer" / WF
        scope = dict(
            repository=REPO,
            pr=19,
            run_id=RUN,
            last_attempt=2,
            workflow=str(lock),
            operation="create",
            object="github.issue_comment",
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Path, "read_bytes", return_value=lock.read_bytes()),
        ):
            path = Path(tmp) / handoff.FILENAME
            scope["workflow"] = WF
            handoff.write_handoff(path, scope, REV, "Trusted marker", "MISSING", None)
            row = json.loads(path.read_text())
        self.assertIsNone(row["original_tool_call_id"])
        self.assertEqual(row["selection_status"], "MISSING")
        self.assertEqual(
            row["assignment"], {"kind": "first_line_marker", "value": "Trusted marker"}
        )
        self.assertEqual(
            row["reviewed_lock_sha256"], downstream.sha256(lock.read_bytes())
        )


if __name__ == "__main__":
    unittest.main()
