"""Prepare original gh-aw artifacts and run the same read-only completion verifier."""

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from zipfile import BadZipFile, ZipFile

import verify

PROFILE = verify.PROFILE
SETUP = "d7852d91d5d1d13e7848771edab8bd1792a08651"
SMOKE_145_SETUP = "a83eaf07e756a15e65f669eb32d00787cf5a2569"
SMOKE_WORKFLOW = ("github/gh-aw-firewall", ".github/workflows/smoke-chroot.lock.yml")
GATEWAY = "ghcr.io/github/gh-aw-mcpg:v0.5.16@sha256:cd50cfae3acce5985985aee3964902c9358dcc809f1b68b8168cfe29b761b059"
FILES = {
    "agent": ("agent", "Upload agent artifacts", {"session": "agent-session.jsonl"}),
    "safe-outputs-items": (
        "safe_outputs",
        "Upload Safe Outputs Items",
        {
            "executions": "safe-output-executions.jsonl",
            "items": "safe-output-items.jsonl",
        },
    ),
}
MAX_ZIP = 64 * 1024 * 1024
MAX_MEMBER = 24 * 1024 * 1024


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def timestamp():
    return (
        datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    )


class Unavailable(Exception):
    def __init__(self, reason, endpoint):
        super().__init__(reason)
        self.reason = reason
        self.endpoint = endpoint


def api(path, *, binary=False):
    # GET only. gh handles the signed artifact redirect. Never include stderr or a
    # redirect URL in a report or a runner annotation.
    try:
        response = subprocess.run(
            ["gh", "api", "--hostname", "github.com", "--method", "GET", path],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise Unavailable("NETWORK_ERROR", path) from None
    if response.returncode:
        message = response.stderr.lower()
        reason = "DOWNLOAD_FAILED"
        if b"rate limit" in message or b"429" in message:
            reason = "RATE_LIMITED"
        elif b"401" in message:
            reason = "HTTP_401"
        elif b"403" in message:
            reason = "HTTP_403"
        elif b"404" in message:
            reason = "HTTP_404"
        elif b"410" in message or b"expired" in message:
            reason = "EXPIRED"
        raise Unavailable(reason, path)
    if binary:
        return response.stdout
    try:
        return json.loads(response.stdout)
    except (UnicodeError, ValueError):
        raise Unavailable("DOWNLOAD_FAILED", path) from None


def all_rows(endpoint, key):
    rows = []
    for page in range(1, 22):
        data = api(f"{endpoint}?per_page=100&page={page}")
        current = data[key]
        rows.extend(current)
        if len(rows) == data["total_count"]:
            return rows
        if len(current) < 100:
            break
    raise Unavailable("DOWNLOAD_FAILED", endpoint)


def unavailable(name, error):
    return {
        "source": name,
        "unavailable": error.reason,
        "observed_at": timestamp(),
        "endpoint": f"https://api.github.com/{error.endpoint}",
    }


def registered_lock(repository, workflow, digest):
    registry = json.loads(Path(__file__).with_name("reviewed-locks.json").read_bytes())
    return digest in registry.get(repository, {}).get(workflow, [])


def pinned_create_compiler(lock, repository=None, workflow=None):
    """Return the compiler for a supported producer without trusting its version alone."""
    try:
        return _match_create_compiler(lock, repository, workflow)
    except (UnicodeDecodeError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


def _match_create_compiler(lock, repository, workflow):
    lines = lock.decode().splitlines()
    metadata = json.loads(lines[0].removeprefix("# gh-aw-metadata: "))
    manifest = json.loads(lines[1].removeprefix("# gh-aw-manifest: "))
    compiler = metadata.get("compiler_version")
    if compiler == "v1.4.2":
        setup = SETUP
    elif (
        compiler == "v1.4.5"
        and (repository, workflow) == SMOKE_WORKFLOW
        and registered_lock(repository, workflow, sha256(lock))
    ):
        setup = SMOKE_145_SETUP
    else:
        return None
    if (
        metadata.get("engine_versions") != {"copilot": "1.0.101"}
        or not any(
            a["repo"] == "github/gh-aw-actions/setup" and a["sha"] == setup
            for a in manifest["actions"]
        )
        or not any(a.get("pinned_image") == GATEWAY for a in manifest["containers"])
    ):
        return None
    prefix = "          GH_AW_SAFE_OUTPUTS_HANDLER_CONFIG: "
    configs = [
        json.loads(json.loads(line[len(prefix) :]))
        for line in lines
        if line.startswith(prefix)
    ]
    if len(configs) != 1:
        return None
    cfg = configs[0].get("add_comment")
    # No mutation of existing records through replace-older or a status target.
    # The verifier also checks the particular request for update/reuse arguments.
    if (
        isinstance(cfg, dict)
        and set(cfg) <= {"max", "hide_older_comments", "target"}
        and cfg.get("target", "*") in {"*", "triggering"}
    ):
        return compiler
    return None


def pinned_create_profile(lock, repository=None, workflow=None):
    return pinned_create_compiler(lock, repository, workflow) is not None


def safe_scope(expect):
    return (
        isinstance(expect, dict)
        and re.fullmatch(
            r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", str(expect.get("repository", ""))
        )
        and all(piece not in (".", "..") for piece in expect["repository"].split("/"))
        and re.fullmatch(
            r"\.github/workflows/[A-Za-z0-9_.-]+\.lock\.ya?ml",
            str(expect.get("workflow", "")),
        )
        and re.fullmatch(r"[1-9][0-9]{0,19}", str(expect.get("run_id", "")))
        and type(expect.get("last_attempt")) is int
        and 1 <= expect["last_attempt"] <= 100
    )


def member_descriptors(
    root, number, artifact, jobs, artifacts, repo_path, run_id, diagnostics=None
):
    job_name, step_name, members = FILES[artifact]

    def record(status, artifact_id=None, member=None):
        if diagnostics is not None:
            diagnostics.append(
                {
                    "attempt": number,
                    "archive": artifact,
                    "archive_id": artifact_id,
                    "members": [member] if member else list(members.values()),
                    "status": status,
                }
            )

    jobs = [
        j
        for j in jobs
        if j["name"] == job_name
        and j.get("run_attempt") == number
        and str(j.get("run_id", run_id)) == str(run_id)
    ]
    if len(jobs) != 1:
        record("UPLOAD_JOB_ABSENT_OR_AMBIGUOUS")
        return {}
    uploads = [step for step in jobs[0]["steps"] if step["name"] == step_name]
    if len(uploads) != 1 or uploads[0].get("conclusion") != "success":
        record("UPLOAD_STEP_ABSENT_OR_INCOMPLETE")
        return {}
    start, end = uploads[0]["started_at"], uploads[0]["completed_at"]
    if not start or not end:
        record("UPLOAD_WINDOW_UNAVAILABLE")
        return {}
    matches = [
        a
        for a in artifacts
        if a["name"] == artifact
        and str(a["workflow_run"]["id"]) == str(run_id)
        and start <= a["created_at"] <= end
    ]
    if len(matches) != 1:
        record("ARCHIVE_ABSENT" if not matches else "ARCHIVE_ASSIGNMENT_AMBIGUOUS")
        # A name is not an attempt identifier. Do not borrow another attempt's ZIP.
        return {}
    item = matches[0]
    if type(item["id"]) is not int or item["id"] < 1:
        return {}
    endpoint = f"{repo_path}/actions/artifacts/{item['id']}/zip"
    try:
        if item["expired"]:
            raise Unavailable("EXPIRED", endpoint)
        if not 0 < item["size_in_bytes"] <= MAX_ZIP:
            raise Unavailable("DOWNLOAD_FAILED", endpoint)
        blob = api(endpoint, binary=True)
        if item.get("digest") != "sha256:" + sha256(blob):
            record("ARCHIVE_DIGEST_MISMATCH", item["id"])
            raise Unavailable("DOWNLOAD_FAILED", endpoint)
        if len(blob) > MAX_ZIP:
            raise Unavailable("DOWNLOAD_FAILED", endpoint)
        result = {}
        with ZipFile(io.BytesIO(blob)) as archive:
            for role, name in members.items():
                infos = [
                    entry for entry in archive.infolist() if entry.filename == name
                ]
                if not infos:
                    record("MEMBER_ABSENT", item["id"], name)
                    continue
                if len(infos) != 1 or infos[0].file_size > MAX_MEMBER:
                    raise Unavailable("DOWNLOAD_FAILED", endpoint)
                # No extractall, imports, eval or shell expansion of artifact bytes.
                data = archive.read(infos[0])
                relative = Path(str(number), artifact, name)
                target = root / relative
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                target.write_bytes(data)
                result[role] = {
                    "source": artifact,
                    "path": str(relative),
                    "sha256": sha256(data),
                    "artifact_id": item["id"],
                    "archive_sha256": sha256(blob),
                }
        return result
    except (BadZipFile, RuntimeError, NotImplementedError, OSError):
        error = Unavailable("DOWNLOAD_FAILED", endpoint)
    except Unavailable as exc:
        error = exc
    record(error.reason, item["id"])
    return {role: unavailable(artifact, error) for role in members}


def acquire(
    expect,
    root,
    trusted_digest,
    workflow_sha=None,
    job_comment_id=None,
    terminal_state=None,
    attempt_handoffs=None,
    *,
    originals_only=False,
    diagnostics=None,
):
    bundle = (
        {key: expect.get(key) for key in ("repository", "workflow", "run_id")}
        if isinstance(expect, dict)
        else {}
    )
    bundle.update(profile=PROFILE, attempts=[])
    if not safe_scope(expect):
        return bundle
    repo_path = "repos/" + expect["repository"]
    run_path = f"{repo_path}/actions/runs/{expect['run_id']}"
    try:
        run = api(run_path)
        bundle.update(
            repository=run["repository"]["full_name"],
            workflow=run["path"],
            run_id=str(run["id"]),
            last_attempt=run["run_attempt"],
        )
        if any(bundle[k] != expect[k] for k in ("repository", "workflow", "run_id")):
            return bundle
        ref = workflow_sha or run["head_sha"]
        if not re.fullmatch(r"[0-9a-f]{40}", ref):
            raise Unavailable("DOWNLOAD_FAILED", run_path)
        lock_path = f"{repo_path}/contents/{expect['workflow']}?ref={ref}"
        lock = base64.b64decode(api(lock_path)["content"])
        bundle["create_only"] = (
            pinned_create_profile(lock, expect["repository"], expect["workflow"])
            and sha256(lock) == trusted_digest
        )
        if not bundle["create_only"] or run["run_attempt"] != expect["last_attempt"]:
            return bundle
        artifacts = all_rows(run_path + "/artifacts", "artifacts")
        for number in range(1, expect["last_attempt"] + 1):
            try:
                jobs = all_rows(f"{run_path}/attempts/{number}/jobs", "jobs")
            except Unavailable as error:
                # An unreadable attempt cannot erase known conflicting effects in others.
                attempt = {"number": number, "state": "unknown"}
                for source, (_, _, members) in FILES.items():
                    attempt.update(
                        {role: unavailable(source, error) for role in members}
                    )
                bundle["attempts"].append(attempt)
                continue
            create = [
                j
                for j in jobs
                if j["name"] == "safe_outputs" and j.get("run_attempt") == number
            ]
            state = None
            if len(create) == 1:
                job = create[0]
                state = (
                    job["conclusion"] if job["status"] == "completed" else job["status"]
                )
            if number == expect["last_attempt"] and terminal_state:
                state = terminal_state
            if state not in {
                "queued",
                "in_progress",
                "success",
                "failure",
                "cancelled",
                "skipped",
                "timed_out",
            }:
                continue
            attempt = {"number": number, "state": state}
            if number == expect["last_attempt"] and job_comment_id:
                attempt["job_comment_id"] = int(job_comment_id)
            for name in ("agent",) if originals_only else FILES:
                attempt.update(
                    member_descriptors(
                        root,
                        number,
                        name,
                        jobs,
                        artifacts,
                        repo_path,
                        expect["run_id"],
                        **(
                            {"diagnostics": diagnostics}
                            if diagnostics is not None
                            else {}
                        ),
                    )
                )
            if number > 1 and "session" not in attempt and attempt_handoffs is not None:
                try:
                    edge = verify.read_attempt_handoff(
                        expect, number, jobs, bundle["attempts"], lock, api
                    )
                except Unavailable as error:
                    attempt["session"] = unavailable("agent", error)
                else:
                    if edge is not None:
                        attempt_handoffs[number] = edge
            bundle["attempts"].append(attempt)
    except Unavailable as error:
        bundle["unavailable"] = unavailable("workflow", error)
    except (KeyError, ValueError, TypeError, IndexError):
        bundle["unavailable"] = unavailable(
            "workflow", Unavailable("DOWNLOAD_FAILED", run_path)
        )
    return bundle


def workflow_scope():
    """Return independently supplied Actions context. Never infer the PR from receipts."""
    repo = os.getenv("GITHUB_REPOSITORY", "")
    ref = os.getenv("GITHUB_WORKFLOW_REF", "")
    pr = os.getenv("EXPECTED_PR", "")
    if not pr:
        verify.missing(
            "EXPECTED_PR_REQUIRED",
            "The trusted task did not supply the target PR.",
            "Map the triggering PR or the maintainer's PR input to EXPECTED_PR.",
        )
    if not re.fullmatch(r"[1-9][0-9]{0,18}", pr):
        verify.invalid("EXPECTED_PR must be a positive decimal pull request number.")
    attempt = os.getenv("GITHUB_RUN_ATTEMPT", "")
    if (
        not re.fullmatch(r"[1-9][0-9]{0,2}", attempt)
        or not ref.startswith(repo + "/")
        or "@" not in ref
    ):
        verify.invalid(
            "Supply the native repository, workflow ref, run ID and attempt context."
        )
    scope = {
        "repository": repo,
        "pr": int(pr),
        "workflow": ref[len(repo) + 1 :].split("@", 1)[0],
        "run_id": os.getenv("GITHUB_RUN_ID", ""),
        "last_attempt": int(attempt),
        "operation": "create",
        "object": "github.issue_comment",
    }
    if not safe_scope(scope) or not verify.positive(scope["pr"]):
        verify.invalid(
            "The trusted runner scope is malformed or outside the supported bounds."
        )
    return scope


def validate_selection(report, expected):
    if (
        isinstance(expected, dict)
        and expected.get("tool_call_id")
        and expected.get("request_body_sha256")
    ):
        verify.stop(
            "AMBIGUOUS",
            "AMBIGUOUS_REQUEST_SELECTOR",
            "The trusted expectation supplied two original request selectors.",
            [
                "Supply exactly one original tool-call ID or predeclared request-body SHA-256."
            ],
        )
    if (
        isinstance(expected, dict)
        and not expected.get("tool_call_id")
        and not expected.get("request_body_sha256")
    ):
        verify.missing(
            "ORIGINAL_SELECTOR_REQUIRED",
            "The trusted task did not identify its original request.",
            "Supply the original tool-call ID or the digest of a body known before execution.",
        )
    verify.expectation(report, expected)


def workflow_task(report):
    scope = workflow_scope()
    raw = os.getenv("TRUSTED_EXPECTATION_JSON", "")
    if not raw:
        selection = os.getenv("SELECTION_STATUS", "")
        if selection == "AMBIGUOUS":
            verify.stop(
                "AMBIGUOUS",
                "ORIGINAL_REQUEST_AMBIGUOUS",
                "Several original request records matched the trusted task marker.",
                [
                    "Nominate one original call ID using the trusted producer's request record."
                ],
            )
        if selection == "INVALID":
            verify.invalid(
                "The trusted request selector or its original request row was malformed. Check the producer handoff."
            )
        if selection == "UNAVAILABLE":
            verify.stop(
                "ACQUISITION_UNAVAILABLE",
                "ORIGINAL_SESSION_UNAVAILABLE",
                "The trusted producer could not read the original request session.",
                [
                    "Obtain that run and attempt's agent session or use its trusted call-ID handoff."
                ],
            )
        verify.missing(
            "TRUSTED_EXPECTATION_REQUIRED",
            "No run-scoped original request was nominated.",
            "Supply TRUSTED_EXPECTATION_JSON from a reviewed producer job for this run.",
        )
    if len(raw.encode()) > 16384:
        verify.invalid("The trusted expectation exceeds 16 KiB.")
    expected = verify.decode(raw)
    if not isinstance(expected, dict):
        verify.invalid("The trusted expectation must be a JSON object.")
    if any(name not in expected for name in scope):
        verify.invalid(
            "The trusted expectation must identify the repository, PR, operation, workflow, run and attempt horizon."
        )
    if any(
        type(expected[k]) is not type(v) or expected[k] != v for k, v in scope.items()
    ):
        verify.stop(
            "CONTRADICTORY",
            "STALE_OR_MISMATCHED_EXPECTATION",
            "The expectation does not belong to this task, PR, workflow, run and attempt horizon.",
            [
                "Obtain a new expectation from the trusted producer for the current task."
            ],
        )
    validate_selection(report, expected)
    return expected


def authenticated_comment(endpoint):
    # Use gh's same hostname, credential lookup and authorization for artifacts and destination.
    if not re.fullmatch(
        r"https://api\.github\.com/repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/comments/[1-9][0-9]*",
        endpoint,
    ):
        verify.invalid("Unsupported provider endpoint.")
    try:
        data = api(endpoint.removeprefix("https://api.github.com/"), binary=True)
    except Unavailable as error:
        if error.reason in ("HTTP_401", "HTTP_403", "HTTP_404", "RATE_LIMITED"):
            status = {
                "HTTP_401": 401,
                "HTTP_403": 403,
                "HTTP_404": 404,
                "RATE_LIMITED": 429,
            }[error.reason]
            raise HTTPError(
                endpoint, status, "GitHub GET unavailable", {}, None
            ) from None
        raise URLError("GitHub CLI GET unavailable") from None
    if len(data) > 2 * 1024 * 1024:
        verify.invalid("The GitHub comment response exceeds its byte limit.")
    return data


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        verify.invalid(
            "Supply one expectation mode, one acquisition mode, and report and summary paths. See --help."
        )


def main(argv=None):
    values = sys.argv[1:] if argv is None else argv
    parser = Arguments(description=__doc__)
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument(
        "--workflow-task",
        action="store_true",
        help="Read the trusted producer's scoped expectation from TRUSTED_EXPECTATION_JSON",
    )
    task.add_argument(
        "--expect",
        type=Path,
        help="Expected repository, PR, run, operation and original call",
    )
    parser.add_argument(
        "--trusted-lock-sha256", help="Digest of the maintainer-reviewed producer lock"
    )
    acquisition = parser.add_mutually_exclusive_group(required=True)
    acquisition.add_argument("--github-read", action="store_true")
    acquisition.add_argument("--from-file", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--binding-out",
        type=Path,
        help="Write the digest of the exact bytes passed to the evaluator",
    )
    parser.add_argument("--summary", type=Path, required=True)
    # Even invalid arguments can carry a usable pair of output paths.
    outputs = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    outputs.add_argument("--out", type=Path, nargs="?")
    outputs.add_argument("--summary", type=Path, nargs="?")
    dst, _ = outputs.parse_known_args(values)
    report = verify.new_report()
    try:
        args = parser.parse_args(values)
        if args.binding_out and args.binding_out.exists():
            verify.invalid("Use a new expectation binding path.")
        if args.out.resolve() == args.summary.resolve():
            dst.summary = None
            verify.invalid("Use distinct JSON report and Markdown summary paths.")
        for file in (args.expect, args.from_file):
            if file and file.resolve() in (args.out.resolve(), args.summary.resolve()):
                dst.out = dst.summary = None
                verify.invalid(
                    "Use report destinations distinct from your original input files."
                )
        for dest in (args.out, args.summary):
            with dest.open("a", encoding="utf-8"):
                pass
        if args.workflow_task:
            if args.trusted_lock_sha256:
                verify.invalid(
                    "--workflow-task selects the lock from the maintainer-reviewed checkout."
                )
            expect = workflow_task(report)
            lock_file = Path(expect["workflow"])
            if not lock_file.is_file():
                verify.missing(
                    "TRUSTED_LOCK_MISSING",
                    "The reviewed checkout lacks the selected producer lock.",
                    "Vendor the reviewed lock at its workflow path.",
                )
            trusted_digest = sha256(lock_file.read_bytes())
        else:
            if not re.fullmatch(r"[a-f0-9]{64}", args.trusted_lock_sha256 or ""):
                verify.invalid("--expect requires a reviewed --trusted-lock-sha256.")
            trusted_digest = args.trusted_lock_sha256
            if not args.expect.is_file():
                verify.missing(
                    "TRUSTED_EXPECTATION_REQUIRED",
                    "The local expectation file is unavailable.",
                    "Supply a readable run-scoped expectation from the trusted task.",
                )
            expect = verify.decode(verify.read(args.expect))
            validate_selection(report, expect)
            if not safe_scope(expect):
                verify.invalid(
                    "Select a supported compiled producer workflow and complete run scope."
                )
        with tempfile.TemporaryDirectory(prefix="gh-aw-verification-") as tmp:
            root = Path(tmp)
            attempt_handoffs = {}
            bundle = acquire(
                expect,
                root,
                trusted_digest,
                attempt_handoffs=attempt_handoffs,
                workflow_sha=os.getenv("GITHUB_WORKFLOW_SHA")
                if args.workflow_task
                else None,
                job_comment_id=os.getenv("JOB_COMMENT_ID")
                if args.workflow_task
                else None,
                terminal_state=os.getenv("SAFE_OUTPUTS_STATE")
                if args.workflow_task
                else None,
            )
            # Use exactly the expectation that was validated, even if a caller replaces the source file.
            expected = root / "expected.json"
            serialized = json.dumps(expect).encode("utf-8")
            expected.write_bytes(serialized)
            if args.binding_out:
                with args.binding_out.open("x", encoding="utf-8") as receipt:
                    json.dump(
                        {
                            "schema_version": "1",
                            "expectation_sha256": sha256(serialized),
                        },
                        receipt,
                    )
            (root / "bundle.json").write_text(json.dumps(bundle))
            command = [
                "--profile",
                PROFILE,
                "--expect",
                str(expected),
                "--bundle",
                str(root / "bundle.json"),
                "--out",
                str(args.out),
                "--summary",
                str(args.summary),
            ]
            mode = (
                ["--github-read"]
                if args.github_read
                else ["--from-file", str(args.from_file)]
            )
            return verify.main(
                command + mode,
                github_reader=authenticated_comment,
                attempt_handoffs=attempt_handoffs,
            )
    except verify.Decision as decision:
        verify.fail_report(report, decision)
    except OSError:
        verify.fail_report(
            report,
            verify.Decision(
                "INTERNAL_ERROR",
                "LOCAL_IO_FAILED",
                "Cannot confirm. A required local input or report destination could not be opened.",
                [
                    "Check the local input and output paths, then repeat only the verification."
                ],
            ),
        )
    return verify.write_report(report, dst.out, dst.summary)


if __name__ == "__main__":
    sys.exit(main())
