"""Resolve independent task scope and prepare original inputs for the existing verifier."""

import argparse
import base64
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

import downstream
import prepare_evidence
import select_request
import verify


def load(path):
    return verify.decode(verify.read(path))


def put(path, value):
    path.write_bytes(json.dumps(value, sort_keys=True).encode("utf-8"))


def different(field):
    verify.contradiction(
        "CONFLICTING_TASK_SCOPE",
        f"The declared {field} disagrees with another input. Correct the task scope and reacquire the affected original.",
    )


def horizon_mismatch():
    verify.missing(
        "ATTEMPT_HORIZON_CHANGED",
        "The attempt horizon disagrees with the supplied files or current GitHub run.",
        "Read the current run attempt count and reacquire each original attempt without repeating any write.",
    )


def confirm_horizon(expected, *observed):
    if not verify.positive(expected) or expected > 100:
        verify.invalid("Declare an attempt horizon between 1 and 100.")
    if any(v is not None and (type(v) is not int or v != expected) for v in observed):
        horizon_mismatch()


def inventory(paths, pr=None):
    found = set()
    for n, path in paths:
        for call, number, body in select_request.original_requests([verify.read(path)]):
            if pr is None or (number is None or str(number) == str(pr)):
                found.add((n, call, str(number) if number is not None else None))
    return [
        {"attempt": n, "tool_call_id": call, "target_pr": number}
        for n, call, number in sorted(found, key=lambda x: (x[0], x[1], str(x[2])))
    ]


def select(spec, fallback, paths, pr, audit):
    explicit = [
        k
        for k in ("tool_call_id", "marker", "request_body_sha256")
        if spec.get(k) is not None
    ]
    chosen = {
        k: v
        for k, v in fallback.items()
        if v is not None and k in ("tool_call_id", "marker", "request_body_sha256")
    }
    if explicit:
        chosen = {k: spec[k] for k in explicit}
    if len(chosen) > 1:
        verify.invalid(
            "Use one independent original call ID, preassigned marker or predeclared request-body digest."
        )
    if not chosen or spec.get("list_requests"):
        audit["eligible_originals"] = inventory(paths, pr)
        verify.missing(
            "ORIGINAL_SELECTOR_REQUIRED",
            ("Original request discovery leaves the checklist open." if spec.get("list_requests")
             else "The run identifies no particular promised request."),
            "Select a listed original tool-call ID from the independent task, or obtain the producer's preassigned selector.",
        )
    if "marker" in chosen:
        select_request.validate_marker(chosen["marker"])
        state, resolved = select_request.nominate_marker(
            pr, chosen["marker"], [verify.read(p) for _, p in paths]
        )
        if not resolved:
            audit["eligible_originals"] = inventory(paths, pr)
            if state == "AMBIGUOUS":
                verify.stop(
                    "AMBIGUOUS",
                    "MULTIPLE_ORIGINAL_REQUESTS",
                    "Several original requests matched the assigned marker.",
                    ["Supply one independently selected original tool-call ID."],
                )
            verify.missing(
                "ORIGINAL_REQUEST_MISSING",
                "No eligible original matched the preassigned marker.",
                "Obtain the original session for this attempt or supply the original assigned call ID.",
            )
        return resolved
    return chosen


def saved_run(root):
    for name in ("run.json", "run-provider.json"):
        path = root / name
        if path.is_file():
            raw = load(path)
            repo = raw.get("repository")
            return {
                "last_attempt": raw.get("run_attempt"),
                "run_id": str(raw.get("id", raw.get("run_id", ""))),
                "workflow": raw.get("path", raw.get("workflow")),
                "repository": repo.get("full_name") if isinstance(repo, dict) else repo,
            }
    return {}


def existing_sessions(root, bundle):
    paths = []
    seen = {}
    for row in bundle.get("attempts", []):
        v = row.get("session")
        if not v or "path" not in v:
            continue
        rel = v["path"]
        if (
            not isinstance(rel, str)
            or not rel
            or Path(rel).is_absolute()
            or ".." in Path(rel).parts
        ):
            verify.invalid("Use an original path within the evidence directory.")
        path = (root / rel).resolve()
        if not path.is_relative_to(root.resolve()):
            verify.invalid("The original session path escapes its evidence directory.")
        if not path.is_file():
            continue
        actual = verify.digest(verify.read(path))
        if actual != v.get("sha256"):
            verify.invalid(
                f"Run {bundle.get('run_id')} attempt {row['number']} agent/agent-session.jsonl differs from the recorded hash. Reacquire that attempt's original agent archive."
            )
        if actual in seen and seen[actual] != row["number"]:
            verify.contradiction(
                "REUSED_ORIGINAL_SESSION",
                "The same original session bytes were assigned to different attempts. Supply each attempt's actual session or an authenticated forward handoff.",
            )
        seen[actual] = row["number"]
        paths.append((row["number"], path))
    return paths


def bare_plan(root, task):
    scope = {
        k: task[k] for k in ("repository", "workflow", "run_id", "pr", "last_attempt")
    }
    scope.update(
        object=task.get("object", "github.issue_comment"),
        operation=task.get("operation", "create"),
        create_only=task.get("create_only"),
        attempts=[],
        files=[],
    )
    states = task.get("attempt_states")
    if not isinstance(states, dict):
        verify.invalid(
            "In request.json declare attempt_states from the original safe_outputs jobs."
        )
    for k, state in states.items():
        if not re.fullmatch(r"[1-9][0-9]{0,2}", k):
            verify.invalid("Use decimal attempt numbers.")
        n = int(k)
        if n > scope["last_attempt"]:
            horizon_mismatch()
        scope["attempts"].append({"number": n, "state": state})
        for role, member in prepare_evidence.MEMBERS.items():
            path = root / f"attempt-{n}" / member
            if path.is_file():
                scope["files"].append(
                    {
                        "role": role,
                        "attempt": n,
                        "run_id": scope["run_id"],
                        "path": str(path.relative_to(root)),
                        "origin": "adopter_declared",
                    }
                )
    return scope


def offline(spec, scratch, audit):
    root = Path(spec["evidence_dir"])
    task = {}
    for name in ("request.json", "expected-request.json"):
        if (root / name).is_file():
            task = load(root / name)
            break
    plan = None
    for name in ("assignments.json", "assignments.example.json"):
        if (root / name).is_file():
            plan = load(root / name)
            break
    manifest = root / "run-evidence.json"
    if not manifest.is_file() and plan is None:
        if not task:
            verify.missing(
                "ORIGINAL_FOLDER_SCOPE_MISSING",
                "No independent run scope was supplied in the folder.",
                "Supply request.json with repository, PR, compiled workflow, run ID, attempt horizon, safe_outputs states and create-only declaration.",
            )
        plan = bare_plan(root, task)
    bundle = load(manifest) if manifest.is_file() else {}
    reference = plan or {}
    scope = {}
    provider = saved_run(root)
    for k in (
        "repository",
        "pr",
        "workflow",
        "run_id",
        "last_attempt",
        "operation",
        "object",
    ):
        values = [
            v[k] for v in [task, reference, bundle, provider] if v.get(k) is not None
        ]
        if k == "pr" and spec.get("pr") is not None:
            values.append(spec["pr"])
        if k == "last_attempt" and spec.get("last_attempt") is not None:
            values.append(spec["last_attempt"])
        if values and any(type(v) != type(values[0]) or v != values[0] for v in values):
            if k == "last_attempt":
                horizon_mismatch()
            different(k)
        if values:
            scope[k] = values[0]
    if not all(
        k in scope for k in ("repository", "pr", "workflow", "run_id", "last_attempt")
    ):
        verify.missing(
            "EXPECTED_SCOPE_REQUIRED",
            "The folder lacks the selected repository, PR, workflow, run or attempt horizon.",
            "Supply these fields in request.json, or supply --pr when only the PR is missing.",
        )
    scope.setdefault("object", "github.issue_comment")
    scope.setdefault("operation", "create")
    horizon = scope["last_attempt"]
    confirm_horizon(horizon, provider.get("last_attempt"))
    for path in root.iterdir():
        match = re.fullmatch(r"(?:attempt-)?([1-9][0-9]*)", path.name)
        if path.is_dir() and match and int(match[1]) > horizon:
            horizon_mismatch()
    if any(
        type(a.get("number")) != int or a["number"] > horizon
        for a in bundle.get("attempts", [])
    ):
        horizon_mismatch()
    audit.update(
        mode="offline", scope=scope, attempt_scope="supplied", provider_as_of=None
    )
    dest = Path(spec["saved_comment"]) if spec.get("saved_comment") else None
    if manifest.is_file():
        paths = existing_sessions(root, bundle)
    else:
        paths = [
            (f["attempt"], prepare_evidence.source_path(root, f["path"]))
            for f in plan["files"]
            if f["role"] == "session" and f.get("path")
        ]
    if spec.get("task_handoff"):
        from producer_handoff import validate_handoff

        h = load(Path(spec["task_handoff"]))
        checked = validate_handoff(
            h,
            scope["repository"],
            scope["run_id"],
            horizon,
            scope["workflow"],
            h.get("workflow_sha"),
            h.get("reviewed_lock_sha256"),
        )
        if checked["pr"] != scope["pr"]:
            different("handoff PR")
        task = (
            {"tool_call_id": checked["original_tool_call_id"]}
            if checked.get("original_tool_call_id")
            else {"marker": checked["assignment"]["value"]}
        )
    chosen = select(spec, task, paths, scope["pr"], audit)
    if not manifest.is_file():
        inputs = scratch / "prepared"
        inputs.mkdir(mode=0o700)
        options = argparse.Namespace(
            **{
                k: chosen.get(k)
                for k in ["tool_call_id", "request_body_sha256", "marker"]
            },
            body_sha256=None,
            claim_scope="historical_snapshot",
        )
        # The saved destination is opened by the evaluator, only after it selects the receipt.
        original = dict(plan)
        original.pop("destination", None)
        prepare_evidence.prepare(options, original, root, inputs)
        manifest = inputs / "run-evidence.json"
        bundle = load(manifest)
        existing_sessions(inputs, bundle)
    if dest is None:
        named = (plan or {}).get("destination", {}).get("path")
        if named:
            dest = prepare_evidence.source_path(root, named)
        elif (root / "destination.json").is_file():
            dest = root / "destination.json"
    audit["producer_origin"] = (
        "SANITIZED_FIXTURE"
        if verify.digest(verify.read(manifest))
        == "c2befa772e3491a09b2dc3edaf27343147600f8ca4ce2d16208d815a8a1a3cd5"
        else "LOCAL_FILES"
    )
    return scope, chosen, manifest, dest, {}, None


def run_url(text):
    p = urlsplit(text)
    match = re.fullmatch(
        r"/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/actions/runs/([1-9][0-9]{0,18})/?", p.path
    )
    if (
        p.scheme != "https"
        or p.netloc != "github.com"
        or p.query
        or p.fragment
        or not match
        or any(v in (".", "..") for v in match[1].split("/"))
    ):
        verify.invalid("Use https://github.com/OWNER/REPO/actions/runs/ID.")
    return match[1], match[2]


def pr_for(run, repo, override):
    prs = {
        r["number"]
        for r in run.get("pull_requests", [])
        if verify.positive(r.get("number"))
        and r.get("base", {}).get("repo", {}).get("id")
        in (None, run["repository"].get("id"))
    }
    if not prs and run.get("event") in ("pull_request", "pull_request_target"):
        try:
            rows = downstream.api(
                f"repos/{repo}/commits/{run['head_sha']}/pulls?per_page=100"
            )
        except downstream.Unavailable:
            rows = []
        if len(rows) < 100:
            prs = {
                r["number"]
                for r in rows
                if r["base"]["repo"]["full_name"] == repo
                and r["head"]["sha"] == run["head_sha"]
            }
    if override is not None:
        if not verify.positive(override):
            verify.invalid("Select a positive PR number.")
        if prs and override not in prs:
            different("PR")
        return override
    return next(iter(prs)) if len(prs) == 1 else None


def online(spec, scratch, audit):
    repo, rid = run_url(spec["run_url"])
    endpoint = f"repos/{repo}/actions/runs/{rid}"
    run = downstream.api(endpoint)
    scope = {
        "repository": repo,
        "run_id": rid,
        "workflow": run["path"],
        "last_attempt": run["run_attempt"],
        "operation": "create",
        "object": "github.issue_comment",
    }
    if (
        run["repository"]["full_name"] != repo
        or str(run["id"]) != rid
        or not downstream.safe_scope(scope)
        or not verify.matches(r"[0-9a-f]{40}", run.get("head_sha"))
    ):
        verify.invalid(
            "The returned run identity or compiled workflow is outside the supported producer."
        )
    revision = run["head_sha"]
    import os

    in_job = (
        os.getenv("GITHUB_RUN_ID") == rid
        and os.getenv("GITHUB_REPOSITORY") == repo
        and os.getenv("GITHUB_WORKFLOW_REF", "").split("@")[0]
        == repo + "/" + scope["workflow"]
    )
    if in_job:
        revision = os.getenv("GITHUB_WORKFLOW_SHA") or revision
    if not verify.matches(r"[0-9a-f]{40}", revision):
        verify.invalid("Invalid workflow revision.")
    audit.update(
        mode="online",
        scope=scope,
        workflow_revision=revision,
        attempt_scope="github_reported",
        provider_as_of=None,
        producer_origin="GITHUB_ACTIONS_ACQUISITION",
    )
    confirm_horizon(scope["last_attempt"], spec.get("last_attempt"))
    lock = base64.b64decode(
        downstream.api(f"repos/{repo}/contents/{scope['workflow']}?ref={revision}")[
            "content"
        ]
    )
    digest = verify.digest(lock)
    compiler = downstream.pinned_create_compiler(lock, repo, scope["workflow"])
    if not compiler:
        verify.stop(
            "UNSUPPORTED",
            "CREATE_MODE_UNVERIFIED",
            "This compiled workflow is outside the reviewed create-only producers. Check the compiler, repository, workflow path and SHA-256 in the published compatibility note.",
        )
    audit["workflow_compiler"] = compiler
    known = downstream.registered_lock(repo, scope["workflow"], digest)
    if spec.get("reviewed_lock"):
        known = verify.digest(verify.read(Path(spec["reviewed_lock"]))) == digest
    if not known:
        verify.missing(
            "REVIEWED_LOCK_REQUIRED",
            "This run's compiled workflow has no matching independently reviewed lock.",
            "Review this run revision's create-only compiled workflow and supply its local file with --reviewed-lock.",
        )
    audit["reviewed_lock_sha256"] = digest
    pr = pr_for(run, repo, spec.get("pr"))
    handoff = None
    needs_assignment = not any(
        spec.get(k) for k in ("tool_call_id", "marker", "request_body_sha256")
    )
    if spec.get("task_handoff") or needs_assignment:
        from producer_handoff import load_handoff, validate_handoff

        handoff = (
            validate_handoff(
                load(Path(spec["task_handoff"])),
                repo,
                rid,
                scope["last_attempt"],
                scope["workflow"],
                revision,
                digest,
            )
            if spec.get("task_handoff")
            else load_handoff(
                repo, rid, scope["last_attempt"], scope["workflow"], revision, digest
            )
        )
    if handoff:
        if pr and pr != handoff["pr"]:
            different("handoff PR")
        pr = handoff["pr"]
    scope["pr"] = pr
    edges = {}
    audit["archive_observations"] = []
    preselect = (
        spec.get("list_requests")
        or not pr
        or bool(spec.get("marker"))
        or (needs_assignment and not (handoff and handoff.get("original_tool_call_id")))
    )

    def acquire(originals_only):
        return downstream.acquire(
            scope,
            scratch,
            digest,
            workflow_sha=revision,
            attempt_handoffs=edges,
            originals_only=originals_only,
            diagnostics=audit["archive_observations"],
            job_comment_id=os.getenv("JOB_COMMENT_ID") if in_job else None,
            terminal_state=os.getenv("SAFE_OUTPUTS_STATE") if in_job else None,
        )

    bundle = acquire(preselect)
    if bundle.get("last_attempt") is not None:
        confirm_horizon(scope["last_attempt"], bundle["last_attempt"])
    path = scratch / "run-evidence.json"
    put(path, bundle)
    paths = existing_sessions(scratch, bundle)
    if not pr:
        audit["eligible_originals"] = inventory(paths)
        verify.missing(
            "EXPECTED_PR_REQUIRED",
            "The run metadata and matching commit do not identify one target PR.",
            "Supply the independently assigned --pr NUMBER (and an original call ID or preassigned selector).",
        )
    chosen = {}
    if handoff:
        if handoff.get("original_tool_call_id"):
            chosen = {"tool_call_id": handoff["original_tool_call_id"]}
        else:
            chosen = {"marker": handoff["assignment"]["value"]}
    if needs_assignment and not chosen and bundle.get("unavailable"):
        error = bundle["unavailable"]
        raise downstream.Unavailable(error["unavailable"], endpoint)
    chosen = select(spec, chosen, paths, pr, audit)
    if preselect:
        first = {n: verify.digest(verify.read(p)) for n, p in paths}
        bundle = acquire(False)
        if bundle.get("last_attempt") is not None:
            confirm_horizon(scope["last_attempt"], bundle["last_attempt"])
        if first != {
            n: verify.digest(verify.read(p))
            for n, p in existing_sessions(scratch, bundle)
        }:
            different("original sessions between nomination and evaluation")
        put(path, bundle)

    def recheck():
        latest = downstream.api(endpoint)
        if (
            latest["repository"]["full_name"] != repo
            or str(latest["id"]) != rid
            or latest["path"] != scope["workflow"]
            or latest["head_sha"] != run["head_sha"]
        ):
            different("run identity")
        confirm_horizon(scope["last_attempt"], latest["run_attempt"])
        audit["provider_as_of"] = verify.utc()

    return scope, chosen, path, None, edges, recheck
