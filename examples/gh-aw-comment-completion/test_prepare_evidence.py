"""Exercise the offline importer, original-only selectors and 401 boundaries."""

from copy import deepcopy
import contextlib
from hashlib import sha256
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import prepare_evidence as prep
import select_request
import verify


class PreparationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.originals = self.dir / "inputs"
        shutil.copytree(verify.FIXTURES, self.originals)
        self.plan = self.load(self.originals / "assignments.example.json")
        self.call = self.load(self.originals / "expected-request.json")["tool_call_id"]
        self.sink = io.StringIO()

    @staticmethod
    def load(path):
        return json.loads(path.read_bytes())

    def invoke(self, out="out", selector=None):
        plan = self.originals / "assignments.json"
        prep.save(plan, self.plan)
        with contextlib.redirect_stdout(self.sink), contextlib.redirect_stderr(self.sink):
            return prep.main(
                [
                    "--assign",
                    str(plan),
                    *(selector or ["--tool-call-id", self.call]),
                    "--out-dir",
                    str(self.dir / out),
                ]
            )

    def test_preserves_native_bytes_scope_provider_record_and_original_time(self):
        t = "2026-12-01T22:00:00Z"
        self.plan["destination"]["acquired_at"] = t
        self.plan["files"][0].update(
            origin="provider_recorded",
            acquired_at=t,
            artifact_id=1,
            archive_sha256="a" * 64,
            upload_job_id=2,
            upload_step=3,
            archive_member="agent-session.jsonl",
            source_locator="https://api.github.com/repos/example/maint/actions/artifacts/1/zip",
        )
        for name in ["first", "again"]:
            self.assertEqual(self.invoke(name), 0)
            root = self.dir / name
            manifest = self.load(root / "evidence-provenance.v1.json")
            self.assertEqual(manifest["destination"]["acquired_at"], t)
            self.assertEqual(manifest["assignments"][0]["acquired_at"], t)
            self.assertIsNone(manifest["assignments"][1]["acquired_at"])
            self.assertNotEqual(manifest["imported_at"], t)
            self.assertEqual(manifest["assignments"][0]["upload_job_id"], 2)
            for k, n in [
                ("expectation_sha256", "expected-request.json"),
                ("bundle_sha256", "run-evidence.json"),
            ]:
                self.assertEqual(manifest[k], sha256((root / n).read_bytes()).hexdigest())
            for row in manifest["assignments"]:
                src = self.originals / prep.MEMBERS[row["role"]]
                self.assertEqual(src.read_bytes(), (root / row["path"]).read_bytes())

    def test_selection_uses_only_originals_before_effects(self):
        session = (self.originals / "agent-session.jsonl").read_bytes()
        body = json.loads(session.splitlines()[0])["data"]["arguments"]["body"]
        for idx, selector in enumerate(
            [["--marker", body], ["--request-body-sha256", verify.digest(body.encode())]]
        ):
            name = f"selected{idx}"
            self.assertEqual(self.invoke(name, selector), 0)
            self.assertEqual(
                self.load(self.dir / name / "evidence-provenance.v1.json")["selected_tool_call_id"],
                self.call,
            )
        second = json.loads(session.splitlines()[0])
        second["data"]["toolCallId"] = "separate_task"
        (self.originals / "agent-session.jsonl").write_bytes(
            session + json.dumps(second).encode() + b"\n"
        )
        original = prep.copy_input
        for selector in [
            ["--marker", body],
            ["--request-body-sha256", verify.digest(body.encode())],
        ]:
            with patch.object(prep, "copy_input", wraps=original) as copied:
                self.assertEqual(self.invoke("ambiguity", selector), 3)
                self.assertEqual(
                    [c.args[2].get("role") for c in copied.call_args_list], ["session"]
                )
            self.assertFalse((self.dir / "ambiguity").exists())
            self.assertIn("MULTIPLE_ORIGINAL_REQUESTS", self.sink.getvalue())

    def test_rejects_wrong_input_digest_without_overwriting_existing_folder(self):
        self.plan["files"][0]["sha256"] = "0" * 64
        self.assertEqual(self.invoke(), 4)
        self.assertFalse((self.dir / "out").exists())
        (self.dir / "out").mkdir()
        (self.dir / "out" / "keep").write_text("preserved")
        self.assertEqual(self.invoke(), 4)
        self.assertEqual((self.dir / "out" / "keep").read_text(), "preserved")

    def test_cross_attempt_file_assignment_and_hardlink(self):
        self.plan["last_attempt"] = 2
        self.plan["attempts"].append({"number": 2, "state": "success"})
        row = dict(self.plan["files"][0], attempt=2)
        self.plan["files"].append(row)
        self.assertEqual(self.invoke(), 4)
        link = self.originals / "other.jsonl"
        link.hardlink_to(self.originals / "agent-session.jsonl")
        row["path"] = link.name
        self.assertEqual(self.invoke(), 4)
        link.unlink()
        shutil.copyfile(self.originals / "agent-session.jsonl", link)
        self.assertEqual(self.invoke("independent-assignments"), 0)

    def test_conflicting_run_artifact_role_and_foreign_source(self):
        original = deepcopy(self.plan)
        for change in (
            "foreign",
            "duplicate-role",
            "same-archive",
            "escape",
            "member",
            "origin",
            "handoff",
        ):
            self.plan = deepcopy(original)
            a, b = self.plan["files"][:2]
            if change == "foreign":
                a["run_id"] = "5"
            if change == "duplicate-role":
                self.plan["files"].append(a)
            if change == "same-archive":
                a["artifact_id"] = b["artifact_id"] = 1
            if change == "escape":
                (self.dir / "outside").write_text("original")
                (self.originals / "external").symlink_to(self.dir / "outside")
                a["path"] = "external"
            if change == "member":
                a["archive_member"] = "safe-output-items.jsonl"
            if change == "origin":
                a["origin"] = []
            if change == "handoff":
                self.plan["handoff"] = {"from": 1, "to": 2}
            with self.subTest(change=change):
                self.assertEqual(self.invoke(), 4)

    def test_missing_attempt_prevents_marker_from_electing_one_candidate(self):
        self.plan["last_attempt"] = 2
        b = json.loads((self.originals / "agent-session.jsonl").read_bytes().splitlines()[0])[
            "data"
        ]["arguments"]["body"]
        self.assertEqual(self.invoke(selector=["--marker", b]), 3)
        self.assertIn("ORIGINAL_SESSION_MISSING", self.sink.getvalue())
        self.assertEqual(self.invoke("explicit"), 0)
        self.assertIn(
            {"attempt": 2, "role": "session"},
            self.load(self.dir / "explicit" / "evidence-provenance.v1.json")["input_gaps"],
        )

    def test_recorded_401_and_malformed_descriptor(self):
        f = self.plan["files"][0]
        del f["path"]
        f.update(
            unavailable="HTTP_401",
            observed_at="2026-12-02T08:00:00Z",
            endpoint="https://api.github.com/repos/example/maintenance/actions/artifacts/1/zip",
        )
        self.assertEqual(self.invoke("recorded"), 0)
        d = self.load(self.dir / "recorded" / "run-evidence.json")["attempts"][0]["session"]
        self.assertEqual(verify.observation(d, "agent")["reason"], "HTTP_401")
        for extra in [
            {"sha256": "0" * 64},
            {"observed_at": "now"},
            {"unavailable": ["HTTP_401"]},
            {"path": "agent-session.jsonl"},
        ]:
            self.plan["files"][0] = {**f, **extra}
            self.assertEqual(self.invoke(), 4)
        with self.assertRaises(verify.Decision) as caught:
            verify.observation(dict(d, path="agent-session.jsonl"), "agent")
        self.assertEqual(caught.exception.state, "INVALID_INPUT")

    def test_blank_marker_stops_before_hosted_acquisition(self):
        with patch.object(
            select_request.downstream,
            "all_rows",
            side_effect=AssertionError("acquisition attempted"),
        ):
            with self.assertRaises(verify.Decision):
                select_request.nominate({}, "", self.originals)

    def test_explicit_cli_needs_no_json_or_manual_hash(self):
        args = [
            "--input-dir",
            str(self.originals),
            "--repository",
            self.plan["repository"],
            "--workflow",
            self.plan["workflow"],
            "--pr",
            str(self.plan["pr"]),
            "--run-id",
            self.plan["run_id"],
            "--last-attempt",
            "1",
            "--create-only",
            "--attempt",
            "1",
            "success",
            "--tool-call-id",
            self.call,
            "--destination",
            "result-comment.json",
            "--out-dir",
            str(self.dir / "cli"),
        ]
        for row in self.plan["files"]:
            args += ["--file", "1", row["role"], row["path"]]
        with contextlib.redirect_stdout(self.sink):
            self.assertEqual(prep.main(args), 0)
        self.assertTrue(
            all(
                a["origin"] == "adopter_declared"
                for a in self.load(self.dir / "cli" / "evidence-provenance.v1.json")["assignments"]
            )
        )
