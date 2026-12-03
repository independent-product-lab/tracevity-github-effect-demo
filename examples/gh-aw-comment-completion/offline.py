"""Witness saved, wrong, queued and terminal-missing cases and their real checklist actions."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import decision
from validate_contract import decode

HERE = Path(__file__).resolve().parent
F = HERE / "fixtures"
HISTORY = {
    "observation": "historical",
    "producer_origin": "any",
    "require_exact_content": False,
}
FRESH = {**HISTORY, "observation": "fresh"}


def apply_policy(directory, bundle, destination, *, first=None):
    if first:
        directory.mkdir(mode=0o700)
        for name in (decision.REPORT, decision.INVOCATION, decision.DETAIL):
            shutil.copyfile(first / name, directory / name)
        inv = decode((directory / decision.INVOCATION).read_bytes())
        result = decision.persist_result(
            directory, inv, (directory / decision.REPORT).read_bytes(), FRESH
        )
    else:
        args = argparse.Namespace(
            out_dir=directory,
            expect=F / "expected-request.json",
            bundle=bundle,
            workflow_task=False,
            sanitized_fixture=True,
            github_read=False,
            from_file=destination,
        )
        result = decision.capture(
            args,
            HISTORY,
            policies=[HISTORY, FRESH] if directory.name == "saved" else [HISTORY],
        )
    print((directory / decision.NOTE).read_text(), end="")
    return result["consumer_exit"]


def missing_bundle(root, state):
    obj = decode((F / "run-evidence.json").read_bytes())
    attempt = obj["attempts"][0]
    del attempt["executions"], attempt["items"]
    attempt["state"] = state
    shutil.copyfile(F / "agent-session.jsonl", root / "agent-session.jsonl")
    path = root / (state + ".json")
    decision.write(path, obj)
    return path


def witness(directory, consumer_exit, *, output_dir=None, stdout=None):
    # The caller owns both processes. A rejected directory must never supply state
    # or a verifier exit from the previous run.
    raw = b""
    obj = {}
    try:
        raw = (directory / decision.DECISION).read_bytes()
        obj = decode(raw)
    except (OSError, ValueError, UnicodeError):
        pass
    origin = output_dir if output_dir is not None else directory
    if (
        not isinstance(obj, dict)
        or obj.get("consumer_exit") != consumer_exit
        or not directory.is_dir()
        or (origin / "checklist-action.json").exists()
        or (origin / "release-checklist.json").exists()
    ):
        origin = Path(
            tempfile.mkdtemp(prefix=directory.name + "-held-", dir=directory.parent)
        )
        obj = {}
        raw = b""
    receipt = origin / "checklist-action.json"
    process = subprocess.run(
        [
            sys.executable,
            str(HERE / "checklist.py"),
            "--decision-dir",
            str(directory),
            "--state",
            str(origin / "release-checklist.json"),
            "--receipt",
            str(receipt),
            "--decision-result",
            "success" if consumer_exit == 0 else "failure",
            "--advance-output",
            json.dumps(obj.get("advance_allowed", False)),
            "--consumer-exit-output",
            str(consumer_exit),
            "--invocation-id",
            obj.get("invocation_id", ""),
            "--decision-sha256",
            decision.digest(raw) if raw else "",
        ],
        check=False,
        stdout=stdout,
    )
    observed = decode(receipt.read_bytes())
    if observed["exit"] != process.returncode or observed[
        "state_sha256"
    ] != decision.digest((origin / "release-checklist.json").read_bytes()):
        raise RuntimeError(
            "The checklist process and its fresh state receipt disagree."
        )
    return {
        "case": directory.name,
        "verifier_exit": obj.get("verifier_exit"),
        "consumer_exit": consumer_exit,
        "checklist_exit": process.returncode,
        "action": observed["action"],
        "state": observed["state"],
        "receipt": str(Path(origin.name) / receipt.name),
    }


def run(base):
    base.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="completion-demo-") as tmp:
        root = Path(tmp)
        cases = [
            (
                "saved",
                F / "run-evidence.json",
                F / "result-comment.json",
                (0, 0, "ADVANCED", "ADVANCE"),
            ),
            (
                "wrong",
                F / "run-evidence.json",
                F / "status-comment.json",
                (2, 2, "OPEN", "INVESTIGATE"),
            ),
            (
                "pending",
                missing_bundle(root, "in_progress"),
                F / "result-comment.json",
                (3, 3, "OPEN", "RECHECK"),
            ),
            (
                "terminal-missing",
                missing_bundle(root, "failure"),
                F / "result-comment.json",
                (3, 3, "OPEN", "INVESTIGATE"),
            ),
            ("saved-requires-fresh", None, None, (0, 3, "OPEN", "INVESTIGATE")),
        ]
        results = []
        for name, bundle, destination, expected in cases:
            directory = base / name
            cmd = [
                sys.executable,
                str(Path(__file__).resolve()),
                "--case-dir",
                str(directory),
            ]
            if bundle:
                cmd += ["--bundle", str(bundle), "--destination", str(destination)]
            else:
                cmd += ["--same-invocation", str(base / "saved")]
            consumer = subprocess.run(cmd, check=False)
            row = witness(directory, consumer.returncode)
            results.append(row)
            actual = (
                row["verifier_exit"],
                row["consumer_exit"],
                row["state"],
                row["action"],
            )
            if actual != expected or row["consumer_exit"] != row["checklist_exit"]:
                raise RuntimeError(
                    f"{name}: unexpected decision or checklist action: {actual}."
                )
        decision.write(base / "witnessed-actions.json", results)
    print(f"All five disposable checklist outcomes matched. Evidence: {base}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--out-dir",
        type=Path,
        help="New directory for full reports and disposable checklist states",
    )
    mode.add_argument("--case-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--same-invocation", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--bundle", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--destination", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.out_dir:
            return run(args.out_dir)
        return apply_policy(
            args.case_dir, args.bundle, args.destination, first=args.same_invocation
        )
    except (OSError, RuntimeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
