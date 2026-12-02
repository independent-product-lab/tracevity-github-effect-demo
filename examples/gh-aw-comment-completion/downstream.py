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
from zipfile import BadZipFile, ZipFile

import verify

PROFILE = verify.PROFILE
SETUP = "d7852d91d5d1d13e7848771edab8bd1792a08651"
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


def pinned_create_profile(lock):
    """Accept only the reviewed compiler, engine, handlers and add-comment modes."""
    lines = lock.decode().splitlines()
    metadata = json.loads(lines[0].removeprefix("# gh-aw-metadata: "))
    manifest = json.loads(lines[1].removeprefix("# gh-aw-manifest: "))
    if (
        metadata.get("compiler_version") != "v1.4.2"
        or metadata.get("engine_versions") != {"copilot": "1.0.101"}
        or not any(
            a["repo"] == "github/gh-aw-actions/setup" and a["sha"] == SETUP
            for a in manifest["actions"]
        )
        or not any(a.get("pinned_image") == GATEWAY for a in manifest["containers"])
    ):
        return False
    prefix = "          GH_AW_SAFE_OUTPUTS_HANDLER_CONFIG: "
    configs = [
        json.loads(json.loads(line[len(prefix) :]))
        for line in lines
        if line.startswith(prefix)
    ]
    if len(configs) != 1:
        return False
    cfg = configs[0].get("add_comment")
    # No mutation of existing records through replace-older or a status target.
    # The verifier also checks the particular request for update/reuse arguments.
    return (
        isinstance(cfg, dict)
        and set(cfg) <= {"max", "hide_older_comments", "target"}
        and cfg.get("target", "*") in {"*", "triggering"}
    )


def safe_scope(expect):
    return (
        isinstance(expect, dict)
        and re.fullmatch(
            r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", str(expect.get("repository", ""))
        )
        and all(piece not in (".", "..") for piece in expect["repository"].split("/"))
        and re.fullmatch(
            r"\.github/workflows/[A-Za-z0-9_-]+\.lock\.ya?ml",
            str(expect.get("workflow", "")),
        )
        and re.fullmatch(r"[1-9][0-9]{0,19}", str(expect.get("run_id", "")))
        and type(expect.get("last_attempt")) is int
        and 1 <= expect["last_attempt"] <= 100
    )


def member_descriptors(root, number, artifact, jobs, artifacts, repo_path, run_id):
    job_name, step_name, members = FILES[artifact]
    jobs = [j for j in jobs if j["name"] == job_name and j.get("run_attempt") == number]
    if len(jobs) != 1:
        return {}
    uploads = [step for step in jobs[0]["steps"] if step["name"] == step_name]
    if len(uploads) != 1 or uploads[0].get("conclusion") != "success":
        return {}
    start, end = uploads[0]["started_at"], uploads[0]["completed_at"]
    if not start or not end:
        return {}
    matches = [
        a
        for a in artifacts
        if a["name"] == artifact
        and str(a["workflow_run"]["id"]) == str(run_id)
        and start <= a["created_at"] <= end
    ]
    if len(matches) != 1:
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
        if len(blob) > MAX_ZIP or item.get("digest") != "sha256:" + sha256(blob):
            raise Unavailable("DOWNLOAD_FAILED", endpoint)
        result = {}
        with ZipFile(io.BytesIO(blob)) as archive:
            for role, name in members.items():
                infos = [
                    entry for entry in archive.infolist() if entry.filename == name
                ]
                if not infos:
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
    return {role: unavailable(artifact, error) for role in members}


def acquire(
    expect,
    root,
    trusted_digest,
    workflow_sha=None,
    job_comment_id=None,
    terminal_state=None,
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
            pinned_create_profile(lock) and sha256(lock) == trusted_digest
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
            for name in FILES:
                attempt.update(
                    member_descriptors(
                        root, number, name, jobs, artifacts, repo_path, expect["run_id"]
                    )
                )
            bundle["attempts"].append(attempt)
    except Unavailable as error:
        bundle["unavailable"] = unavailable("workflow", error)
    except (KeyError, ValueError, TypeError, IndexError):
        bundle["unavailable"] = unavailable(
            "workflow", Unavailable("DOWNLOAD_FAILED", run_path)
        )
    return bundle


def workflow_task():
    repo = os.environ["GITHUB_REPOSITORY"]
    run = os.environ["GITHUB_RUN_ID"]
    pr = int(os.environ["EXPECTED_PR"])
    workflow = (
        os.environ["GITHUB_WORKFLOW_REF"].removeprefix(repo + "/").split("@", 1)[0]
    )
    return {
        "repository": repo,
        "run_id": run,
        "pr": pr,
        "workflow": workflow,
        "operation": "create",
        "object": "github.issue_comment",
        "tool_call_id": None,
        "request_body_sha256": sha256(
            f"Receipt check for run {run} on PR #{pr}.".encode()
        ),
        "last_attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
        "claim_scope": "fresh_destination",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument(
        "--workflow-task",
        action="store_true",
        help="Use the sample producer's independent task",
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
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="gh-aw-verification-") as tmp:
        root = Path(tmp)
        if args.workflow_task:
            expect = workflow_task()
            trusted_digest = None
            if safe_scope(expect):
                lock_file = Path(expect["workflow"])
                if lock_file.is_file():
                    trusted_digest = sha256(lock_file.read_bytes())
        else:
            if not re.fullmatch(r"[a-f0-9]{64}", args.trusted_lock_sha256 or ""):
                parser.error("--expect requires the reviewed --trusted-lock-sha256")
            trusted_digest = args.trusted_lock_sha256
            try:
                expect = json.loads(args.expect.read_bytes())
            except (OSError, ValueError):
                # The verifier renders the specific missing/invalid input and its exit.
                expect = {}
        if args.workflow_task and safe_scope(expect) and trusted_digest is None:
            bundle = {key: expect[key] for key in ("repository", "workflow", "run_id")}
            bundle.update(
                profile=PROFILE,
                attempts=[],
                unavailable={
                    "source": "workflow",
                    "unavailable": "DOWNLOAD_FAILED",
                    "observed_at": timestamp(),
                },
            )
        else:
            bundle = acquire(
                expect,
                root,
                trusted_digest,
                workflow_sha=os.environ.get("GITHUB_WORKFLOW_SHA")
                if args.workflow_task
                else None,
                job_comment_id=os.environ.get("JOB_COMMENT_ID")
                if args.workflow_task
                else None,
                terminal_state=os.environ.get("SAFE_OUTPUTS_STATE")
                if args.workflow_task
                else None,
            )
        expected = args.expect or root / "expected.json"
        if args.workflow_task:
            expected.write_text(json.dumps(expect))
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
        return verify.main(command + mode)


if __name__ == "__main__":
    sys.exit(main())
