#!/usr/bin/env python3
"""Qualify the compiled consumer using controlled native inputs and exact real comment GETs."""

import argparse
import base64
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

EXAMPLE = Path("examples/gh-aw-comment-completion")
FIXTURES = EXAMPLE / "fixtures"
LOCK = Path(".github/workflows/comment-producer.lock.yml")
PUBLIC_RUN = "46764076028"
PUBLIC_REPO = "github/gh-aw-firewall"
PUBLIC_PR = 12481
PUBLIC_IDS = [7328433959, 7328836108]
ORIGINAL_LOCK_SHA256 = (
    "b697cf9b8389579fb6e7e4014fbc0ca86f2c85f0cdd4aedb8b223d19f3843960"
)
HEAD = "a" * 40


def store(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def transport():
    """Controlled GitHub CLI transport for qualification. The only real requests are exact comment GETs."""
    args = sys.argv[1:]
    if len(args) != 6 or args[:5] != [
        "api",
        "--hostname",
        "github.com",
        "--method",
        "GET",
    ]:
        return 64
    work = Path(os.environ["QUALIFICATION_TRANSPORT"])
    path = args[5]
    if os.environ.get("QUALIFICATION_OWNED_TERMINAL") == "1":
        return terminal_transport(work, args, path)
    spec = json.loads((work / "routes.json").read_bytes())
    if path in spec["fixture_routes"]:
        sys.stdout.buffer.write((work / spec["fixture_routes"][path]).read_bytes())
        return 0
    if path not in spec["comment_routes"]:
        return 65
    with (work / "destination-gets.jsonl").open("a") as ledger:
        ledger.write(
            json.dumps(
                {
                    "method": "GET",
                    "url": "https://api.github.com/" + path,
                    "at": stamp(),
                }
            )
            + "\n"
        )
    if path != spec["permitted_comment_get"]:
        return 65
    return subprocess.run([os.environ["QUALIFICATION_REAL_GH"], *args]).returncode


def terminal_transport(work, args, path):
    """Read genuine same-run metadata; omit one existing archive only in the qualification view."""
    repo = "repos/independent-product-lab/tracevity-github-effect-demo"
    root = f"{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    real = [os.environ["QUALIFICATION_REAL_GH"], *args]
    if path == root + "/artifacts?per_page=100&page=1":
        res = subprocess.run(real, capture_output=True, check=True)
        listing = json.loads(res.stdout)
        if (
            listing["total_count"] != len(listing["artifacts"])
            or len(listing["artifacts"]) >= 100
        ):
            raise RuntimeError("Expected one complete artifact-list page")
        hidden = [a for a in listing["artifacts"] if a["name"] == "safe-outputs-items"]
        agents = [a for a in listing["artifacts"] if a["name"] == "agent"]
        if len(hidden) != 1 or len(agents) != 1:
            raise RuntimeError(
                "Expected the genuine current agent and terminal receipt archives"
            )
        store(
            work / "archives.json",
            {
                "omitted_artifact": {k: hidden[0][k] for k in ("id", "name", "digest")},
                "retained_agent_artifact": {
                    k: agents[0][k] for k in ("id", "name", "digest")
                },
            },
        )
        listing["artifacts"] = [
            a for a in listing["artifacts"] if a["name"] != "safe-outputs-items"
        ]
        listing["total_count"] = len(listing["artifacts"])
        print(json.dumps(listing))
        return 0
    allowed = {
        root,
        f"{root}/attempts/1/jobs?per_page=100&page=1",
        f"{repo}/contents/{LOCK}?ref={os.environ['GITHUB_WORKFLOW_SHA']}",
    }
    meta = work / "archives.json"
    if meta.exists():
        identifier = json.loads(meta.read_bytes())["retained_agent_artifact"]["id"]
        allowed.add(f"{repo}/actions/artifacts/{identifier}/zip")
    if path not in allowed:
        with (work / "denied-gets.jsonl").open("a") as log:
            log.write(json.dumps(path) + "\n")
        return 65
    return subprocess.run(real).returncode


def owned_terminal(out):
    """Exercise the actual compiled consumer after the native producer has ended."""
    if (
        os.environ.get("GITHUB_REPOSITORY_ID") != "1352945937"
        or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"
        or os.environ.get("SELECTION_STATUS") != "SELECTED"
        or os.environ.get("SAFE_OUTPUTS_STATE") != "success"
    ):
        raise RuntimeError(
            "Use a fresh successful first attempt in the owned demo with its nominated original"
        )
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        real = shutil.which("gh")
        if real is None:
            raise RuntimeError("GitHub CLI required for this hosted read")
        (work / "gh").symlink_to(Path(__file__).resolve())
        env = {
            **os.environ,
            "PATH": str(work) + os.pathsep + os.environ["PATH"],
            "QUALIFICATION_TRANSPORT": str(work),
            "QUALIFICATION_OWNED_TERMINAL": "1",
            "QUALIFICATION_REAL_GH": real,
            "RUNNER_TEMP": str(out),
            "GITHUB_OUTPUT": str(out / "decision-outputs.txt"),
        }
        code, decision, report, checklist = exercise_consumer(env, out)
        if (
            code != 3
            or decision["verifier_exit"] != 3
            or decision["action"] != "INVESTIGATE"
            or report["verdict"] != "MISSING_EVIDENCE"
            or (work / "denied-gets.jsonl").exists()
        ):
            raise RuntimeError(
                "Expected held terminal evidence with no destination GET attempt"
            )
        store(
            out / "receipt.json",
            {
                "alteration": "Read-only projection omits the existing safe-outputs-items archive from its listing.",
                "run": os.environ["GITHUB_RUN_ID"],
                "attempt": 1,
                "input_archive_ids": json.loads((work / "archives.json").read_bytes()),
                "destination_gets": [],
                "verifier_exit": decision["verifier_exit"],
                "consumer_exit": code,
                "verdict": report["verdict"],
                "reasons": report["reasons"],
                "checklist": checklist,
            },
        )
    return 0


def read_fixture_rows(file):
    return [json.loads(line) for line in (FIXTURES / file).read_bytes().splitlines()]


def record(repo, pr, call, output, cid, body):
    """Controlled request, acknowledgment, execution and item with explicit case ownership."""
    start, ack = read_fixture_rows("agent-session.jsonl")
    start["data"].update(
        toolCallId=call, arguments={"item_number": str(pr), "body": body}
    )
    ack["data"].update(
        toolCallId=call,
        result={"content": json.dumps({"result": "success", "output_id": output})},
    )
    url = f"https://github.com/{repo}/pull/{pr}#issuecomment-{cid}"
    ex = read_fixture_rows("safe-output-executions.jsonl")[0]
    ex.update(output_id=output, url=url)
    item = read_fixture_rows("safe-output-items.jsonl")[0]
    item.update(
        number=pr,
        repo=repo,
        id=cid,
        url=url,
        target={"number": pr, "provider": "github", "repository": repo},
    )
    return {
        "session": [start, ack],
        "executions": [ex],
        "items": [item],
        "state": "success",
    }


def combined(first, second):
    return {
        **{key: first[key] + second[key] for key in ("session", "executions", "items")},
        "state": "success",
    }


def archived(rows):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for file, values in rows.items():
            archive.writestr(
                file, b"".join(json.dumps(v).encode() + b"\n" for v in values)
            )
    return buf.getvalue()


def build_transport(work, repo, run_id, ids, attempts, permitted_cid):
    routes = {}

    def put(route, data):
        name = str(len(routes)) + ".response"
        routes[route] = name
        (work / name).write_bytes(
            data if isinstance(data, bytes) else json.dumps(data).encode()
        )

    prefix = "repos/" + repo
    run = f"{prefix}/actions/runs/{run_id}"
    put(
        run,
        {
            "id": int(run_id),
            "path": str(LOCK),
            "run_attempt": len(attempts),
            "head_sha": HEAD,
            "repository": {"full_name": repo},
            "event": "workflow_dispatch",
            "pull_requests": [],
        },
    )
    put(
        f"{prefix}/contents/{LOCK}?ref={HEAD}",
        {"content": base64.b64encode(LOCK.read_bytes()).decode()},
    )
    artifacts = []
    for n, rows in enumerate(attempts, 1):
        jobs = []
        timestamp = f"2026-01-{n:02d}T12:00:00Z"
        for j, (name, job, step, members) in enumerate(
            [
                (
                    "agent",
                    "agent",
                    "Upload agent artifacts",
                    {"agent-session.jsonl": rows["session"]},
                ),
                (
                    "safe-outputs-items",
                    "safe_outputs",
                    "Upload Safe Outputs Items",
                    {
                        "safe-output-executions.jsonl": rows["executions"],
                        "safe-output-items.jsonl": rows["items"],
                    },
                ),
            ]
        ):
            if name == "agent" and rows["session"] is None:
                continue
            if name == "agent" and "queue" in rows:
                members["agent_output.json"] = [rows["queue"]]
            blob = archived(members)
            identifier = n * 10 + j
            put(f"{prefix}/actions/artifacts/{identifier}/zip", blob)
            artifacts.append(
                {
                    "name": name,
                    "workflow_run": {"id": int(run_id)},
                    "id": identifier,
                    "created_at": timestamp,
                    "size_in_bytes": len(blob),
                    "expired": False,
                    "digest": "sha256:" + hashlib.sha256(blob).hexdigest(),
                }
            )
            jobs.append(
                {
                    "name": job,
                    "run_id": int(run_id),
                    "id": 1000 + identifier,
                    "run_attempt": n,
                    "status": rows["state"]
                    if j and rows["state"] == "in_progress"
                    else "completed",
                    "conclusion": (
                        None if rows["state"] == "in_progress" else rows["state"]
                    )
                    if j
                    else "success",
                    "steps": [
                        {
                            "name": step,
                            "number": 4,
                            "started_at": timestamp,
                            "completed_at": timestamp,
                            "conclusion": "success",
                        }
                    ],
                }
            )
            if name == "agent" and "queue" in rows:
                text = f"Artifact agent has been successfully uploaded! Final size is {len(blob)} bytes. Artifact ID is {identifier}\n"
                put(
                    f"{prefix}/actions/jobs/{1000 + identifier}/steps/4/logs",
                    text.encode(),
                )
            if name == "safe-outputs-items" and "consume_from" in rows:
                origin = next(a for a in artifacts if a["id"] == rows["consume_from"])
                jobs[-1]["steps"].append(
                    {
                        "name": "Download agent output artifact",
                        "number": 3,
                        "conclusion": "success",
                    }
                )
                text = (
                    f"Preparing to download the following artifacts:\n"
                    f"- agent (ID: {origin['id']}, Size: {origin['size_in_bytes']}, Expected Digest: {origin['digest']})\n"
                    "Total of 1 artifact(s) downloaded\nDownload artifact has finished successfully\n"
                )
                put(
                    f"{prefix}/actions/jobs/{1000 + identifier}/steps/3/logs",
                    text.encode(),
                )
        put(
            f"{run}/attempts/{n}/jobs?per_page=100&page=1",
            {"total_count": len(jobs), "jobs": jobs},
        )
    put(
        run + "/artifacts?per_page=100&page=1",
        {"total_count": len(artifacts), "artifacts": artifacts},
    )
    store(
        work / "routes.json",
        {
            "fixture_routes": routes,
            "comment_routes": [f"{prefix}/issues/comments/{cid}" for cid in ids],
            "permitted_comment_get": f"{prefix}/issues/comments/{permitted_cid}"
            if permitted_cid
            else None,
        },
    )


def compiled_command(job, step_id):
    # gh-aw emits scripts as YAML literal blocks. Stop at the next step property,
    # including jobs where the condition appears between the id and the script.
    source = LOCK.read_text()
    section = source.split("\n  " + job + ":\n", 1)[1]
    section = re.split(r"^  [^ #].*:|^  # ", section, maxsplit=1, flags=re.M)[0]
    block = section.split("        id: " + step_id + "\n", 1)[1]
    block = block.split("\n      - name: ", 1)[0]
    lines = block.split("        run: |\n", 1)[1].splitlines()
    script = []
    for line in lines:
        if not line.startswith("          "):
            break
        script.append(line[10:])
    if not script:
        raise RuntimeError(f"No compiled script found for {job}.{step_id}")
    return "\n".join(script)


def run_compiled(job, step_id, env):
    return subprocess.run(
        ["bash", "-e", "-u", "-o", "pipefail", "-c", compiled_command(job, step_id)],
        env=env,
    ).returncode


def specs(scope):
    repo, pr, run_id, ids = (
        scope[k] for k in ("repository", "pr", "run_id", "comment_ids")
    )
    marker = scope.get("marker", f"Build report for run {run_id} on PR #{pr}")
    earlier = record(
        repo,
        pr,
        scope["first_call"],
        "so_ll3g4l5n9sZq",
        ids[0],
        "Independent request for the earlier comment.",
    )
    selected = record(
        repo,
        pr,
        scope["selected_call"],
        "so_q1Tm30lWB0ZV",
        ids[1],
        marker + "\n\n" + scope["dynamic_text"],
    )
    yield (
        "second-request",
        [combined(earlier, selected)],
        None,
        "ESTABLISHED",
        0,
        ids[1],
    )
    yield (
        "second-request-reversed",
        [combined(selected, earlier)],
        None,
        "ESTABLISHED",
        0,
        ids[1],
    )
    if scope.get("positive_only"):
        return
    # These classifications differ only by the recorded producer lifecycle.
    for name, state, verdict in (
        ("acknowledged-queue", "in_progress", "PENDING"),
        ("terminal-missing", "success", "MISSING_EVIDENCE"),
    ):
        rows = deepcopy(selected)
        rows.update(executions=[], items=[], state=state)
        yield name, [rows], None, verdict, 3, None
    ambiguous = deepcopy(earlier)
    ambiguous["session"][0]["data"]["arguments"]["body"] = (
        marker + "\n\nA different report."
    )
    yield (
        "ambiguous-task-marker",
        [combined(ambiguous, selected)],
        None,
        "AMBIGUOUS",
        3,
        None,
    )
    # Input-coverage regressions exercise the currently checked-out implementation.
    failed = deepcopy(selected)
    failed["state"] = "failure"
    failed["executions"][0].update(status="failure", url=None)
    failed["items"] = []
    yield (
        "selected-execution-failed",
        [earlier, failed],
        None,
        "MISSING_EVIDENCE",
        3,
        None,
    )
    # Reproduce a safe_outputs-only rerun with a single retained archive and a
    # provider-shaped forward download receipt. Both attempts are fixture transport.
    origin, retry = deepcopy(failed), deepcopy(selected)
    args = origin["session"][0]["data"]["arguments"]
    origin["queue"] = {
        "items": [
            dict(
                args,
                type="add_comment",
                output_id=selected["executions"][0]["output_id"],
            )
        ],
        "errors": [],
    }
    retry.update(session=None, consume_from=10)
    yield (
        "verified-forward-download",
        [origin, retry],
        scope["selected_call"],
        "ESTABLISHED",
        0,
        ids[1],
    )
    start_only, ack_only = deepcopy(selected), deepcopy(selected)
    start_only.update(
        session=start_only["session"][:1], executions=[], items=[], state="failure"
    )
    ack_only["session"] = ack_only["session"][1:]
    yield (
        "split-request-and-ack",
        [start_only, ack_only],
        scope["selected_call"],
        "MISSING_EVIDENCE",
        3,
        None,
    )
    overlap = record(
        repo,
        pr,
        scope["first_call"],
        "so_ll3g4l5n9sZq",
        ids[1],
        "Another original request.",
    )
    yield (
        "conflicting-create-owners",
        [combined(overlap, selected)],
        None,
        "CONTRADICTORY",
        2,
        None,
    )


def exercise_consumer(env, dest):
    assigned = json.loads(env.get("TRUSTED_EXPECTATION_JSON") or "{}")
    env = {**env, "ASSIGNED_ORIGINAL": assigned.get("tool_call_id") or ""}
    code = run_compiled("verify_comment", "completion", env)
    outputs = dict(
        line.split("=", 1)
        for line in Path(env["GITHUB_OUTPUT"]).read_text().splitlines()
    )
    directory = Path(outputs["decision_dir"])
    invocation = Path(outputs["invocation_dir"])
    if (
        invocation.parent != (dest / "comment-checks").resolve()
        or directory.parent != invocation
    ):
        raise RuntimeError(
            "The official command returned an unrelated invocation directory"
        )
    report = json.loads((directory / "completion-report.v1.json").read_bytes())
    decision = json.loads((directory / "completion-decision.v1.json").read_bytes())
    witnessed = json.loads((invocation / "checklist-action.json").read_bytes())
    if (
        decision["verdict"] != report["verdict"]
        or decision["report_sha256"]
        != hashlib.sha256(
            (directory / "completion-report.v1.json").read_bytes()
        ).hexdigest()
    ):
        raise RuntimeError(
            "The separate checklist received a decision for a different report"
        )
    if (
        Path(env["GITHUB_STEP_SUMMARY"]).read_text().rstrip()
        != (invocation / "note.txt").read_text().rstrip()
    ):
        raise RuntimeError("The Actions summary differs from the official command note")
    if witnessed["exit"] != code or str(code) != outputs["checklist_exit"]:
        raise RuntimeError("The official command's actual checklist exit differs")
    if decision["consumer_exit"] != code or str(code) != outputs["consumer_exit"]:
        raise RuntimeError("Consumer output and actual process exit differ")
    advance = (
        code == 0
        and outputs["advance_allowed"] == "true"
        and outputs["consumer_exit"] == "0"
    )
    # A new runner normally receives this invocation through the download-artifact step.
    shutil.copytree(directory, dest / "received-decision")
    next_env = {
        **env,
        "ADVANCE_OUTPUT": "true" if advance else "false",
        "DECISION_RESULT": "success" if code == 0 else "failure",
        "CONSUMER_EXIT_OUTPUT": outputs["consumer_exit"],
        "INVOCATION_ID": outputs["invocation_id"],
        "DECISION_SHA256": outputs["decision_sha256"],
    }
    step = "advance" if advance else "hold"
    checklist_exit = run_compiled("release_checklist", step, next_env)
    receipt = json.loads((dest / "checklist-action.json").read_bytes())
    state = json.loads((dest / "release-checklist.json").read_bytes())
    if (
        receipt["exit"] != checklist_exit
        or checklist_exit != code
        or receipt["state"] != state["state"]
        or state["state"] != ("ADVANCED" if advance else "OPEN")
        or receipt["action"] != decision["action"]
    ):
        raise RuntimeError("Compiled checklist action, state or actual exit differs")
    return (
        code,
        decision,
        report,
        {
            "compiled_step": step,
            "exit": checklist_exit,
            "state": state["state"],
            "action": receipt["action"],
        },
    )


def run_fixture_cases(out, scope):
    results = []
    for name, attempts, call_id, verdict, desired_code, cid in specs(scope):
        dest = out / name
        dest.mkdir(parents=True)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            build_transport(
                work,
                scope["repository"],
                scope["run_id"],
                scope["comment_ids"],
                attempts,
                cid,
            )
            real_gh = shutil.which("gh")
            if not real_gh:
                raise RuntimeError("Install GitHub CLI and authenticate a reader")
            (work / "gh").symlink_to(Path(__file__).resolve())
            env = {
                **os.environ,
                "QUALIFICATION_REAL_GH": real_gh,
                "QUALIFICATION_TRANSPORT": str(work),
                "PATH": str(work) + os.pathsep + os.environ["PATH"],
                "EXPECTED_PR": str(scope["pr"]),
                "GITHUB_REPOSITORY": scope["repository"],
                "GITHUB_RUN_ID": scope["run_id"],
                "GITHUB_RUN_ATTEMPT": str(len(attempts)),
                "GITHUB_OUTPUT": str(work / "selected"),
                "GITHUB_WORKFLOW_REF": f"{scope['repository']}/{LOCK}@refs/heads/main",
                "GITHUB_WORKFLOW_SHA": HEAD,
                "GITHUB_STEP_SUMMARY": str(dest / "summary.md"),
                "RUNNER_TEMP": str(dest),
                "SAFE_OUTPUTS_STATE": attempts[-1]["state"],
                "JOB_COMMENT_ID": str(scope["comment_ids"][0])
                if len(attempts) == 1
                else "",
            }
            if call_id is None:
                selected = run_compiled("select_request", "select", env)
            else:
                selected = subprocess.run(
                    [
                        sys.executable,
                        str(EXAMPLE / "select_request.py"),
                        "--tool-call-id",
                        call_id,
                    ],
                    env=env,
                ).returncode
            if selected != (3 if verdict == "AMBIGUOUS" else 0):
                raise RuntimeError(f"Unexpected nomination exit {selected} for {name}")
            output = dict(
                line.split("=", 1)
                for line in (work / "selected").read_text().splitlines()
            )
            env.update(
                TRUSTED_EXPECTATION_JSON=output["expectation_json"],
                SELECTION_STATUS=output["selection_status"],
            )
            env["GITHUB_OUTPUT"] = str(dest / "decision-outputs.txt")
            code, decision, report, checklist = exercise_consumer(env, dest)
            gets = work / "destination-gets.jsonl"
            reads = (
                [json.loads(line) for line in gets.read_bytes().splitlines()]
                if gets.exists()
                else []
            )
            summary = (dest / "summary.md").read_text()
            actual = [r["url"] for r in reads]
            expected = (
                [
                    f"https://api.github.com/repos/{scope['repository']}/issues/comments/{cid}"
                ]
                if cid
                else []
            )
            effective = report["provenance"]["destination"].get("kind")
            if (
                (report["verdict"], code, actual) != (verdict, desired_code, expected)
                or report["exit_code"] != code
                or decision["action"] not in summary
            ):
                raise RuntimeError(
                    f"{name}: {report['verdict']}, {report['reasons']}, exit {code}, reads {actual}; see {dest}"
                )
            required_action = {"ESTABLISHED": "ADVANCE", "PENDING": "RECHECK"}.get(
                verdict, "INVESTIGATE"
            )
            if (
                decision["verifier_exit"] != desired_code
                or decision["action"] != required_action
            ):
                raise RuntimeError(
                    f"{name}: unexpected observed verifier exit or checklist action"
                )
            specific = {
                "acknowledged-queue": "QUEUED_ACKNOWLEDGED",
                "terminal-missing": "INCOMPLETE_RECEIPTS",
                "ambiguous-task-marker": "MULTIPLE_ORIGINAL_REQUESTS",
            }
            if name in specific and specific[name] not in report["reasons"]:
                raise RuntimeError(f"{name}: the underlying reason was lost")
            if effective != ("PROVIDER_ACQUIRED" if cid else "NOT_ACQUIRED"):
                raise RuntimeError(f"Unexpected destination provenance {effective}")
            if name == "verified-forward-download" and not any(
                x.get("reason") == "VERIFIED_HANDOFF_FROM_ATTEMPT_1"
                and x.get("attempt") == 2
                for x in report["provenance"]["workflow_inputs"]
            ):
                raise RuntimeError(
                    "Forward handoff was not established by the consumer"
                )
            receipt = {
                "scenario": name,
                "native_transport": "controlled fixture archives and workflow API responses",
                "destination_transport": "real gh api GET to current public record"
                if cid
                else "no destination read",
                "selector_exit": selected,
                "selection_status": output["selection_status"],
                "trusted_selector": json.loads(output["expectation_json"])
                if output["expectation_json"]
                else None,
                "destination_gets": reads,
                "summary": "summary.md",
                "report": "received-decision/completion-report.v1.json",
                "action": decision["action"],
                "verifier_exit": decision["verifier_exit"],
                "consumer_exit": code,
                "checklist": checklist,
                "verdict": verdict,
                "reasons": report["reasons"],
                "exit": code,
            }
            store(dest / "receipt.json", receipt)
            results.append(receipt)
    return results


def original_run(out):
    out.mkdir(parents=True)
    e = json.loads((FIXTURES / "expected-request.json").read_bytes())
    e["claim_scope"] = "fresh_destination"
    store(out / "expectation.json", e)
    command = [
        sys.executable,
        str(EXAMPLE / "downstream.py"),
        "--expect",
        str(out / "expectation.json"),
        "--trusted-lock-sha256",
        ORIGINAL_LOCK_SHA256,
        "--github-read",
        "--out",
        str(out / "completion-report.json"),
        "--summary",
        str(out / "summary.md"),
    ]
    code = subprocess.run(command).returncode
    report = json.loads((out / "completion-report.json").read_bytes())
    receipt = {
        "native_transport": "real GitHub Actions API and original archived producer run",
        "destination_transport": report["provenance"]["destination"],
        "verdict": report["verdict"],
        "reasons": report["reasons"],
        "exit": code,
    }
    store(out / "receipt.json", receipt)
    if (
        report["exit_code"] != code
        or report["allowed_claim"] not in (out / "summary.md").read_text()
    ):
        raise RuntimeError("Original-run JSON, job summary and exit differ")
    if code == 0 and report["verdict"] == "ESTABLISHED":
        provider = report["provenance"]["destination"]
        archive_ids = {
            row.get("role"): row.get("artifact_id")
            for row in report["provenance"]["workflow_inputs"]
        }
        if (
            provider.get("kind") != "PROVIDER_ACQUIRED"
            or provider.get("http_status") != 200
            or provider.get("endpoint")
            != f"https://api.github.com/repos/{PUBLIC_REPO}/issues/comments/{PUBLIC_IDS[1]}"
            or report["candidates"]["comment_ids"] != [PUBLIC_IDS[1]]
            or archive_ids
            != {"session": 15549432637, "executions": 15548324411, "items": 15548324411}
            or e["tool_call_id"] != report["request"]["tool_call_id"]
        ):
            raise RuntimeError(
                "Original destination readback did not identify the expected request"
            )
    elif code != 3 or report["verdict"] != "ACQUISITION_UNAVAILABLE":
        raise RuntimeError("Inspect the original-run receipt at " + str(out))
    return receipt


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "api":
        return transport()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument(
        "--challenge",
        type=Path,
        help="Predeclared optional second public PR and selectors",
    )
    parser.add_argument(
        "--require-original",
        action="store_true",
        help="Require access to the original run's archives",
    )
    parser.add_argument(
        "--owned-terminal",
        action="store_true",
        help="On the owned producer run, deliberately withhold its terminal archive to qualify the hold path",
    )
    args = parser.parse_args()
    out = args.out_dir.resolve()
    out.mkdir(parents=True, exist_ok=False)
    if args.owned_terminal:
        return owned_terminal(out)
    original = original_run(out / "original-run")
    scope = {
        "repository": PUBLIC_REPO,
        "pr": PUBLIC_PR,
        "run_id": PUBLIC_RUN,
        "comment_ids": PUBLIC_IDS,
        "first_call": "earlier_qa_call",
        "selected_call": "independent_selected_qa_call",
        "dynamic_text": "The operator requested a bounded build receipt; the writer chose this wording.",
    }
    if args.challenge:
        scope = json.loads(args.challenge.read_bytes())
        scope["positive_only"] = True
    probes = run_fixture_cases(out, scope)
    store(
        out / "index.json",
        {
            "recorded_at": stamp(),
            "compiled_lock_sha256": hashlib.sha256(LOCK.read_bytes()).hexdigest(),
            "compiled_selector_step": compiled_command("select_request", "select"),
            "compiled_verifier_step": compiled_command("verify_comment", "completion"),
            "original_run": original,
            "controlled_native_cases": probes,
        },
    )
    print(f"Original run: {original['verdict']} (exit {original['exit']})")
    for r in probes:
        print(
            f"{r['scenario']}: {r['verdict']} ({r['reasons'][0]}, exit {r['exit']}, {len(r['destination_gets'])} provider comment GETs)"
        )
    return int(args.require_original and original["exit"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
