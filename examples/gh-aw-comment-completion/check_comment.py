#!/usr/bin/env python3
"""Check one assigned GitHub PR comment and witness the downstream checklist action."""

import sys

if sys.version_info < (3, 11):
    sys.exit("This command needs Python 3.11 or newer. Check python3 --version.")

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

import decision
import offline
from validate_contract import decode

HERE = Path(__file__).resolve().parent


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--run-url", help="Read-only https://github.com/OWNER/REPO/actions/runs/ID"
    )
    mode.add_argument(
        "--evidence-dir", type=Path, help="Offline folder of original attempt evidence"
    )
    request = parser.add_mutually_exclusive_group()
    request.add_argument("--list-requests", action="store_true",
                         help="List eligible original calls and keep the checklist open without reading any destination comment")
    request.add_argument(
        "--tool-call-id", help="Independently assigned original add-comment tool call"
    )
    request.add_argument(
        "--marker", help="Trusted, preassigned exact first line of the request"
    )
    request.add_argument(
        "--request-body-sha256", help="Independently predeclared digest of the request"
    )
    parser.add_argument(
        "--pr", type=int, help="Assigned PR when GitHub cannot uniquely establish it"
    )
    parser.add_argument(
        "--reviewed-lock",
        type=Path,
        help="Maintainer-reviewed compiled create-only workflow",
    )
    parser.add_argument(
        "--task-handoff",
        type=Path,
        help="Trusted original assignment captured by the producer",
    )
    parser.add_argument(
        "--last-attempt",
        type=int,
        help="Cross-check the assigned horizon against evidence",
    )
    parser.add_argument(
        "--saved-comment",
        type=Path,
        help="Saved GitHub issue-comment JSON in offline mode",
    )
    parser.add_argument(
        "--require-exact-content",
        action="store_true",
        help="Hold unless the complete destination body matched an independently expected value",
    )
    parser.add_argument(
        "--expected-body-file",
        type=Path,
        help="Independently expected complete UTF-8 destination body",
    )
    parser.add_argument("--policy", choices=["fresh", "historical"], default="fresh")
    parser.add_argument("--producer-origin", choices=["any", "provider"], default="any")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("comment-checks"),
        help="Reusable root; every call creates a new private invocation",
    )
    args = parser.parse_args(argv)
    if args.run_url and args.saved_comment:
        parser.error("--saved-comment belongs to the offline folder mode.")
    spec = {
        k: str(v.resolve()) if isinstance(v, Path) else v
        for k, v in vars(args).items()
        if k != "output"
    }
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="invocation-", dir=args.output.resolve()))
    evidence = folder / "decision"
    evidence.mkdir(mode=0o700)
    env = dict(os.environ)
    for key in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        env.pop(key, None)
    with tempfile.TemporaryDirectory(prefix="comment-check-input-") as tmp:
        path = Path(tmp) / "options.json"
        decision.write(path, spec)
        with (
            (folder / "policy.stdout").open("wb") as out,
            (folder / "policy.stderr").open("wb") as err,
        ):
            child = subprocess.run(
                [
                    sys.executable,
                    str(HERE / "own_run.py"),
                    "policy",
                    str(path),
                    str(evidence),
                ],
                stdout=out,
                stderr=err,
                env=env,
                check=False,
            )
    with (folder / "checklist.stdout").open("wb") as log:
        observed = offline.witness(
            evidence, child.returncode, output_dir=folder, stdout=log
        )
    receipt = decode((folder.parent / observed["receipt"]).read_bytes())
    record = (
        decode((evidence / decision.DECISION).read_bytes())
        if (evidence / decision.DECISION).is_file()
        else {}
    )
    note = (
        (evidence / "note.md").read_text()
        if (evidence / "note.md").is_file() and receipt["invocation_id"]
        else decision.scoped_message("No decision from this invocation authorized this checklist.") + "\n"
    )
    if receipt["state"] == "OPEN" and record.get("advance_allowed"):
        note = decision.scoped_message("The separate checklist process kept the item open. Investigate the decision binding.") + "\n"
    public_note = "\n".join(
        line for line in note.splitlines() if not line.startswith("[Full report]")
    ).strip()
    (folder / "note.txt").write_text(public_note + "\n", encoding="utf-8")
    result = {
        "schema_version": "tracevity-comment-check.v1",
        "invocation_dir": str(folder),
        "decision_dir": str(evidence),
        "invocation_id": receipt["invocation_id"],
        "note": str(folder / "note.txt"),
        "state": receipt["state"],
        "action": receipt["action"],
        "verifier_exit": record.get("verifier_exit"),
        "consumer_exit": child.returncode,
        "checklist_exit": observed["checklist_exit"],
        "reasons": record.get("reasons", []),
        "decision_sha256": decision.digest((evidence / decision.DECISION).read_bytes())
        if record
        else None,
        "checklist_receipt": str(folder / "checklist-action.json"),
    }
    decision.write(folder / "result.json", result)
    if outfile := os.environ.get("GITHUB_OUTPUT"):
        if record:
            decision.outputs(record, Path(outfile), result["decision_sha256"])
        with Path(outfile).open("a", encoding="utf-8") as output:
            for k in ("invocation_dir", "decision_dir", "checklist_exit"):
                value = str(result[k])
                if "\n" in value or "\r" in value:
                    raise ValueError(
                        "Use an output root without newlines in GitHub Actions."
                    )
                output.write(f"{k}={value}\n")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as output:
            output.write(public_note + "\n")
    print(public_note)
    print(json.dumps(result, sort_keys=True))
    return result["checklist_exit"]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, RuntimeError):
        print(
            decision.scoped_message("The checklist could not be witnessed. Check the new invocation directory and writable output root."),
            file=sys.stderr,
        )
        sys.exit(70)
