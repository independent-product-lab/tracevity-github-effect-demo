"""Write or authenticate one scoped task assignment, independent of a destination."""

from datetime import datetime
import io
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

import downstream
import verify

FILENAME = "task-handoff.v1.json"
SCHEMA = "tracevity-task-handoff.v1"
JOB_NAME = "Select the original request from the trusted task"
UPLOAD_STEP = "Archive the task assignment and original selection"
RECEIPT_STEP = "Record this task handoff upload"
MAX_ARCHIVE = 128 * 1024
MAX_DOCUMENT = 4096


def validate_handoff(
    value, repository, run_id, run_attempt, workflow, revision, lock_digest
):
    """Check the closed document against independently resolved producer coordinates."""
    fixed = {
        "schema_version": SCHEMA,
        "repository": repository,
        "run_id": str(run_id),
        "attempt": run_attempt,
        "workflow": workflow,
        "workflow_sha": revision,
        "reviewed_lock_sha256": lock_digest,
        "object": "github.issue_comment",
        "operation": "create",
    }
    if not downstream.safe_scope({**fixed, "last_attempt": run_attempt}):
        verify.invalid(
            "The producer handoff requires a supported repository, workflow, run and attempt."
        )
    if not verify.matches(r"[0-9a-f]{40}", revision) or not verify.matches(
        r"[0-9a-f]{64}", lock_digest
    ):
        verify.invalid(
            "The producer handoff requires a reviewed workflow revision and lock digest."
        )
    extra = {"pr", "assignment", "selection_status", "original_tool_call_id"}
    if (
        not isinstance(value, dict)
        or set(value) != set(fixed) | extra
        or any(value[k] != v for k, v in fixed.items())
        or type(value["attempt"]) is not int
        or not verify.positive(value["pr"])
    ):
        verify.invalid(
            "The task handoff disagrees with the producer scope or has an invalid shape."
        )
    assignment = value["assignment"]
    if (
        not isinstance(assignment, dict)
        or set(assignment) != {"kind", "value"}
        or assignment["kind"] != "first_line_marker"
        or not isinstance(assignment["value"], str)
        or not 1 <= len(assignment["value"].encode()) <= 200
        or any(ord(c) < 32 or ord(c) == 127 for c in assignment["value"])
    ):
        verify.invalid("Supply the trusted task's single preassigned marker line.")
    state = value["selection_status"]
    call = value["original_tool_call_id"]
    if (
        state not in ("SELECTED", "MISSING", "AMBIGUOUS", "UNAVAILABLE", "INVALID")
        or (state == "SELECTED" and not verify.matches(verify.CALL, call))
        or (state != "SELECTED" and call is not None)
    ):
        verify.invalid(
            "The producer handoff has no consistent original-selection state."
        )
    return value


def write_handoff(path, scope, revision, marker, state, expected):
    lock = Path(scope["workflow"]).read_bytes()
    if not downstream.pinned_create_profile(lock, scope["repository"], scope["workflow"]):
        verify.invalid(
            "The checked-out workflow is outside the supported create-only profile."
        )
    digest = downstream.sha256(lock)
    value = {
        "schema_version": SCHEMA,
        "repository": scope["repository"],
        "pr": scope["pr"],
        "run_id": scope["run_id"],
        "attempt": scope["last_attempt"],
        "workflow": scope["workflow"],
        "workflow_sha": revision,
        "reviewed_lock_sha256": digest,
        "object": scope["object"],
        "operation": scope["operation"],
        "assignment": {"kind": "first_line_marker", "value": marker},
        "selection_status": state,
        "original_tool_call_id": expected["tool_call_id"] if expected else None,
    }
    validate_handoff(
        value,
        scope["repository"],
        scope["run_id"],
        scope["last_attempt"],
        scope["workflow"],
        revision,
        digest,
    )
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2)
        handle.write("\n")


def single(rows, message):
    if len(rows) != 1:
        verify.invalid(message)
    return rows[0]


def load_handoff(repository, run_id, run_attempt, workflow, revision, lock_digest):
    """GET a named provider artifact only when the trusted selector job attests its ID and digest."""
    if (
        not downstream.safe_scope(
            {
                "repository": repository,
                "run_id": str(run_id),
                "workflow": workflow,
                "last_attempt": run_attempt,
            }
        )
        or not verify.matches(r"[0-9a-f]{40}", revision)
        or not verify.matches(r"[0-9a-f]{64}", lock_digest)
    ):
        verify.invalid(
            "Resolve the supported run, reviewed workflow, revision and attempt first."
        )
    repo = f"repos/{repository}"
    run = f"{repo}/actions/runs/{run_id}"
    artifacts = downstream.all_rows(run + "/artifacts", "artifacts")
    name = f"tracevity-task-handoff-{run_attempt}"
    named = [a for a in artifacts if a.get("name") == name]
    if not named:
        return None
    item = single(named, "Multiple physical uploads claim the same task handoff.")
    if not verify.positive(item.get("id")) or str(
        (item.get("workflow_run") or {}).get("id")
    ) != str(run_id):
        verify.invalid("The task handoff artifact is outside the selected run.")
    archive_url = f"{repo}/actions/artifacts/{item['id']}/zip"
    if item.get("expired"):
        raise downstream.Unavailable("EXPIRED", archive_url)
    digest = item.get("digest")
    if (
        not verify.matches(r"sha256:[0-9a-f]{64}", digest)
        or not verify.positive(item.get("size_in_bytes"))
        or item["size_in_bytes"] > MAX_ARCHIVE
    ):
        verify.invalid("The task handoff archive metadata is invalid.")
    jobs = downstream.all_rows(f"{run}/attempts/{run_attempt}/jobs", "jobs")
    job = single(
        [
            j
            for j in jobs
            if j.get("name") == JOB_NAME
            and j.get("run_attempt") == run_attempt
            and str(j.get("run_id")) == str(run_id)
        ],
        "The trusted selector job is absent or ambiguous.",
    )
    if not verify.positive(job.get("id")):
        verify.invalid("The selector job has no physical job ID.")
    steps = job.get("steps", [])
    upload = single(
        [
            s
            for s in steps
            if s.get("name") == UPLOAD_STEP and s.get("conclusion") == "success"
        ],
        "The selector did not complete its task handoff upload.",
    )
    receipt_step = single(
        [
            s
            for s in steps
            if s.get("name") == RECEIPT_STEP and s.get("conclusion") == "success"
        ],
        "The selector did not record its task handoff upload receipt.",
    )
    try:

        def time_at(value):
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if stamp.utcoffset() is None:
                raise ValueError
            return stamp

        if (
            not time_at(upload["started_at"])
            <= time_at(item["created_at"])
            <= time_at(upload["completed_at"])
        ):
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError):
        verify.invalid(
            "The task handoff upload cannot be assigned to the selector step."
        )
    if not verify.positive(receipt_step.get("number")):
        verify.invalid("The trusted receipt step has no provider step number.")
    logs_url = f"{repo}/actions/jobs/{job['id']}/steps/{receipt_step['number']}/logs"
    logs = downstream.api(logs_url, binary=True)
    if len(logs) > 4 * 1024 * 1024:
        verify.invalid("The selector job log exceeds the supported read limit.")
    receipts = re.findall(
        rb"^(?:[0-9T:.Z+-]+ )?TRACEVITY_HANDOFF_UPLOAD ([1-9][0-9]*) ([0-9a-f]{64})\r?$",
        logs,
        re.MULTILINE,
    )
    if receipts != [(str(item["id"]).encode(), digest[7:].encode())]:
        verify.invalid(
            "The trusted selector job did not attest this artifact ID and SHA-256."
        )
    blob = downstream.api(archive_url, binary=True)
    if len(blob) > MAX_ARCHIVE or downstream.sha256(blob) != digest[7:]:
        verify.invalid("The task handoff ZIP differs from its provider digest.")
    try:
        with ZipFile(io.BytesIO(blob)) as archive:
            files = archive.infolist()
            if (
                len(files) != 1
                or files[0].filename != FILENAME
                or files[0].file_size > MAX_DOCUMENT
            ):
                verify.invalid(
                    "The task handoff ZIP must contain only its bounded JSON document."
                )
            value = verify.decode(archive.read(files[0]))
    except (BadZipFile, RuntimeError, OSError):
        verify.invalid("The task handoff ZIP is unreadable.")
    return validate_handoff(
        value, repository, run_id, run_attempt, workflow, revision, lock_digest
    )
