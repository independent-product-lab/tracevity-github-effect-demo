"""Internal process boundary for the official comment check. See check_comment.py --help."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

import decision
import downstream
import own_inputs
import verify

ACQUISITION = "acquisition.v1.json"


def verify_input(spec, directory, binding):
    audit = {
        "schema_version": "tracevity-comment-acquisition.v1",
        "destination_gets": [],
        "eligible_originals": [],
    }
    report = verify.new_report()
    expect = None
    try:
        with tempfile.TemporaryDirectory(prefix="comment-originals-") as scratch_name:
            scratch = Path(scratch_name).resolve()
            online = bool(spec.get("run_url"))
            prepare = own_inputs.online if online else own_inputs.offline
            scope, selector, bundle, saved, edges, recheck = prepare(
                spec, scratch, audit
            )
            expect = {
                **scope,
                **selector,
                "claim_scope": "fresh_destination" if online else "historical_snapshot",
            }
            if spec.get("expected_body_file"):
                body = verify.read(Path(spec["expected_body_file"]))
                body.decode("utf-8")
                expect["body_sha256"] = verify.digest(body)
            downstream.validate_selection(report, expect)
            own_inputs.put(binding, expect)

            def read_comment(endpoint):
                audit["destination_gets"].append(endpoint)
                return downstream.authenticated_comment(endpoint)

            args = argparse.Namespace(
                profile=verify.PROFILE,
                expect=binding,
                bundle=bundle,
                from_file=saved,
                github_read=online,
            )
            report = verify.evaluate(
                args, github_reader=read_comment, attempt_handoffs=edges
            )
            if online and report["verdict"] in ("ESTABLISHED", "PENDING"):
                recheck()
            if online and report["verdict"] == "ESTABLISHED":
                n = expect["last_attempt"]
                count = "the one attempt" if n == 1 else f"all {n} attempts"
                claim = report["allowed_claim"].partition(", ")[2]
                report["allowed_claim"] = (
                    f"Across {count} GitHub reported as of {audit['provider_as_of']}, {claim}"
                )
    except verify.Decision as error:
        # A changed or unreadable final horizon cannot leave an established linkage or a green exit.
        report["request_to_record"] = "NOT_ESTABLISHED"
        if "request_to_record" in report["checked"]:
            report["checked"].remove("request_to_record")
            if "request_to_record" not in report["unchecked"]:
                report["unchecked"].append("request_to_record")
        verify.fail_report(report, error)
    except downstream.Unavailable as error:
        verify.fail_report(
            report,
            verify.Decision(
                "ACQUISITION_UNAVAILABLE",
                error.reason,
                "Cannot confirm. The required GitHub metadata or original artifact could not be read.",
                [
                    "Obtain read access to the selected workflow run and its attempt-scoped artifacts; recheck read-only."
                ],
            ),
        )
        audit["acquisition_failure"] = {
            "reason": error.reason,
            "endpoint": error.endpoint,
        }
        report["request_to_record"] = "NOT_ESTABLISHED"
        if "request_to_record" in report["checked"]:
            report["checked"].remove("request_to_record")
            report["unchecked"].append("request_to_record")
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        verify.fail_report(
            report,
            verify.Decision(
                "INVALID_INPUT",
                "INVALID_DATA",
                "Cannot confirm. A required run field or local evidence input is missing or malformed.",
                [
                    "Check the declared task scope and readable original input filenames."
                ],
            ),
        )
    audit["observed_at"] = verify.utc()
    decision.write(directory / ACQUISITION, audit)
    return verify.write_report(
        report, directory / decision.REPORT, directory / decision.DETAIL
    )


def policy(spec_path, directory):
    spec = own_inputs.load(spec_path)
    policy = {
        "observation": spec["policy"],
        "producer_origin": spec["producer_origin"],
        "require_exact_content": bool(
            spec.get("require_exact_content") or spec.get("expected_body_file")
        ),
    }
    inv = {
        "schema_version": "1",
        "invocation_id": str(uuid.uuid4()),
        "started_at": decision.now(),
        "declared_policies": [policy],
        "evaluator_revision": {
            "example": decision.EXAMPLE_VERSION,
            "sha256": decision.digest((decision.HERE / "verify.py").read_bytes()),
        },
        "expectation": None,
        "expectation_sha256": None,
        "expectation_encoding": "exact-input-bytes",
        "scope": {},
        "producer_origin": "LOCAL_FILES",
        "report_sha256": None,
        "verifier_exit": None,
    }
    with tempfile.TemporaryDirectory(prefix="assigned-comment-") as tmp:
        binding = Path(tmp) / "expected.json"
        with (
            (directory / "verifier.stdout").open("wb") as out,
            (directory / "verifier.stderr").open("wb") as err,
        ):
            child = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "verify",
                    str(spec_path),
                    str(directory),
                    str(binding),
                ],
                stdout=out,
                stderr=err,
                check=False,
            )
        inv["verifier_exit"] = child.returncode
        if binding.is_file():
            raw = binding.read_bytes()
            inv["expectation"] = decision.selected(raw)
            inv["expectation_sha256"] = decision.digest(raw)
    audit = (
        own_inputs.load(directory / ACQUISITION)
        if (directory / ACQUISITION).is_file()
        else {}
    )
    inv["producer_origin"] = audit.get("producer_origin", "LOCAL_FILES")
    report_path = directory / decision.REPORT
    raw = report_path.read_bytes() if report_path.is_file() else None
    inv.update(
        report_sha256=decision.digest(raw) if raw is not None else None,
        finished_at=decision.now(),
    )
    decision.write(directory / decision.INVOCATION, inv)
    result = decision.persist_result(directory, inv, raw, policy)
    if audit.get("archive_observations"):
        with (directory / decision.NOTE).open("a", encoding="utf-8") as f:
            for obs in audit["archive_observations"]:
                ident = f" #{obs['archive_id']}" if obs["archive_id"] else ""
                f.write(
                    f"Run {audit['scope']['run_id']} attempt {obs['attempt']}, archive {obs['archive']}{ident}: {obs['status']} ({', '.join(obs['members'])}). Reacquire only the indicated original.\n"
                )
    if audit.get("eligible_originals"):
        with (directory / decision.NOTE).open("a", encoding="utf-8") as f:
            f.write(
                "\nEligible original requests (choose from the independent assignment):\n"
            )
            for r in audit["eligible_originals"]:
                f.write(
                    f"- Attempt {r['attempt']}, call {r['tool_call_id']}, requested PR {r['target_pr'] or 'triggering target'}.\n"
                )
    return result["consumer_exit"]


if __name__ == "__main__":
    mode, spec, folder, *rest = sys.argv[1:]
    if mode == "policy":
        sys.exit(policy(Path(spec), Path(folder)))
    sys.exit(verify_input(own_inputs.load(Path(spec)), Path(folder), Path(rest[0])))
