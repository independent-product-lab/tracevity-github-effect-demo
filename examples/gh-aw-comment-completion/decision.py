"""Run one pinned completion verifier process and apply the caller's declared release policy."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from verify import scoped_message
from validate_contract import decode, satisfies, validate

HERE = Path(__file__).resolve().parent
REPORT = "completion-report.v1.json"
DECISION = "completion-decision.v1.json"
INVOCATION = "invocation.v1.json"
DETAIL = "detail.md"
NOTE = "note.md"
REPORT_SCHEMA = decode((HERE / "completion-report.v1.schema.json").read_bytes())
DECISION_SCHEMA = decode((HERE / "completion-decision.v1.schema.json").read_bytes())
EXAMPLE_VERSION = "gh-aw-comment-completion-v1.3.1"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(path, value):
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def now():
    return (
        datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    )


def selected(raw):
    try:
        obj = decode(raw) if raw is not None else None
    except (ValueError, UnicodeError, RecursionError):
        return None
    return (
        obj
        if isinstance(obj, dict)
        and satisfies(obj, REPORT_SCHEMA["properties"]["expected"])
        else None
    )


def decision_for(inv, raw, policy):
    """Consume bytes from this invocation only. No artifact discovery or destination requests."""
    result = {
        "schema_version": "1",
        "invocation_id": inv["invocation_id"],
        "evaluator_revision": inv["evaluator_revision"],
        "report_sha256": inv["report_sha256"],
        "expectation": inv["expectation"],
        "expectation_sha256": inv["expectation_sha256"],
        "expectation_encoding": inv["expectation_encoding"],
        "scope": inv["scope"],
        "policy": policy,
        "verifier_exit": inv["verifier_exit"],
        "consumer_exit": 4,
        "verdict": None,
        "reasons": [],
        "decision_reason": "REPORT_BINDING_INVALID",
        "action": "INVESTIGATE",
        "advance_allowed": False,
        "next_evidence": [],
        "producer_origin": inv["producer_origin"],
        "artifacts": {
            "invocation": INVOCATION,
            "report": REPORT,
            "detail": DETAIL,
            "note": NOTE,
        },
    }
    if (
        policy not in inv["declared_policies"]
        or raw is None
        or inv["report_sha256"] != digest(raw)
        or inv["verifier_exit"] is None
    ):
        result["next_evidence"] = [
            "Run one verifier process in a fresh directory and obtain its complete report."
        ]
        return result
    try:
        report = decode(raw)
        validate(report, REPORT_SCHEMA)
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        result["next_evidence"] = [
            "Obtain the current invocation's valid completion-report.v1."
        ]
        return result
    result.update(
        verdict=report["verdict"],
        reasons=report["reasons"],
        next_evidence=report["next_evidence"],
    )
    expected = inv["expectation"]
    from_report = report["provenance"].get("expectation", {}).get("sha256")
    if from_report is not None and from_report != inv["expectation_sha256"]:
        return result
    if report["expected"] and report["expected"] != expected:
        return result
    code = inv["verifier_exit"]
    if code != report["exit_code"]:
        result.update(
            consumer_exit=70 if code == 70 else 4,
            decision_reason="VERIFIER_EXIT_MISMATCH",
            next_evidence=[
                "Inspect the verifier process failure and rerun in a fresh directory."
            ],
        )
        return result
    verdict = report["verdict"]
    if verdict not in ("ESTABLISHED", "PENDING"):
        result.update(consumer_exit=code, decision_reason="VERIFIER_WITHHELD")
        ids = report["candidates"].get("comment_ids", [])
        if (
            verdict == "CONTRADICTORY"
            and "WRONG_COMMENT" in result["reasons"]
            and len(ids) == 1
        ):
            result["next_evidence"] = [
                f"Obtain comment {ids[0]}, identified by the selected execution receipt, and compare its PR."
            ]
        if (
            verdict == "CONTRADICTORY"
            and "MULTIPLE_DISTINCT_COMMENTS" in result["reasons"]
        ):
            result["next_evidence"] = [
                "Inspect the recorded successful writes "
                + ", ".join(map(str, ids))
                + " and reconcile their ownership. Do not post another comment."
            ]
        return result
    if not expected or report["expected"] != expected or not from_report:
        return result
    if not linked_request(report, expected):
        return result
    if verdict == "PENDING":
        current = (
            report["coverage"]
            .get("safe_outputs_states", {})
            .get(str(expected["last_attempt"]))
        )
        if report["reasons"] == ["QUEUED_ACKNOWLEDGED"] and current in (
            "queued",
            "in_progress",
        ):
            result.update(
                action="RECHECK",
                consumer_exit=3,
                decision_reason="QUEUED_ACKNOWLEDGED",
                next_evidence=[
                    "Recheck once, read-only, after safe_outputs reaches a terminal state."
                ],
            )
        return result
    if not established(report, expected, inv):
        return result
    missing = []
    checked = report["checked"]
    if policy["observation"] == "fresh" and "fresh_destination" not in checked:
        missing.append(
            "The saved observation supplies no current visibility time. Obtain an explicit GitHub read of the exact comment for this invocation."
        )
    if policy["require_exact_content"] and (
        "body_sha256" not in expected or "exact_content" not in checked
    ):
        missing.append(
            "Predeclare the destination body SHA-256 and verify its exact bytes."
        )
    if policy["producer_origin"] == "provider" and not verified_archives(inv, report):
        missing.append(
            "Acquire the original producer receipts from the scoped GitHub Actions artifacts."
        )
    if missing:
        result.update(
            consumer_exit=3,
            decision_reason="POLICY_NOT_SATISFIED",
            next_evidence=missing,
        )
    else:
        result.update(
            action="ADVANCE",
            advance_allowed=True,
            consumer_exit=0,
            decision_reason="POLICY_SATISFIED",
        )
    return result


def linked_request(report, expected):
    coverage = report["coverage"]
    if any(
        coverage.get(k) != expected[k] for k in ("run_id", "workflow", "last_attempt")
    ):
        return False
    request = report["request"]
    if not request.get("tool_call_id") or not request.get("output_id"):
        return False
    if expected.get("tool_call_id"):
        return expected["tool_call_id"] == request["tool_call_id"]
    return report["candidates"].get("tool_call_ids") == [request["tool_call_id"]]


def established(report, expected, inv):
    dest = report["provenance"]["destination"]
    checked = set(report["checked"])
    ids = report["candidates"].get("comment_ids", [])
    observed = report["candidates"].get("destination_ids", [])
    if (
        report["reasons"] != ["EXACT_REQUEST_TO_RECORD"]
        or len(ids) != 1
        or ids[0] not in observed
        or set(report["coverage"]["attempts_inspected"])
        != set(range(1, expected["last_attempt"] + 1))
        or set(report["unchecked"]) & checked
        or not {
            "original_request_and_queue_ack",
            "execution_to_item_within_inspected_attempts",
            "destination_identity_and_target",
            "request_to_record",
        }.issubset(checked)
    ):
        return False
    is_fresh = dest["kind"] == "PROVIDER_ACQUIRED"
    if is_fresh:
        start, observed_at, finish = (
            datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            for stamp in (inv["started_at"], dest["observed_at"], inv["finished_at"])
        )
        if not start <= observed_at <= finish:
            return False
        if observed != ids:
            return False
        endpoint = f"https://api.github.com/repos/{expected['repository']}/issues/comments/{ids[0]}"
        if dest["endpoint"] != endpoint:
            return False
    return ("fresh_destination" in checked) == is_fresh and (
        "exact_content" in checked
    ) == ("body_sha256" in expected)


def verified_archives(inv, report):
    rows = report["provenance"]["workflow_inputs"]
    return (
        inv["producer_origin"] == "GITHUB_ACTIONS_ACQUISITION"
        and bool(rows)
        and all(
            (r.get("artifact_id") and r.get("archive_sha256"))
            or (
                r["role"] == "workflow"
                and r.get("reason")
                in {"VERIFIED_ORIGIN_UPLOAD", "VERIFIED_SINGLE_AGENT_DOWNLOAD"}
                and r.get("endpoint")
                and r.get("sha256")
            )
            for r in rows
        )
    )


def note(result, report, directory, *, provider_as_of=None):
    if (
        result["decision_reason"]
        in ("REPORT_BINDING_INVALID", "VERIFIER_EXIT_MISMATCH")
        or not report
    ):
        first = "The verifier evidence could not authorize this checklist item."
    elif report["verdict"] == "ESTABLISHED":
        expected = report["expected"]
        cid = report["candidates"]["comment_ids"][0]
        dest = report["provenance"]["destination"]
        receipts = {
            "SANITIZED_FIXTURE": "the supplied sanitized receipts",
            "LOCAL_FILES": "the supplied producer receipts",
            "GITHUB_ACTIONS_ACQUISITION": "the producer receipts acquired from GitHub Actions",
        }[result["producer_origin"]]
        if dest["kind"] == "PROVIDER_ACQUIRED":
            first = (
                f"At {dest['observed_at']}, GitHub showed comment {cid} on PR {expected['pr']}, and "
                f"{receipts} link the selected request to that comment."
            )
        else:
            first = f"Using a saved snapshot, {receipts} link this request to comment {cid} on PR {expected['pr']}."
    else:
        first = report["allowed_claim"]
    trusted = result["decision_reason"] not in ("REPORT_BINDING_INVALID", "VERIFIER_EXIT_MISMATCH")
    first = scoped_message(first, report if trusted else None, provider_as_of=provider_as_of)
    lines = [
        first,
        "",
        f"Checklist action: **{result['action']}** ({result['decision_reason']}).",
    ]
    if report and result["decision_reason"] not in (
        "REPORT_BINDING_INVALID",
        "VERIFIER_EXIT_MISMATCH",
    ):
        if report["verdict"] == "ESTABLISHED":
            e = report["expected"]
            cid = report["candidates"]["comment_ids"][0]
            lines.append(
                f"[Comment {cid}](https://github.com/{e['repository']}/pull/{e['pr']}#issuecomment-{cid})"
            )
        cov = report["coverage"]
        attempts = lambda values: ", ".join(map(str, values)) or "none"
        lines.extend(
            [
                (
                    f"Attempts inspected: {attempts(cov['attempts_inspected'])}. Missing whole attempts: {attempts(cov['missing_attempts'])}."
                    if cov.get("run_id")
                    else "The original-input preflight did not establish attempt coverage."
                ),
                "Destination content: "
                + (
                    "exact SHA-256 matched."
                    if "exact_content" in report["checked"]
                    else "not checked."
                ),
            ]
        )
        members = {
            "session": ("agent", "agent-session.jsonl"),
            "executions": ("safe-outputs-items", "safe-output-executions.jsonl"),
            "items": ("safe-outputs-items", "safe-output-items.jsonl"),
        }
        for gap in cov["input_gaps"]:
            words = gap.split()
            if len(words) == 3 and words[0] == "attempt" and words[2] in members:
                number, role = words[1:]
                archive, member = members[role]
                row = next(
                    (
                        r
                        for r in report["provenance"]["workflow_inputs"]
                        if str(r.get("attempt")) == number and r.get("role") == role
                    ),
                    {},
                )
                status = row.get("reason", row.get("kind", "NOT_SUPPLIED"))
                lines.append(
                    f"Run {cov.get('run_id', 'unknown')}, attempt {number}: {archive}/{member} ({status}). Recover that exact original member from the attempt's {archive} upload."
                )
            else:
                lines.append("Input gap: " + gap + ".")
        if report["verdict"] == "CONTRADICTORY":
            for key in ("comment_ids", "destination_ids"):
                values = report["candidates"].get(key, [])
                if values:
                    lines.append(f"{key}: {attempts(values)}.")
    lines.extend(result["next_evidence"])
    links = []
    if (directory / REPORT).is_file():
        links.append(f"[Full report]({REPORT})")
    if (directory / DETAIL).is_file():
        links.append(f"[Detailed summary]({DETAIL})")
    else:
        lines.append("The verifier did not produce a detailed summary for this invocation.")
    if links:
        lines.extend(["", " · ".join(links)])
    return "\n".join(lines) + "\n"


def persist_result(directory, inv, raw, policy, *, provider_as_of=None):
    result = decision_for(inv, raw, policy)
    validate(result, DECISION_SCHEMA)
    write(directory / DECISION, result)
    try:
        report = decode(raw) if raw else None
    except (ValueError, RecursionError, UnicodeError):
        report = None
    message = note(result, report, directory, provider_as_of=provider_as_of)
    (directory / NOTE).write_text(message, encoding="utf-8")
    return result


def outputs(result, path, decision_hash):
    values = {
        key: result[key]
        for key in (
            "advance_allowed",
            "action",
            "verifier_exit",
            "consumer_exit",
            "verdict",
            "reasons",
            "invocation_id",
        )
    }
    values["decision_sha256"] = decision_hash
    with path.open("a", encoding="utf-8") as f:
        for key, value in values.items():
            text = (
                ""
                if value is None
                else value
                if isinstance(value, str)
                else json.dumps(value, separators=(",", ":"))
            )
            if "\n" in text or "\r" in text:
                raise ValueError("Output must be one line.")
            f.write(f"{key}={text}\n")


def workflow_input():
    value = os.environ.get("TRUSTED_EXPECTATION_JSON", "")
    obj = selected(value)
    # downstream.py reserializes the validated object using json.dumps(expect).
    raw = json.dumps(obj).encode("utf-8") if obj is not None else None
    ref = os.environ.get("GITHUB_WORKFLOW_REF", "")
    return raw, {
        "repository": os.environ.get("GITHUB_REPOSITORY"),
        "workflow_ref": ref,
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "pr": os.environ.get("EXPECTED_PR"),
    }


def execute(args, directory, policies, *, summary=None):
    hosted = args.workflow_task
    scope = {}
    raw_expected = None
    if hosted:
        raw_expected, scope = workflow_input()
    else:
        try:
            raw_expected = args.expect.read_bytes()
        except OSError:
            pass
    report_path = directory / REPORT
    invocation = {
        "schema_version": "1",
        "invocation_id": str(uuid.uuid4()),
        "started_at": now(),
        "declared_policies": policies,
        "evaluator_revision": {
            "example": EXAMPLE_VERSION,
            "sha256": digest((HERE / "verify.py").read_bytes()),
        },
        "expectation": selected(raw_expected),
        "expectation_sha256": digest(raw_expected)
        if raw_expected is not None
        else None,
        "expectation_encoding": "downstream-json-dumps-v1"
        if hosted
        else "exact-input-bytes",
        "scope": scope,
        "producer_origin": "GITHUB_ACTIONS_ACQUISITION" if hosted else "LOCAL_FILES",
        "report_sha256": None,
        "verifier_exit": None,
    }
    with tempfile.TemporaryDirectory(prefix="comment-expected-") as tmp:
        if hosted:
            binding = Path(tmp) / "serialized-expectation.json"
            command = [
                sys.executable,
                str(HERE / "downstream.py"),
                "--workflow-task",
                "--binding-out",
                str(binding),
            ]
        else:
            copy = Path(tmp) / "expected.json"
            if raw_expected is not None:
                copy.write_bytes(raw_expected)
            command = [
                sys.executable,
                str(HERE / "verify.py"),
                "--expect",
                str(copy),
                "--bundle",
                str(args.bundle),
            ]
        command += (
            ["--github-read"]
            if args.github_read
            else ["--from-file", str(args.from_file)]
        )
        command += [
            "--out",
            str(report_path),
            "--summary",
            str(summary or directory / DETAIL),
        ]
        try:
            invocation["verifier_exit"] = subprocess.run(
                command, check=False
            ).returncode
        except OSError:
            pass
        if hosted:
            if binding.is_file():
                actual = decode(binding.read_bytes())["expectation_sha256"]
                if actual != invocation["expectation_sha256"]:
                    invocation["expectation"] = None
                invocation["expectation_sha256"] = actual
            else:
                # Preflight stopped before forwarding an expectation to the evaluator.
                invocation["expectation_sha256"] = None
    raw = report_path.read_bytes() if report_path.is_file() else None
    invocation.update(
        finished_at=now(), report_sha256=digest(raw) if raw is not None else None
    )
    if not hosted and raw is not None:
        try:
            bundle_hash = decode(raw)["provenance"]["bundle"]["sha256"]
            if (
                getattr(args, "sanitized_fixture", False)
                or bundle_hash
                == "c2befa772e3491a09b2dc3edaf27343147600f8ca4ce2d16208d815a8a1a3cd5"
            ):
                invocation["producer_origin"] = "SANITIZED_FIXTURE"
        except (TypeError, ValueError, KeyError, UnicodeError):
            pass
    write(directory / INVOCATION, invocation)
    return invocation, raw


def capture(args, policy, *, policies=None):
    directory = args.out_dir
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    inv, raw = execute(args, directory, policies or [policy])
    result = persist_result(directory, inv, raw, policy)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument("--expect", type=Path)
    task.add_argument("--workflow-task", action="store_true")
    parser.add_argument("--bundle", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--from-file", type=Path)
    mode.add_argument("--github-read", action="store_true")
    parser.add_argument("--policy", choices=["historical", "fresh"], default="fresh")
    parser.add_argument("--producer-origin", choices=["any", "provider"], default="any")
    parser.add_argument("--require-exact-content", action="store_true")
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.workflow_task == bool(args.bundle):
        parser.error("--bundle is required only for --expect.")
    policy = {
        "observation": args.policy,
        "require_exact_content": args.require_exact_content,
        "producer_origin": args.producer_origin,
    }
    try:
        result = capture(args, policy)
        if os.environ.get("GITHUB_OUTPUT"):
            outputs(
                result,
                Path(os.environ["GITHUB_OUTPUT"]),
                digest((args.out_dir / DECISION).read_bytes()),
            )
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with Path(os.environ["GITHUB_STEP_SUMMARY"]).open(
                "a", encoding="utf-8"
            ) as f:
                f.write((args.out_dir / NOTE).read_text())
                if (args.out_dir / DETAIL).is_file():
                    f.write("\n" + (args.out_dir / DETAIL).read_text())
        print((args.out_dir / NOTE).read_text(), end="")
        return result["consumer_exit"]
    except FileExistsError:
        print("Cannot confirm. A new output directory is required.", file=sys.stderr)
        return 4
    except (OSError, ValueError, RecursionError):
        print(
            "Cannot confirm. Could not produce the decision and its outputs.",
            file=sys.stderr,
        )
        return 70


if __name__ == "__main__":
    sys.exit(main())
