#!/usr/bin/env python3
"""Verify a selected gh-aw 1.4.2 comment using local receipts and one optional GET."""

import argparse
import hashlib
import http.client
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


PROFILE = "gh-aw-1.4.2-add-comment"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
EXITS = {
    "ESTABLISHED": 0,
    "PENDING": 3,
    "MISSING_EVIDENCE": 3,
    "ACQUISITION_UNAVAILABLE": 3,
    "AMBIGUOUS": 3,
    "CONTRADICTORY": 2,
    "INVALID_INPUT": 4,
    "UNSUPPORTED": 5,
    "INTERNAL_ERROR": 70,
}
LIMIT = 64 * 1024 * 1024
HASH = r"[a-f0-9]{64}"
REPO = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}"
CALL = r"[A-Za-z0-9_:-]{1,200}"
OUTPUT = r"so_[A-Za-z0-9_-]{12}"
PENDING_STATES = {"queued", "in_progress"}
TERMINAL = {
    "success",
    "failure",
    "cancelled",
    "skipped",
    "timed_out",
    "neutral",
    "action_required",
    "stale",
    "startup_failure",
}
UNAVAILABLE = {"HTTP_403", "HTTP_404", "EXPIRED", "RATE_LIMITED", "NETWORK_ERROR", "DOWNLOAD_FAILED"}
SOURCES = {"session": "agent", "executions": "safe-outputs-items", "items": "safe-outputs-items"}
EXPECT_FIELDS = {
    "repository",
    "pr",
    "operation",
    "object",
    "tool_call_id",
    "workflow",
    "run_id",
    "last_attempt",
    "claim_scope",
    "body_sha256",
    "request_body_sha256",
}


class Decision(Exception):
    def __init__(self, state, reason, claim, next_evidence):
        self.state = state
        self.reason = reason
        self.claim = claim
        self.next_evidence = next_evidence


def stop(state, reason, explanation, next_evidence=()):
    raise Decision(state, reason, "Cannot confirm. " + explanation, list(next_evidence))


def invalid(message):
    stop("INVALID_INPUT", "INVALID_DATA", message, ["Supply valid profile inputs."])


def missing(reason, message, evidence):
    stop("MISSING_EVIDENCE", reason, message, [evidence])


def contradiction(reason, message):
    stop(
        "CONTRADICTORY",
        reason,
        message,
        ["Reconcile the conflicting records before reporting completion."],
    )


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def positive(value):
    return type(value) is int and 0 < value <= (2**63 - 1)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        invalid("A JSON object contains a repeated field.")
    return obj


def decode(raw):
    try:
        return json.loads(
            raw.decode("utf-8") if isinstance(raw, bytes) else raw,
            object_pairs_hook=unique_keys,
            parse_constant=lambda _: invalid("A JSON number is invalid."),
        )
    except (ValueError, UnicodeError, RecursionError):
        invalid("Supply UTF-8 JSON in the supported producer shape.")


def bounded(stream, maximum=LIMIT):
    raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        invalid("An input exceeds the supported byte limit.")
    return raw


def read(path):
    with path.open("rb") as stream:
        return bounded(stream)


def obj(value):
    if not isinstance(value, dict):
        invalid("Expected a JSON object.")
    return value


def new_report():
    return {
        "schema_version": "1",
        "profile": PROFILE,
        "expected": {},
        "request": {},
        "coverage": {"attempts_inspected": [], "missing_attempts": [], "input_gaps": []},
        "provenance": {"workflow_inputs": [], "destination": {"kind": "NOT_ACQUIRED"}},
        "candidates": {},
        "cross_checks": [],
        "checked": [],
        "unchecked": [
            "receipt_authenticity",
            "unlogged_writes",
            "semantic_content_quality",
            "exact_content",
            "fresh_destination",
            "request_to_record",
        ],
        "trace_linkage": "NOT_EVALUATED",
        "request_to_record": "NOT_ESTABLISHED",
    }


def checked(report, claim):
    report["checked"].append(claim)
    if claim in report["unchecked"]:
        report["unchecked"].remove(claim)


def expectation(report, expected):
    obj(expected)
    if set(expected) - EXPECT_FIELDS:
        invalid("The expectation contains unrecognized selectors.")
    if not matches(REPO, expected.get("repository")) or expected["repository"].split("/")[1] in {
        ".",
        "..",
    }:
        invalid("Select a GitHub owner/repository.")
    if not positive(expected.get("pr")) or not matches(r"[1-9][0-9]{0,18}", expected.get("run_id")):
        invalid("Select a positive PR number and a decimal run ID string.")
    if not matches(r"\.github/workflows/[A-Za-z0-9_.-]{1,200}\.ya?ml", expected.get("workflow")):
        invalid("Select the workflow path under .github/workflows.")
    if not positive(expected.get("last_attempt")) or expected["last_attempt"] > 100:
        invalid("Select a bounded run-attempt range from 1 through last_attempt (maximum 100).")
    if expected.get("claim_scope") not in ("historical_snapshot", "fresh_destination"):
        invalid("Select historical_snapshot or fresh_destination.")
    for key in ("operation", "object"):
        if not matches(r"[A-Za-z0-9_.-]{1,80}", expected.get(key)):
            invalid("Supply the expected operation and object.")
    for key in ("request_body_sha256", "body_sha256"):
        if key in expected and not matches(HASH, expected[key]):
            invalid("Supply an exact lowercase SHA-256 for the requested content check.")
    if expected.get("tool_call_id") is None:
        if "request_body_sha256" not in expected:
            invalid("Select the original tool call or supply its predeclared exact request body digest.")
    elif not matches(CALL, expected["tool_call_id"]):
        invalid("The selected tool-call ID is invalid.")
    report["expected"] = dict(expected)
    report["coverage"].update(
        run_id=expected["run_id"], last_attempt=expected["last_attempt"], workflow=expected["workflow"]
    )
    if expected["operation"] != "create" or expected["object"] != "github.issue_comment":
        stop(
            "UNSUPPORTED",
            "UNSUPPORTED_OPERATION_OR_OBJECT",
            f"The selected operation {expected['operation']} on {expected['object']} is outside this profile.",
        )


def observation(descriptor, origin):
    if descriptor.get("source") != origin or descriptor.get("unavailable") not in UNAVAILABLE:
        invalid("The unavailable input must identify its acquisition source and a supported error.")
    stamp = descriptor.get("observed_at")
    try:
        if not matches(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})",
            stamp,
        ):
            raise ValueError
        dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if dt.utcoffset() is None or len(stamp) > 40:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        invalid("Record the acquisition error with a timezone-qualified observation time.")
    meta = {}
    endpoint = descriptor.get("endpoint")
    if endpoint is not None:
        # Only explicitly supported API paths can be copied into a report or CI summary.
        github_path = (
            rf"https://api\.github\.com/repos/{REPO}/"
            r"(?:actions/runs/[0-9]+(?:/artifacts|/attempts/[0-9]+/jobs)?"
            r"(?:\?per_page=100&page=[0-9]+)?|actions/artifacts/[0-9]+/zip|"
            r"contents/\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml\?ref=[a-f0-9]{40})"
        )
        if not matches(github_path, endpoint):
            invalid("The attempted acquisition must identify a supported GitHub API endpoint.")
        meta["endpoint"] = endpoint
    return {
        **meta,
        "source": origin,
        "kind": "ACQUISITION_UNAVAILABLE",
        "reason": descriptor["unavailable"],
        "observed_at": stamp,
    }


class Inputs:
    def __init__(self, root, report):
        self.root = root.resolve()
        self.report = report
        self.inaccessible = []
        self.gaps = report["coverage"]["input_gaps"]

    def record(self, attempt, role, meta):
        self.report["provenance"]["workflow_inputs"].append(dict(meta, attempt=attempt, role=role))

    def rows(self, attempt, role):
        number = attempt["number"]
        descriptor = attempt.get(role)
        origin = SOURCES[role]
        if descriptor is None:
            self.gaps.append(f"attempt {number} {role}")
            self.record(number, role, {"source": origin, "kind": "NOT_SUPPLIED"})
            return []
        obj(descriptor)
        if "unavailable" in descriptor:
            data = observation(descriptor, origin)
            self.record(number, role, data)
            self.gaps.append(f"attempt {number} {role}")
            self.inaccessible.append(data["reason"])
            return []
        if descriptor.get("source") != origin or not matches(HASH, descriptor.get("sha256")):
            invalid("Each attempt file must identify its producer artifact and SHA-256.")
        name = descriptor.get("path")
        if not isinstance(name, str) or not name or Path(name).is_absolute() or ".." in Path(name).parts:
            invalid("Use a relative artifact path within the bundle directory.")
        path = (self.root / name).resolve()
        if not path.is_relative_to(self.root):
            invalid("The artifact path escapes the bundle directory.")
        try:
            raw = read(path)
        except OSError:
            data = {
                "kind": "ACQUISITION_UNAVAILABLE",
                "source": origin,
                "reason": "LOCAL_READ_FAILED",
                "observed_at": utc(),
            }
            self.record(number, role, data)
            self.gaps.append(f"attempt {number} {role}")
            self.inaccessible.append(data["reason"])
            return []
        value = digest(raw)
        if value != descriptor["sha256"]:
            invalid("An artifact digest does not match the bundle.")
        meta = {"kind": "USER_PROVIDED", "source": origin, "sha256": value}
        if "artifact_id" in descriptor or "archive_sha256" in descriptor:
            if not positive(descriptor.get("artifact_id")) or not matches(
                HASH, descriptor.get("archive_sha256")
            ):
                invalid("Record a numeric GitHub artifact ID and its archive SHA-256 together.")
            meta.update(
                artifact_id=descriptor["artifact_id"], archive_sha256=descriptor["archive_sha256"]
            )
        self.record(number, role, meta)
        inspected = self.report["coverage"]["attempts_inspected"]
        if number not in inspected:
            inspected.append(number)
            inspected.sort()
        return [obj(decode(line)) for line in raw.splitlines() if line.strip()]

    def require_access(self):
        if self.inaccessible:
            stop(
                "ACQUISITION_UNAVAILABLE",
                self.inaccessible[0],
                "A required producer artifact could not be read.",
                ["Obtain the original attempt-scoped artifact."],
            )


def setup_bundle(report, expected, bundle):
    obj(bundle)
    if bundle.get("profile") != PROFILE:
        stop("UNSUPPORTED", "UNKNOWN_PROFILE", "Supply files from the pinned gh-aw 1.4.2 producer.")
    if any(bundle.get(key) != expected[key] for key in ("workflow", "repository", "run_id")):
        contradiction(
            "WRONG_RUN_SCOPE",
            "The bundle's workflow, repository or run differs from the selected scope.",
        )
    if "unavailable" in bundle:
        meta = observation(obj(bundle["unavailable"]), "workflow")
        report["provenance"]["workflow_inputs"].append(dict(meta, role="workflow"))
        stop(
            "ACQUISITION_UNAVAILABLE",
            meta["reason"],
            "The producer workflow could not be checked.",
            ["Obtain the pinned workflow configuration."],
        )
    if bundle.get("create_only") is not True:
        stop(
            "UNSUPPORTED",
            "CREATE_MODE_UNVERIFIED",
            "The producer must use the reviewed create-only add-comment configuration.",
        )
    checked(report, "declared_producer_scope")
    rows = bundle.get("attempts")
    if not isinstance(rows, list):
        invalid("Supply an attempts array.")
    attempts = {}
    for attempt in rows:
        n = obj(attempt).get("number")
        if not positive(n) or n > expected["last_attempt"] or n in attempts:
            invalid("Attempt numbers must be unique and within the selected run range.")
        if attempt.get("state") not in PENDING_STATES | TERMINAL | {"unknown"}:
            invalid("Record each attempt's safe_outputs job state.")
        attempts[n] = attempt
    coverage = report["coverage"]
    coverage["missing_attempts"] = sorted(set(range(1, expected["last_attempt"] + 1)) - set(attempts))
    coverage["safe_outputs_states"] = {str(n): attempts[n]["state"] for n in sorted(attempts)}
    return [attempts[n] for n in sorted(attempts)]


def get_events(rows):
    for row in rows:
        if row.get("type") in ("tool.execution_start", "tool.execution_complete"):
            yield row["type"], obj(row.get("data"))


def select_call(report, expected, events, inputs):
    call = expected.get("tool_call_id")
    if call is not None:
        report["request"]["tool_call_id"] = call
        return call
    candidates = set()
    for event, data in events:
        if event != "tool.execution_start" or data.get("toolName") != "safeoutputs-add_comment":
            continue
        args = obj(data.get("arguments"))
        body = args.get("body")
        if (
            str(args.get("item_number")) == str(expected["pr"])
            and isinstance(body, str)
            and digest(body.encode()) == expected["request_body_sha256"]
            and matches(CALL, data.get("toolCallId"))
        ):
            candidates.add(data["toolCallId"])
    report["candidates"]["tool_call_ids"] = sorted(candidates)
    inputs.require_access()
    if not candidates:
        missing(
            "ORIGINAL_REQUEST_MISSING",
            "No original request matches the predeclared task body and PR.",
            "Supply the original tool execution start or select its tool-call ID.",
        )
    if len(candidates) > 1:
        stop(
            "AMBIGUOUS",
            "MULTIPLE_ORIGINAL_REQUESTS",
            "More than one original request matches the selector.",
            ["Select the exact original tool-call ID."],
        )
    call = candidates.pop()
    report["request"]["tool_call_id"] = call
    return call


def ack(data, strict):
    if data.get("toolName") != "safeoutputs-add_comment" or data.get("success") is not True:
        return None
    result = data.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("content"), str):
        if strict:
            invalid("The selected completion lacks the pinned result.content string.")
        return None
    try:
        value = obj(decode(result["content"]))
    except Decision:
        if strict:
            raise
        return None
    out = value.get("output_id")
    if value.get("result") != "success":
        return None
    if not matches(OUTPUT, out):
        if strict:
            missing(
                "OUTPUT_ID_MISSING",
                "The successful completion lacks a supported output_id.",
                "Obtain the server-generated output_id for the selected tool call.",
            )
        return None
    return out


def request_outputs(report, expected, events, call, inputs):
    starts = set()
    outputs = set()
    owners = {}
    for event, data in events:
        selected = data.get("toolCallId") == call
        if selected and data.get("toolName") != "safeoutputs-add_comment":
            stop(
                "UNSUPPORTED",
                "UNSUPPORTED_TOOL",
                "The selected call does not use safeoutputs-add_comment.",
            )
        if event == "tool.execution_start" and selected:
            args = obj(data.get("arguments"))
            if args.get("target") not in (None, "issue") or any(
                args.get(k) is not None
                for k in ("comment_id", "commentId", "comment-id", "reply_to_id", "discussion_number")
            ):
                stop(
                    "UNSUPPORTED",
                    "COMMENT_REUSE_OR_OTHER_TARGET",
                    "The selected request may update a comment or target another object.",
                )
            if any(
                k in args and str(args[k]) != str(expected["pr"])
                for k in ("item_number", "issue_number", "pr-number")
            ):
                contradiction("WRONG_REQUEST_TARGET", "The selected request names another PR.")
            if any(k in args and args[k] != expected["repository"] for k in ("repo", "repository")):
                contradiction("WRONG_REQUEST_TARGET", "The selected request names another repository.")
            if "request_body_sha256" in expected:
                body = args.get("body")
                if not isinstance(body, str) or digest(body.encode()) != expected["request_body_sha256"]:
                    contradiction(
                        "WRONG_REQUEST_CONTENT",
                        "The original request differs from the predeclared task body.",
                    )
            starts.add(digest(json.dumps(args, sort_keys=True).encode()))
        if event == "tool.execution_complete":
            out = ack(data, selected)
            if out:
                owners.setdefault(out, set()).add(data.get("toolCallId"))
                if selected:
                    outputs.add(out)
    report["candidates"]["output_ids"] = sorted(outputs)
    if not starts or not outputs:
        inputs.require_access()
        missing(
            "ORIGINAL_REQUEST_MISSING",
            "The original request start or successful queue acknowledgment is missing.",
            "Obtain the selected tool start and completion from the original agent session.",
        )
    if len(starts) != 1 or any(owners[out] != {call} for out in outputs):
        stop(
            "AMBIGUOUS",
            "AMBIGUOUS_ORIGINAL_REQUEST",
            "Request or output identities resolve to more than one interpretation.",
            ["Supply an unambiguous original request and server-generated output ID."],
        )
    if len(outputs) == 1:
        report["request"]["output_id"] = next(iter(outputs))
    checked(report, "original_request_and_queue_ack")
    return outputs


def execution_id(url, expected):
    if not isinstance(url, str):
        missing(
            "EXECUTION_URL_MISSING",
            "The successful execution lacks a comment URL.",
            "Obtain the complete execution receipt.",
        )
    if "#discussion_r" in url or "/pulls/comments/" in url or "#pullrequestreview-" in url:
        stop(
            "UNSUPPORTED",
            "INLINE_REVIEW_COMMENT",
            "The execution identifies a review rather than a top-level conversation comment.",
        )
    prefix = f"https://github.com/{expected['repository']}/pull/{expected['pr']}#issuecomment-"
    if not url.startswith(prefix) or not matches(r"[1-9][0-9]{0,18}", url[len(prefix) :]):
        contradiction(
            "WRONG_EXECUTION_TARGET", "The execution URL differs from the expected PR conversation."
        )
    return int(url[len(prefix) :])


def inspect_receipts(report, expected, attempts, inputs, outputs, ack_attempts, observed_horizon):
    effects = set()
    local_gaps = []
    unresolved_job_id = False
    seen_execution = False
    for attempt in attempts:
        n = attempt["number"]
        rows = inputs.rows(attempt, "executions")
        items = inputs.rows(attempt, "items")
        chosen = [row for row in rows if row.get("output_id") in outputs]
        if chosen:
            seen_execution = True
        elif n in ack_attempts and attempt["state"] in TERMINAL:
            local_gaps.append(f"attempt {n} execution for the acknowledged output")
        for row in chosen:
            if row.get("type") != "add_comment":
                contradiction(
                    "EXECUTION_TYPE_MISMATCH",
                    "The selected output was executed with another operation type.",
                )
            if (
                row.get("status") != "success"
                or row.get("staged") is not False
                or row.get("operation_outcome") == "indeterminate"
            ):
                # Even with a success elsewhere an indeterminate write may have created another comment.
                if (
                    row.get("operation_outcome") == "indeterminate"
                    or row.get("status") not in ("failed", "failure", "skipped")
                    or row.get("url")
                ):
                    local_gaps.append(f"attempt {n} definitive execution outcome")
                continue
            if not row.get("url"):
                local_gaps.append(f"attempt {n} final execution URL")
                continue
            cid = execution_id(row.get("url"), expected)
            effects.add(cid)
            linked = [i for i in items if i.get("url") == row["url"] or i.get("id") == cid]
            if not linked:
                local_gaps.append(f"attempt {n} agreeing item receipt")
            for item in linked:
                target = item.get("target")
                if not isinstance(target, dict):
                    local_gaps.append(f"attempt {n} item target")
                    continue
                if (
                    not all(
                        positive(value)
                        for value in (item.get("id"), item.get("number"), target.get("number"))
                    )
                    or item.get("id") != cid
                    or item.get("url") != row["url"]
                    or item.get("repo") != expected["repository"]
                    or item.get("number") != expected["pr"]
                    or item.get("provider") != "github"
                    or item.get("status") != "success"
                    or item.get("type") != "add_comment"
                    or target.get("number") != expected["pr"]
                    or target.get("repository") != expected["repository"]
                    or target.get("provider") != "github"
                ):
                    contradiction(
                        "ITEM_RECEIPT_MISMATCH",
                        "The item receipt conflicts with the selected execution or target.",
                    )
        job_id = attempt.get("job_comment_id")
        if job_id is not None:
            if not positive(job_id):
                invalid("The optional job comment ID must be a positive integer.")
            first = next(
                (
                    row
                    for row in rows
                    if row.get("type") == "add_comment"
                    and row.get("status") == "success"
                    and row.get("staged") is False
                    and row.get("url")
                ),
                None,
            )
            explained = False
            if first:
                first_url = first["url"]
                explained = (
                    isinstance(first_url, str)
                    and first_url.endswith(f"#issuecomment-{job_id}")
                    and any(
                        i.get("id") == job_id
                        and i.get("url") == first_url
                        and i.get("status") == "success"
                        and i.get("type") == "add_comment"
                        for i in items
                    )
                )
            report["cross_checks"].append(
                {"attempt": n, "job_comment_id": job_id, "first_success_explained": explained}
            )
            if not explained:
                unresolved_job_id = True
    report["candidates"]["comment_ids"] = sorted(effects)
    if len(effects) > 1:
        contradiction(
            "MULTIPLE_DISTINCT_COMMENTS",
            "The selected request has successful executions for multiple distinct comments.",
        )
    if observed_horizon != expected["last_attempt"]:
        missing(
            "ATTEMPT_HORIZON_CHANGED",
            "The observed run-attempt horizon differs from the selected horizon.",
            "Select the current horizon and reacquire all relevant attempts.",
        )
    inputs.require_access()
    if len(outputs) > 1:
        stop(
            "AMBIGUOUS",
            "MULTIPLE_OUTPUT_IDS",
            "The selected call has multiple server-generated output IDs.",
            ["Identify the original request and reconcile the acknowledgments."],
        )
    if report["coverage"]["missing_attempts"]:
        missing(
            "INCOMPLETE_ATTEMPT_COVERAGE",
            "Relevant run attempts are missing.",
            "Obtain all attempts from 1 through the selected last attempt.",
        )
    if any(a["state"] == "unknown" for a in attempts):
        missing(
            "ATTEMPT_STATE_UNKNOWN",
            "A relevant safe_outputs job state is unknown.",
            "Obtain terminal state for every relevant attempt.",
        )
    pending = [a for a in attempts if a["state"] in PENDING_STATES]
    if pending:
        if (
            not effects
            and not seen_execution
            and len(pending) == 1
            and pending[0]["number"] == expected["last_attempt"]
            and pending[0]["number"] in ack_attempts
        ):
            # A missing earlier attempt artifact still blocks a queued-only statement.
            prefix = f"attempt {pending[0]['number']} "
            if not local_gaps and all(gap.startswith(prefix) for gap in inputs.gaps):
                raise Decision(
                    "PENDING",
                    "QUEUED_ACKNOWLEDGED",
                    f"The comment request is queued for PR {expected['pr']}. Creation has not yet been verified.",
                    ["Obtain terminal execution and item receipts and the exact destination record."],
                )
        missing(
            "ATTEMPT_NOT_TERMINAL",
            "A relevant attempt is still running.",
            "Wait for terminal execution evidence.",
        )
    inputs.gaps.extend(local_gaps)
    if inputs.gaps:
        missing(
            "INCOMPLETE_RECEIPTS",
            "One or more required attempt records are missing or inconclusive.",
            "Obtain the indicated attempt records.",
        )
    if not effects:
        missing(
            "NO_SUCCESSFUL_EXECUTION",
            "No successful final execution links the selected output to a comment.",
            "Obtain a successful execution receipt for this output ID.",
        )
    if unresolved_job_id:
        stop(
            "AMBIGUOUS",
            "UNEXPLAINED_JOB_COMMENT_ID",
            "The published first-comment output conflicts with the available receipts.",
            ["Obtain the receipts for the first successful comment in the same job."],
        )
    checked(report, "execution_to_item_within_inspected_attempts")
    return effects.pop()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def github_get(endpoint):
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "gh-aw-comment-completion-reference/1",
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    with build_opener(NoRedirect()).open(
        Request(endpoint, headers=headers, method="GET"), timeout=15
    ) as response:
        if response.status != 200:
            raise HTTPError(endpoint, response.status, "Unexpected response", {}, None)
        return bounded(response, 2 * 1024 * 1024)


def verify_destination(report, expected, cid, args):
    endpoint = f"https://api.github.com/repos/{expected['repository']}/issues/comments/{cid}"
    origin = "NOT_ACQUIRED"
    if args.github_read:
        origin = "PROVIDER_ACQUIRED"
        meta = {"kind": "ACQUISITION_UNAVAILABLE", "endpoint": endpoint, "observed_at": utc()}
        report["provenance"]["destination"] = meta
        try:
            raw = github_get(endpoint)
        except HTTPError as error:
            meta.update(observed_at=utc(), http_status=error.code)
            stop(
                "ACQUISITION_UNAVAILABLE",
                f"HTTP_{error.code}",
                "The explicit GitHub GET did not return the selected comment.",
                ["Obtain an authorized observation of the exact comment."],
            )
        except (OSError, URLError, http.client.HTTPException):
            meta["observed_at"] = utc()
            stop(
                "ACQUISITION_UNAVAILABLE",
                "NETWORK_ERROR",
                "The GitHub GET did not complete.",
                ["Repeat only the read when access is available."],
            )
        meta.update(observed_at=utc(), http_status=200)
    elif args.from_file:
        origin = "USER_PROVIDED"
        meta = {}
        try:
            raw = read(args.from_file)
        except OSError:
            report["provenance"]["destination"] = {
                "kind": "ACQUISITION_UNAVAILABLE",
                "source": "saved_comment",
                "observed_at": utc(),
            }
            stop(
                "ACQUISITION_UNAVAILABLE",
                "LOCAL_READ_FAILED",
                "The saved destination file could not be read.",
                ["Supply the saved GitHub comment response."],
            )
    else:
        missing(
            "DESTINATION_MISSING",
            "The selected comment has no destination observation.",
            "Supply a snapshot or explicitly request the exact GitHub GET.",
        )
    meta.update(kind=origin, sha256=digest(raw))
    report["provenance"]["destination"] = meta
    value = decode(raw)
    records = value if isinstance(value, list) and not args.github_read else [value]
    if not records:
        missing(
            "DESTINATION_MISSING",
            "The snapshot contains no comment records.",
            "Obtain the receipt-selected GitHub comment.",
        )
    for record in records:
        obj(record)
        if not positive(record.get("id")):
            invalid("Each destination record needs a positive numeric comment ID.")
    report["candidates"]["destination_ids"] = sorted({r["id"] for r in records})
    choices = [r for r in records if r["id"] == cid]
    if not choices:
        contradiction(
            "WRONG_COMMENT",
            f"The supplied comment differs from comment {cid} selected by the execution receipt.",
        )
    base = f"https://github.com/{expected['repository']}/pull/{expected['pr']}#issuecomment-{cid}"
    issue_url = f"https://api.github.com/repos/{expected['repository']}/issues/{expected['pr']}"
    for record in choices:
        if "/pulls/comments/" in str(record.get("url", "")) or "#discussion_r" in str(
            record.get("html_url", "")
        ):
            stop(
                "UNSUPPORTED", "INLINE_REVIEW_COMMENT", "This is an inline pull-request review comment."
            )
        if any(k not in record for k in ("url", "html_url", "issue_url")):
            missing(
                "DESTINATION_FIELDS_MISSING",
                "The destination record lacks identifying GitHub URLs.",
                "Obtain its API URL, HTML URL and issue URL.",
            )
        if record["url"] != endpoint or record["html_url"] != base or record["issue_url"] != issue_url:
            contradiction(
                "WRONG_DESTINATION_TARGET",
                "The destination ID or URLs conflict with the selected repository and PR.",
            )
    checked(report, "destination_identity_and_target")
    if "body_sha256" in expected:
        for record in choices:
            if not isinstance(record.get("body"), str):
                missing(
                    "DESTINATION_BODY_MISSING",
                    "The selected content claim needs the exact body.",
                    "Obtain the full GitHub comment body.",
                )
            if digest(record["body"].encode("utf-8")) != expected["body_sha256"]:
                contradiction(
                    "BODY_MISMATCH", "The destination body differs from the required exact UTF-8 body."
                )
        checked(report, "exact_content")
    if origin == "PROVIDER_ACQUIRED":
        checked(report, "fresh_destination")
        claim = (
            f"Comment {cid} was present on PR {expected['pr']} when checked at {meta['observed_at']}. "
            "The execution and item receipts connect it to this request."
        )
    else:
        if expected["claim_scope"] == "fresh_destination":
            missing(
                "FRESH_DESTINATION_REQUIRED",
                "The supplied snapshot cannot establish the requested fresh observation.",
                "Request an explicit read of the exact GitHub issue comment.",
            )
        claim = f"The supplied snapshot and receipts connect this request to comment {cid} on PR {expected['pr']}."
    if "body_sha256" in expected:
        claim += " The body matched the required SHA-256 byte for byte."
    checked(report, "request_to_record")
    report["request_to_record"] = "ESTABLISHED"
    return claim


def evaluate(args):
    report = new_report()
    try:
        if args.profile != PROFILE:
            stop("UNSUPPORTED", "UNKNOWN_PROFILE", "Use the pinned gh-aw 1.4.2 add-comment profile.")
        raw_expect = read(args.expect)
        report["provenance"]["expectation"] = {"kind": "USER_PROVIDED", "sha256": digest(raw_expect)}
        expected = decode(raw_expect)
        expectation(report, expected)
        raw_bundle = read(args.bundle)
        report["provenance"]["bundle"] = {"kind": "USER_PROVIDED", "sha256": digest(raw_bundle)}
        bundle = decode(raw_bundle)
        attempts = setup_bundle(report, expected, bundle)
        observed_horizon = bundle.get("last_attempt", expected["last_attempt"])
        if not positive(observed_horizon):
            invalid("The observed attempt horizon must be a positive integer.")
        if not attempts and observed_horizon != expected["last_attempt"]:
            missing(
                "ATTEMPT_HORIZON_CHANGED",
                "The observed run-attempt horizon differs from the selected horizon.",
                "Select the current horizon and reacquire all relevant attempts.",
            )
        inputs = Inputs(args.bundle.parent, report)
        events = []
        by_attempt = {}
        for a in attempts:
            session = inputs.rows(a, "session")
            by_attempt[a["number"]] = list(get_events(session))
            events.extend(by_attempt[a["number"]])
        call = select_call(report, expected, events, inputs)
        outputs = request_outputs(report, expected, events, call, inputs)
        ack_attempts = {
            n
            for n, entries in by_attempt.items()
            if any(
                event == "tool.execution_complete"
                and data.get("toolCallId") == call
                and ack(data, True) in outputs
                for event, data in entries
            )
        }
        cid = inspect_receipts(
            report, expected, attempts, inputs, outputs, ack_attempts, observed_horizon
        )
        claim = verify_destination(report, expected, cid, args)
        report.update(
            verdict="ESTABLISHED",
            reasons=["EXACT_REQUEST_TO_RECORD"],
            allowed_claim=claim,
            next_evidence=[],
        )
    except Decision as decision:
        report.update(
            verdict=decision.state,
            reasons=[decision.reason],
            allowed_claim=decision.claim,
            next_evidence=decision.next_evidence,
        )
        if decision.state == "PENDING":
            report["request_to_record"] = "AWAITING_EXECUTION"
    except OSError:
        report.update(
            verdict="ACQUISITION_UNAVAILABLE",
            reasons=["LOCAL_READ_FAILED"],
            allowed_claim="Cannot confirm. A required local input could not be opened.",
            next_evidence=["Obtain the expectation and original run evidence bundle."],
        )
        report["provenance"]["workflow_inputs"].append(
            {"role": "local_input", "kind": "ACQUISITION_UNAVAILABLE", "observed_at": utc()}
        )
    except (TypeError, ValueError, RecursionError, OverflowError):
        report.update(
            verdict="INVALID_INPUT",
            reasons=["INVALID_DATA"],
            allowed_claim="Cannot confirm. A profile input is malformed.",
            next_evidence=["Check each field against the pinned producer shape."],
        )
    except Exception:
        # Never echo artifacts, report contents, raw exception strings or credentials into CI.
        report.update(
            verdict="INTERNAL_ERROR",
            reasons=["INTERNAL_ERROR"],
            allowed_claim="Cannot confirm. The verifier encountered an internal error.",
            next_evidence=["Investigate locally before using a completion claim."],
        )
    report["exit_code"] = EXITS[report["verdict"]]
    return report


def summary(report):
    coverage = report["coverage"]

    def numbers(values):
        return ", ".join(map(str, values)) or "none"

    lines = [
        "### Request-to-record linkage",
        report["allowed_claim"],
        f"Verdict: {report['verdict']} (exit {report['exit_code']}).",
        "Reasons: " + ", ".join(report["reasons"]) + ".",
        "Attempts inspected: " + numbers(coverage["attempts_inspected"]) + ".",
        "Missing attempts: " + numbers(coverage["missing_attempts"]) + ".",
    ]
    if coverage["input_gaps"]:
        lines.append("Input gaps: " + ", ".join(coverage["input_gaps"]) + ".")
    for key, values in report["candidates"].items():
        if values:
            lines.append(key.replace("_", " ").capitalize() + ": " + numbers(values) + ".")
    for meta in report["provenance"]["workflow_inputs"]:
        if "observed_at" in meta:
            lines.append(
                f"Acquisition: {meta['role']} ({meta.get('endpoint', meta.get('source', 'local file'))}) at {meta['observed_at']}."
            )
    dest = report["provenance"]["destination"]
    if "observed_at" in dest:
        lines.append(
            f"Observation: {dest.get('endpoint', 'saved comment file')} at {dest['observed_at']}."
        )
    lines.extend("Next evidence: " + line for line in report["next_evidence"])
    return "\n\n".join(lines) + "\n"


def example():
    matched = True
    for case in ("result", "status"):
        expected = json.loads((FIXTURES / f"{case}-expected.json").read_bytes())
        args = argparse.Namespace(
            profile=PROFILE,
            expect=FIXTURES / "expected-request.json",
            bundle=FIXTURES / "run-evidence.json",
            github_read=False,
            from_file=FIXTURES / f"{case}-comment.json",
        )
        report = evaluate(args)
        observed = {key: report[key] for key in expected}
        print(f"{case} comment | expected {json.dumps(expected, sort_keys=True)}")
        print(f"{case} comment | observed {json.dumps(observed, sort_keys=True)}")
        matched = matched and observed == expected
    return 0 if matched else 1


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(4, "Invalid arguments. See --help.\n")


def main(argv=None):
    parser = Arguments(description=__doc__)
    parser.add_argument(
        "--example", action="store_true", help="replay the two offline regression fixtures"
    )
    parser.add_argument("--profile", default=PROFILE)
    parser.add_argument("--expect", type=Path, help="independently selected request and run scope")
    parser.add_argument("--bundle", type=Path, help="manifest pointing to attempt-scoped original files")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--github-read", action="store_true", help="explicit read of the receipt-selected GitHub comment"
    )
    group.add_argument(
        "--from-file", type=Path, help="saved GitHub issue comment JSON (or an array of candidates)"
    )
    parser.add_argument(
        "--out", type=Path, help="write the v1 JSON result to this path (default stdout)"
    )
    parser.add_argument("--summary", type=Path, help="write a Markdown summary of the same result")
    args = parser.parse_args(argv)
    if args.example:
        if any(
            (
                args.expect,
                args.bundle,
                args.from_file,
                args.github_read,
                args.out,
                args.summary,
                args.profile != PROFILE,
            )
        ):
            parser.error("--example takes no other options")
        return example()
    if not args.expect or not args.bundle:
        parser.error("--expect and --bundle are required")
    report = evaluate(args)
    payload = json.dumps(report, indent=2, sort_keys=True) + "\n"
    try:
        if args.out:
            args.out.write_text(payload, encoding="utf-8")
        else:
            sys.stdout.write(payload)
        if args.summary:
            args.summary.write_text(summary(report), encoding="utf-8")
    except OSError:
        print("Cannot confirm. Failed to write completion report or summary.", file=sys.stderr)
        return EXITS["INTERNAL_ERROR"]
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
