"""Apply one observed decision-job result to a disposable, local release checklist."""

import argparse
import json
import os
import sys
import uuid
from pathlib import Path
from decision import DECISION, INVOCATION, REPORT, decision_for, digest, now, write
from validate_contract import decode


def apply(args):
    receipt = {
        "schema_version": "1",
        "item": "publish-build-report",
        "recorded_at": now(),
        "prior_state": "OPEN",
        "state": "OPEN",
        "action": "INVESTIGATE",
        "reason": "UNBOUND_OR_UNAVAILABLE_DECISION",
        "exit": 4,
        "invocation_id": None,
    }
    try:
        raw = (args.decision_dir / DECISION).read_bytes()
        decision = decode(raw)
        if (
            digest(raw) != args.decision_sha256
            or decision["invocation_id"] != args.invocation_id
        ):
            return receipt
        invocation = decode((args.decision_dir / INVOCATION).read_bytes())
        path = args.decision_dir / REPORT
        report = path.read_bytes() if path.is_file() else None
        expected = decision_for(invocation, report, decision["policy"])
        if expected != decision:
            return receipt
        receipt["invocation_id"] = decision["invocation_id"]
        allowed = (
            args.decision_result == "success"
            and args.advance_output == "true"
            and args.consumer_exit_output == "0"
            and decision["advance_allowed"] is True
            and decision["action"] == "ADVANCE"
            and decision["consumer_exit"] == 0
        )
        if allowed:
            receipt.update(
                state="ADVANCED", action="ADVANCE", reason="POLICY_SATISFIED", exit=0
            )
        elif (
            args.decision_result == "failure"
            and args.advance_output == "false"
            and args.consumer_exit_output == str(decision["consumer_exit"])
            and decision["consumer_exit"] != 0
            and decision["action"] in ("RECHECK", "INVESTIGATE")
        ):
            receipt.update(
                action=decision["action"],
                reason=decision["decision_reason"],
                exit=decision["consumer_exit"],
            )
            if decision["action"] == "RECHECK":
                receipt["recheck"] = {
                    "maximum_reads": 1,
                    "when": "after_safe_outputs_terminates",
                    "write_allowed": False,
                }
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decision-dir", type=Path, required=True)
    parser.add_argument(
        "--state", type=Path, required=True, help="A new disposable checklist file"
    )
    parser.add_argument("--receipt", type=Path, required=True)
    for option in (
        "decision-result",
        "advance-output",
        "consumer-exit-output",
        "invocation-id",
        "decision-sha256",
    ):
        parser.add_argument(
            "--" + option, default=os.environ.get(option.upper().replace("-", "_"), "")
        )
    args = parser.parse_args(argv)
    try:
        if args.state.resolve() == args.receipt.resolve():
            raise ValueError("Use distinct state and receipt files.")
        if args.receipt.exists():
            raise FileExistsError("Use a fresh receipt.")
        # The next job creates its own item and can move only that specific item.
        with args.state.open("x", encoding="utf-8") as f:
            json.dump({"item": "publish-build-report", "state": "OPEN"}, f)
        result = apply(args)
        current = decode(args.state.read_bytes())
        if result["state"] == "ADVANCED":
            current["state"] = "ADVANCED"
        current["action"] = result["action"]
        current["invocation_id"] = result["invocation_id"]
        if "recheck" in result:
            current["recheck"] = result["recheck"]
        tmp = args.state.with_name(args.state.name + "." + uuid.uuid4().hex)
        write(tmp, current)
        tmp.replace(args.state)
        result["state"] = decode(args.state.read_bytes())["state"]
        result["state_sha256"] = digest(args.state.read_bytes())
        write(args.receipt, result)
        print(
            f"{result['item']}: {result['state']} ({result['action']}, exit {result['exit']})."
        )
        return result["exit"]
    except (OSError, ValueError):
        print(
            "Cannot advance. Use fresh, writable checklist and receipt files.",
            file=sys.stderr,
        )
        return 4


if __name__ == "__main__":
    sys.exit(main())
