"""Emit a trusted Actions job output selecting the original call before destination discovery."""

import argparse
import json
import os
from pathlib import Path
import tempfile

import downstream
import verify


def nominate(scope, marker, root):
    validate_marker(marker)
    repo = "repos/" + scope["repository"]
    run = f"{repo}/actions/runs/{scope['run_id']}"
    number = scope["last_attempt"]
    jobs = downstream.all_rows(f"{run}/attempts/{number}/jobs", "jobs")
    artifacts = downstream.all_rows(run + "/artifacts", "artifacts")
    descriptor = downstream.member_descriptors(
        root, number, "agent", jobs, artifacts, repo, scope["run_id"]
    ).get("session")
    if descriptor and "unavailable" in descriptor:
        raise downstream.Unavailable(descriptor["unavailable"], run)
    if not descriptor:
        return "MISSING", None
    original = verify.read(root / descriptor["path"])
    return nominate_marker(scope["pr"], marker, [original])


def validate_marker(marker):
    if (
        not isinstance(marker, str)
        or not marker
        or len(marker.encode()) > 200
        or "\n" in marker
        or "\r" in marker
    ):
        verify.invalid(
            "Supply a single exact task marker line from the trusted producer."
        )


def nominate_marker(pr, marker, sessions):
    """Select a scoped original call before parsing any execution, item, or destination."""
    validate_marker(marker)
    return nominate_original(pr, sessions, marker=marker)


def original_requests(sessions):
    for original in sessions:
        for line in original.splitlines():
            if not line.strip():
                continue
            row = verify.decode(line)
            if not isinstance(row, dict) or row.get("type") != "tool.execution_start":
                continue
            data = row.get("data")
            if (
                not isinstance(data, dict)
                or data.get("toolName") != "safeoutputs-add_comment"
            ):
                continue
            args = data.get("arguments")
            if not isinstance(args, dict) or not isinstance(args.get("body"), str):
                continue
            call = data.get("toolCallId")
            if not verify.matches(verify.CALL, call):
                verify.invalid("An eligible original request has no usable call ID.")
            yield call, args.get("item_number"), args["body"]


def nominate_original(pr, sessions, *, marker=None, request_body_sha256=None):
    matches = set()
    for call, number, body in original_requests(sessions):
        if str(number) != str(pr):
            continue
        if marker is not None and body.partition("\n")[0] != marker:
            continue
        body_hash = verify.digest(body.encode())
        if request_body_sha256 is not None and body_hash != request_body_sha256:
            continue
        matches.add((call, body_hash))
    if len(matches) != 1:
        return ("AMBIGUOUS" if matches else "MISSING"), None
    return "SELECTED", {"tool_call_id": next(iter(matches))[0]}


def select(args):
    scope = downstream.workflow_scope()
    if args.marker is not None:
        with tempfile.TemporaryDirectory(prefix="gh-aw-original-request-") as tmp:
            state, selector = nominate(scope, args.marker, Path(tmp))
        if not selector:
            return state, None
    elif args.tool_call_id is not None:
        selector = {"tool_call_id": args.tool_call_id}
    else:
        selector = {
            "tool_call_id": None,
            "request_body_sha256": args.request_body_sha256,
        }
    expected = {**scope, **selector, "claim_scope": "fresh_destination"}
    downstream.validate_selection(verify.new_report(), expected)
    return "SELECTED", expected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--marker", help="Exact predeclared first line on the dynamic original request"
    )
    group.add_argument(
        "--tool-call-id",
        help="Original call ID already captured by a trusted task producer",
    )
    group.add_argument(
        "--request-body-sha256",
        help="Digest of the exact body independently known before the run",
    )
    parser.add_argument(
        "--handoff",
        type=Path,
        help="Write the owned producer’s task handoff for a preassigned marker",
    )
    args = parser.parse_args(argv)
    if args.handoff and args.marker is None:
        parser.error("--handoff requires --marker")
    try:
        state, expected = select(args)
    except downstream.Unavailable:
        state, expected = "UNAVAILABLE", None
    except verify.Decision:
        state, expected = "INVALID", None
    except (OSError, KeyError, TypeError, ValueError):
        state, expected = "UNAVAILABLE", None
    if args.handoff:
        import producer_handoff

        try:
            producer_handoff.write_handoff(
                args.handoff,
                downstream.workflow_scope(),
                os.environ["GITHUB_WORKFLOW_SHA"],
                args.marker,
                state,
                expected,
            )
        except (verify.Decision, OSError, KeyError, TypeError, ValueError):
            state, expected = "INVALID", None
    # Emit only the bounded, validated selector and scope. Never echo artifact text or the comment body.
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
        handle.write("selection_status=" + state + "\n")
        handle.write(
            "expectation_json="
            + (json.dumps(expected, separators=(",", ":")) if expected else "")
            + "\n"
        )
        if args.handoff:
            handle.write(
                "original_tool_call_id="
                + ((expected or {}).get("tool_call_id") or "")
                + "\n"
            )
    return 0 if state == "SELECTED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
