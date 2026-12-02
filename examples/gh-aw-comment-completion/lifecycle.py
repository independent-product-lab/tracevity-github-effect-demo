"""Run labeled, offline lifecycle examples through the released consumer and actual checklist."""

import argparse
from copy import deepcopy
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile

import offline
import verify

F = Path(__file__).resolve().parent / "fixtures"
# name, controlled change, reason, verifier exit, consumer exit, expected action
CASES = [
    (
        "intended",
        "Use the saved selected destination with the sanitized receipt chain.",
        "EXACT_REQUEST_TO_RECORD",
        0,
        0,
        "ADVANCE",
    ),
    (
        "wrong-same-pr",
        "Use the other saved, real comment on the same PR.",
        "WRONG_COMMENT",
        2,
        2,
        "INVESTIGATE",
    ),
    (
        "acknowledged-queue",
        "Retain the queued acknowledgement; set the producer in progress and omit execution and item receipts.",
        "QUEUED_ACKNOWLEDGED",
        3,
        3,
        "RECHECK",
    ),
    (
        "terminal-missing",
        "Retain the acknowledgement and omit execution/item receipts for a terminal failure.",
        "INCOMPLETE_RECEIPTS",
        3,
        3,
        "INVESTIGATE",
    ),
    (
        "repeated-one-id",
        "Repeat the successful receipts for the one recorded comment ID.",
        "EXACT_REQUEST_TO_RECORD",
        0,
        0,
        "ADVANCE",
    ),
    (
        "two-distinct-ids",
        "Add a second complete attempt for the selected request with a different output ID and comment ID.",
        "MULTIPLE_DISTINCT_COMMENTS",
        2,
        2,
        "INVESTIGATE",
    ),
    (
        "lookalike-rerun",
        "The selected request's execution failed. A later successful attempt used the same body and a different original call/output ID.",
        "NO_SUCCESSFUL_EXECUTION",
        3,
        3,
        "INVESTIGATE",
    ),
    (
        "ambiguous",
        "Two distinct original calls match the predeclared body and PR.",
        "MULTIPLE_ORIGINAL_REQUESTS",
        3,
        3,
        "INVESTIGATE",
    ),
    (
        "missing-attempt",
        "Declare a second attempt in the horizon and withhold that attempt's original records.",
        "INCOMPLETE_ATTEMPT_COVERAGE",
        3,
        3,
        "INVESTIGATE",
    ),
    (
        "conflict-with-gap",
        "Include the two observed distinct writes and withhold a third attempt.",
        "MULTIPLE_DISTINCT_COMMENTS",
        2,
        2,
        "INVESTIGATE",
    ),
    (
        "archive-401",
        "Replace the producer session with a recorded 401 archive acquisition descriptor.",
        "HTTP_401",
        3,
        3,
        "INVESTIGATE",
    ),
    (
        "rejected-hash",
        "Supply a mismatching member SHA-256 while preserving the bytes.",
        "INVALID_DATA",
        4,
        4,
        "INVESTIGATE",
    ),
    (
        "saved-needs-fresh",
        "Request fresh policy for the historical snapshot.",
        "EXACT_REQUEST_TO_RECORD",
        0,
        3,
        "INVESTIGATE",
    ),
    (
        "body-required",
        "Require exact content while the supplied snapshot checks only identity.",
        "EXACT_REQUEST_TO_RECORD",
        0,
        3,
        "INVESTIGATE",
    ),
    (
        "exact-body",
        "Add a known synthetic body, full-body hash and exact-content policy.",
        "EXACT_REQUEST_TO_RECORD",
        0,
        0,
        "ADVANCE",
    ),
    (
        "producer-origin",
        "Request authenticated producer origin for the locally supplied sanitized chain.",
        "EXACT_REQUEST_TO_RECORD",
        0,
        3,
        "INVESTIGATE",
    ),
]
ROLES = ("session", "executions", "items")


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def native(root, attempt, role):
    return [json.loads(line) for line in (root / attempt[role]["path"]).read_bytes().splitlines()]


def set_rows(root, attempt, role, rows):
    path = root / f"{role}-{attempt['number']}.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    attempt[role].update(path=path.name, sha256=verify.digest(path.read_bytes()))


def more_calls(root, attempt, call):
    session = native(root, attempt, "session")
    output = "so_secondary123"
    for row in session:
        if call:
            row["data"]["toolCallId"] = call
        if row["type"] == "tool.execution_complete":
            ack = row["data"]["result"]
            raw = json.loads(ack["content"])
            raw["output_id"] = output
            ack["content"] = json.dumps(raw)
    return session, output


def inputs(root, name):
    for f in F.iterdir():
        if f.is_file():
            shutil.copyfile(f, root / f.name)
    expect = read(root / "expected-request.json")
    bundle = read(root / "run-evidence.json")
    attempt = bundle["attempts"][0]
    good = read(root / "result-comment.json")
    other = read(root / "status-comment.json")
    destination = good
    flags = []
    if name == "wrong-same-pr":
        destination = other
    if name in ("acknowledged-queue", "terminal-missing"):
        attempt["state"] = "in_progress" if name == "acknowledged-queue" else "failure"
        del attempt["executions"], attempt["items"]
    if name == "repeated-one-id":
        for role in ("executions", "items"):
            rows = native(root, attempt, role)
            set_rows(root, attempt, role, rows + rows)
    if name in ("two-distinct-ids", "lookalike-rerun", "conflict-with-gap"):
        second = deepcopy(attempt)
        second["number"] = 2
        bundle["attempts"].append(second)
        expect["last_attempt"] = 3 if name == "conflict-with-gap" else 2
        different_call = "lookalike_rerun" if name == "lookalike-rerun" else None
        session, output = more_calls(root, attempt, different_call)
        set_rows(root, second, "session", session)
        exec_row = native(root, attempt, "executions")[0]
        item = native(root, attempt, "items")[0]
        set_rows(
            root, second, "executions", [dict(exec_row, output_id=output, url=other["html_url"])]
        )
        set_rows(root, second, "items", [dict(item, id=other["id"], url=other["html_url"])])
        second["job_comment_id"] = other["id"]
        if different_call:
            attempt.pop("job_comment_id", None)
            set_rows(root, attempt, "items", [])
            set_rows(root, attempt, "executions", [dict(exec_row, status="failure", url=None)])
    if name == "ambiguous":
        original = native(root, attempt, "session")
        additional, _ = more_calls(root, attempt, "lookalike_request")
        set_rows(root, attempt, "session", original + additional)
        expect.update(
            tool_call_id=None,
            request_body_sha256=verify.digest(original[0]["data"]["arguments"]["body"].encode()),
        )
    if name == "missing-attempt":
        expect["last_attempt"] = 2
    if name == "archive-401":
        attempt["session"] = {
            "source": "agent",
            "unavailable": "HTTP_401",
            "observed_at": "2026-12-02T08:00:00Z",
        }
    if name == "rejected-hash":
        attempt["session"]["sha256"] = "0" * 64
    if name in ("body-required", "exact-body"):
        flags += ["--require-exact-content"]
    if name == "exact-body":
        destination = dict(good, body="Illustrative report.\n")
        expect["body_sha256"] = verify.digest(destination["body"].encode())
    if name == "producer-origin":
        flags += ["--producer-origin", "provider"]
    write(root / "expected-request.json", expect)
    write(root / "run-evidence.json", bundle)
    write(root / "destination.json", destination)
    return flags


def run(base, selected):
    base.mkdir(mode=0o700, parents=True, exist_ok=False)
    rows = []
    for name, alteration, reason, verifier_exit, consumer_exit, action in CASES:
        if selected and selected != name:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            flags = inputs(root, name)
            out = base / name
            cmd = [
                sys.executable,
                str(offline.HERE / "decision.py"),
                "--expect",
                str(root / "expected-request.json"),
                "--bundle",
                str(root / "run-evidence.json"),
                "--from-file",
                str(root / "destination.json"),
                "--policy",
                "fresh" if name == "saved-needs-fresh" else "historical",
                "--out-dir",
                str(out),
                *flags,
            ]
            p = subprocess.run(cmd, check=False)
            row = offline.witness(out, p.returncode)
        report = read(out / "completion-report.v1.json")
        decision = read(out / "completion-decision.v1.json")
        note = (out / "note.md").read_text(encoding="utf-8")
        row.update(
            controlled_change=alteration,
            reasons=report["reasons"],
            verdict=report["verdict"],
            decision_reason=decision["decision_reason"],
            next_evidence=report["next_evidence"],
            note=note,
            missing_attempts=report["coverage"]["missing_attempts"],
        )
        goal = (
            verifier_exit,
            consumer_exit,
            consumer_exit,
            action,
            "ADVANCED" if action == "ADVANCE" else "OPEN",
        )
        actual = (
            row["verifier_exit"],
            row["consumer_exit"],
            row["checklist_exit"],
            row["action"],
            row["state"],
        )
        row["matched"] = (
            reason in row["reasons"]
            and actual == goal
            and bool(note.strip())
            and (name != "conflict-with-gap" or 3 in row["missing_attempts"])
            and (
                name != "ambiguous" or report["provenance"]["destination"]["kind"] == "NOT_ACQUIRED"
            )
        )
        rows.append(row)
    write(base / "lifecycle-results.json", rows)
    for r in rows:
        print(
            r["case"],
            r["reasons"],
            r["verifier_exit"],
            r["consumer_exit"],
            r["action"],
            r["state"],
            "OK" if r["matched"] else "FAILED",
        )
    return 0 if all(r["matched"] for r in rows) else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--case", choices=[c[0] for c in CASES])
    a = p.parse_args()
    sys.exit(run(a.out_dir, a.case))
