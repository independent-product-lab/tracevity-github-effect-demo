#!/usr/bin/env python3
"""Assemble an offline gh-aw comment evidence folder from explicit attempt and file assignments."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil
import sys
from urllib.parse import parse_qsl, urlsplit

import select_request
import verify

ORIGINS = {"provider_recorded", "adopter_declared", "sanitized_fixture"}
SCOPE = (
    "repository",
    "workflow",
    "run_id",
    "pr",
    "last_attempt",
    "operation",
    "object",
)
META = {"origin", "acquired_at", "source_locator", "sha256", "path"}
ARCHIVE = {
    "artifact_id",
    "archive_sha256",
    "archive_member",
    "upload_job_id",
    "upload_step",
}
FILE_FIELDS = (
    META | ARCHIVE | {"run_id", "attempt", "role", "unavailable", "observed_at", "endpoint"}
)
MEMBERS = {
    "session": "agent-session.jsonl",
    "executions": "safe-output-executions.jsonl",
    "items": "safe-output-items.jsonl",
}


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def timestamp(value):
    if value is None:
        return
    try:
        if (
            not isinstance(value, str)
            or len(value) > 40
            or "T" not in value
            or datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset() is None
        ):
            raise ValueError
    except ValueError:
        verify.invalid("Use a timezone-qualified acquisition timestamp or null when unknown.")


def metadata(info):
    if not isinstance(info.get("origin"), str) or info["origin"] not in ORIGINS:
        verify.invalid(
            "Declare provider_recorded, adopter_declared, or sanitized_fixture for each source."
        )
    timestamp(info.get("acquired_at"))
    loc = info.get("source_locator")
    if loc is not None:
        if not isinstance(loc, str) or len(loc) > 2048:
            verify.invalid("Supply a bounded source locator.")
        parsed = urlsplit(loc)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.fragment
            or any(
                key != "ref" or not verify.matches(r"[a-f0-9]{40}", value)
                for key, value in parse_qsl(
                    parsed.query, keep_blank_values=True, strict_parsing=True
                )
            )
        ):
            verify.invalid(
                "Use a stable HTTPS source locator without credentials or a fragment. A pinned commit ref is supported."
            )
    for key in ("artifact_id", "upload_job_id", "upload_step"):
        if key in info and not verify.positive(info[key]):
            verify.invalid(
                "Provider artifact, upload job and step identifiers must be positive integers."
            )
    for key in ("sha256", "archive_sha256"):
        if key in info and not verify.matches(verify.HASH, info[key]):
            verify.invalid("A SHA-256 must be 64 lowercase hexadecimal digits.")


def source_path(root, value):
    if (
        not isinstance(value, str)
        or not value
        or Path(value).is_absolute()
        or ".." in Path(value).parts
    ):
        verify.invalid("An assigned source must be a relative path beneath the assignment file.")
    p = (root / value).resolve()
    if not p.is_relative_to(root) or not p.is_file():
        verify.invalid("An assigned source is unavailable inside the assignment folder.")
    return p


def copy_input(root, out, info, rel):
    path = source_path(root, info.get("path"))
    raw = verify.read(path)
    digest = verify.digest(raw)
    if "sha256" in info and info["sha256"] != digest:
        verify.invalid("An input hash differs from the independent assignment.")
    target = out / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    return {
        **info,
        "path": str(rel),
        "sha256": digest,
        "acquired_at": info.get("acquired_at"),
    }


def prepare(args, plan, root, out):
    verify.obj(plan)
    if set(plan) - set(SCOPE) - {
        "create_only",
        "attempts",
        "files",
        "destination",
    } or not set(SCOPE) <= set(plan):
        verify.invalid(
            "Supply the complete independent run scope and only the documented assignment fields."
        )
    if type(plan.get("create_only")) is not bool:
        verify.invalid("Declare the producer's create_only assumption explicitly.")
    scope = {k: plan[k] for k in SCOPE}
    expected = {
        **scope,
        "claim_scope": args.claim_scope,
        "tool_call_id": args.tool_call_id,
    }
    if args.request_body_sha256 is not None:
        expected["request_body_sha256"] = args.request_body_sha256
    if args.body_sha256 is not None:
        expected["body_sha256"] = args.body_sha256
    # Check the whole scope before touching any artifact. Marker selection resolves the placeholder
    # only against native start events; it never leaves this function as an expectation.
    verify.expectation(
        verify.new_report(),
        {**expected, "tool_call_id": "marker_selection"} if args.marker is not None else expected,
    )
    if not isinstance(plan.get("attempts"), list) or not isinstance(plan.get("files"), list):
        verify.invalid("List the observed attempts and the files explicitly assigned to them.")
    attempts = {}
    for row in plan["attempts"]:
        verify.obj(row)
        n = row.get("number")
        if (
            set(row) - {"number", "state", "job_comment_id"}
            or not verify.positive(n)
            or n > scope["last_attempt"]
            or n in attempts
        ):
            verify.invalid(
                "An attempt number is missing, duplicated, foreign or outside the selected horizon."
            )
        if not isinstance(row.get("state"), str) or row[
            "state"
        ] not in verify.TERMINAL | verify.PENDING_STATES | {"unknown"}:
            verify.invalid("Use the observed native producer state.")
        if "job_comment_id" in row and not verify.positive(row["job_comment_id"]):
            verify.invalid("The optional job comment ID must be a positive integer.")
        attempts[n] = dict(row)
    supplied = set()
    paths = {}
    archives = {}
    sources = []
    mapped = []
    for f in plan["files"]:
        verify.obj(f)
        n, role = f.get("attempt"), f.get("role")
        if (
            set(f) - FILE_FIELDS
            or f.get("run_id") != scope["run_id"]
            or type(n) is not int
            or n not in attempts
            or not isinstance(role, str)
            or role not in MEMBERS
        ):
            verify.invalid(
                "Every file must name the selected run, an observed attempt, and an original role."
            )
        if (n, role) in supplied:
            verify.invalid("More than one file was assigned to the same run, attempt and role.")
        supplied.add((n, role))
        metadata(f)
        source = verify.SOURCES[role]
        if "unavailable" in f:
            if not isinstance(f["unavailable"], str):
                verify.invalid("Use a supported recorded acquisition status.")
            if set(f) & ({"sha256", "path"} | ARCHIVE):
                verify.invalid("An unavailable acquisition cannot also assign an acquired file.")
            d = {k: f[k] for k in ("unavailable", "observed_at", "endpoint") if k in f}
            d["source"] = source
            verify.observation(d, source)
            attempts[n][role] = d
            mapped.append({**f, "acquired_at": f.get("acquired_at")})
            continue
        if "endpoint" in f or "observed_at" in f:
            verify.invalid(
                "Use acquired_at for a saved file and observed_at for an acquisition error."
            )
        path = source_path(root, f.get("path"))
        identity = (path.stat().st_dev, path.stat().st_ino)
        if identity in paths:
            verify.invalid("The same source file was assigned to different attempts or roles.")
        paths[identity] = (n, role)
        if f.get("archive_member", MEMBERS[role]) != MEMBERS[role]:
            verify.invalid("The declared archive member does not have the assigned native role.")
        if "artifact_id" in f:
            assignment = (
                n,
                source,
                f.get("archive_sha256"),
                f.get("upload_job_id"),
                f.get("upload_step"),
            )
            if archives.setdefault(f["artifact_id"], assignment) != assignment:
                verify.invalid(
                    "One provider artifact ID was assigned to conflicting upload origins."
                )
        sources.append((n, role, f))

    def import_role(n, role, f):
        updated = copy_input(root, out, f, Path("originals", str(n), MEMBERS[role]))
        descriptor = {k: updated[k] for k in ("path", "sha256")}
        descriptor["source"] = verify.SOURCES[role]
        if "artifact_id" in f and "archive_sha256" in f:
            descriptor.update(artifact_id=f["artifact_id"], archive_sha256=f["archive_sha256"])
        attempts[n][role] = descriptor
        mapped.append(updated)

    for n, role, f in sources:
        if role == "session":
            import_role(n, role, f)
    selected_call = args.tool_call_id
    if args.marker is not None or args.request_body_sha256 is not None:
        # Every declared or absent attempt matters. A missing session could hide a second match.
        if any(
            "path" not in attempts.get(i, {}).get("session", {})
            for i in range(1, scope["last_attempt"] + 1)
        ):
            verify.missing(
                "ORIGINAL_SESSION_MISSING",
                "An eligible attempt has no original session.",
                "Supply its original request evidence or an independently captured call ID.",
            )
        originals = (verify.read(out / attempts[i]["session"]["path"]) for i in sorted(attempts))
        state, selector = select_request.nominate_original(
            scope["pr"], originals, marker=args.marker, request_body_sha256=args.request_body_sha256
        )
        if state == "AMBIGUOUS":
            verify.stop(
                "AMBIGUOUS",
                "MULTIPLE_ORIGINAL_REQUESTS",
                "Several original requests match the trusted request criteria.",
                ["Select the independently captured original tool-call ID."],
            )
        if not selector:
            verify.missing(
                "ORIGINAL_REQUEST_MISSING",
                "No original call matches the trusted request criteria and PR.",
                "Supply the matching original session or correct the selection.",
            )
        selected_call = selector["tool_call_id"]
        if args.marker is not None:
            expected.update(selector)
    verify.expectation(verify.new_report(), expected)
    # Keep a predeclared digest in the expectation so the evaluator independently selects the call.
    for n, role, f in sources:
        if role != "session":
            import_role(n, role, f)
    dest = plan.get("destination")
    if dest is not None:
        verify.obj(dest)
        if set(dest) - META:
            verify.invalid("The destination assignment contains unsupported fields.")
        metadata(dest)
        dest_stat = source_path(root, dest.get("path")).stat()
        if (dest_stat.st_dev, dest_stat.st_ino) in paths:
            verify.invalid("A producer input cannot also be the saved destination.")
        dest = copy_input(root, out, dest, Path("destination.json"))
    bundle = {
        "profile": verify.PROFILE,
        **{k: scope[k] for k in ("repository", "workflow", "run_id", "last_attempt")},
        "create_only": plan["create_only"],
        "attempts": [attempts[n] for n in sorted(attempts)],
    }
    gaps = [
        {"attempt": n, "role": role}
        for n in range(1, scope["last_attempt"] + 1)
        for role in MEMBERS
        if "path" not in attempts.get(n, {}).get(role, {})
    ]
    manifest = {
        "schema_version": "1",
        "imported_at": verify.utc(),
        "scope": scope,
        "create_only": plan["create_only"],
        "assignments": mapped,
        "destination": dest,
        "input_gaps": gaps,
    }
    save(out / "run-evidence.json", bundle)
    save(out / "expected-request.json", expected)
    manifest.update(
        selected_tool_call_id=selected_call,
        expectation_sha256=verify.digest(verify.read(out / "expected-request.json")),
        bundle_sha256=verify.digest(verify.read(out / "run-evidence.json")),
    )
    save(out / "evidence-provenance.v1.json", manifest)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--assign", type=Path, help="Explicit assignments with optional recorded provider metadata"
    )
    source.add_argument(
        "--input-dir", type=Path, help="Folder containing the explicitly named files"
    )
    p.add_argument("--repository")
    p.add_argument("--workflow")
    p.add_argument("--run-id")
    p.add_argument("--pr", type=int)
    p.add_argument("--last-attempt", type=int)
    p.add_argument(
        "--create-only",
        action="store_true",
        help="Declare the pinned producer creates top-level conversation comments",
    )
    p.add_argument("--attempt", nargs=2, action="append", metavar=("NUMBER", "STATE"))
    p.add_argument("--file", nargs=3, action="append", metavar=("ATTEMPT", "ROLE", "PATH"))
    p.add_argument("--destination", help="Saved destination path relative to --input-dir")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--tool-call-id", help="Original ID provided by the independent task assignment"
    )
    group.add_argument(
        "--request-body-sha256",
        help="Predeclared digest of the entire original request body",
    )
    group.add_argument(
        "--marker",
        help="Assigned exact first line of the safeoutputs-add_comment request on the explicit PR",
    )
    p.add_argument(
        "--body-sha256",
        help="Optional separate digest of the complete expected destination body",
    )
    p.add_argument(
        "--claim-scope",
        choices=["historical_snapshot", "fresh_destination"],
        default="historical_snapshot",
    )
    p.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="New private directory; existing paths are refused",
    )
    args = p.parse_args(argv)
    created = False
    try:
        if args.marker is not None:
            select_request.validate_marker(args.marker)
        if args.assign is not None:
            if any(
                (
                    args.attempt,
                    args.file,
                    args.destination,
                    args.create_only,
                    args.repository,
                    args.workflow,
                    args.run_id,
                    args.pr,
                    args.last_attempt,
                )
            ):
                verify.invalid(
                    "Choose either the complete assignments file or explicit command-line assignments."
                )
            plan = verify.decode(verify.read(args.assign))
            root = args.assign.resolve().parent
        else:
            root = args.input_dir.resolve()
            if not args.create_only or not args.attempt:
                verify.invalid(
                    "Check the producer configuration, declare --create-only and name each observed --attempt."
                )
            plan = {
                k: getattr(args, k)
                for k in ("repository", "workflow", "run_id", "pr", "last_attempt")
            }
            plan.update(
                operation="create",
                object="github.issue_comment",
                create_only=True,
                attempts=[{"number": int(n), "state": state} for n, state in args.attempt],
                files=[
                    {
                        "attempt": int(n),
                        "run_id": args.run_id,
                        "role": role,
                        "path": path,
                        "origin": "adopter_declared",
                    }
                    for n, role, path in args.file or []
                ],
            )
            if args.destination:
                plan["destination"] = {"path": args.destination, "origin": "adopter_declared"}
        args.out_dir.mkdir(mode=0o700)
        created = True
        prepare(args, plan, root, args.out_dir)
    except (verify.Decision, OSError, ValueError) as error:
        if created:
            shutil.rmtree(args.out_dir)
        if isinstance(error, verify.Decision):
            print(
                json.dumps(
                    {
                        "verdict": error.state,
                        "reason": error.reason,
                        "claim": error.claim,
                        "next_evidence": error.next_evidence,
                    }
                ),
                file=sys.stderr,
            )
            return verify.EXITS[error.state]
        print(
            "Cannot prepare evidence. Check the assignment, source paths and fresh output directory.",
            file=sys.stderr,
        )
        return 4
    print(
        json.dumps(
            {
                "out_dir": str(args.out_dir),
                "bundle": "run-evidence.json",
                "expectation": "expected-request.json",
                "provenance": "evidence-provenance.v1.json",
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
