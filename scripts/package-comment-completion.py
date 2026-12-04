"""Package the reviewed reference and a frozen library of evaluator-generated examples."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

TAG = "gh-aw-comment-completion-v1.3.3"
NAME = "tracevity-comment-completion-v1.3.3"
SOURCE = "examples/gh-aw-comment-completion/"
REPO = Path(__file__).resolve().parents[1]
CASES = ("saved", "saved-current", "wrong", "fresh", "pending", "terminal-missing",
         "distinct-writes", "ambiguous", "unavailable", "hard-fault")
FILES = ("completion-report.v1.json", "completion-decision.v1.json", "invocation.v1.json",
         "detail.md", "note.txt", "checklist-action.json", "release-checklist.json")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--reports", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    rev = git("rev-parse", "--verify", args.revision + "^{commit}").decode().strip()
    if rev != args.revision:
        parser.error("--revision needs a full commit SHA")
    files, modes = {}, {}
    for row in git("ls-tree", "-rz", rev, "--", SOURCE).split(b"\x00"):
        if not row:
            continue
        metadata, filename = row.decode().split("\t")
        mode, kind, oid = metadata.split()
        if mode not in ("100644", "100755") or kind != "blob":
            raise ValueError("Bundle source must contain ordinary files")
        key = filename.removeprefix(SOURCE)
        files[key] = git("cat-file", "blob", oid)
        modes[key] = int(mode, 8)
    for case in CASES:
        folder = args.reports / case
        decision = json.loads((folder / "completion-decision.v1.json").read_bytes())
        raw = (folder / "completion-report.v1.json").read_bytes()
        if decision["report_sha256"] != digest(raw) or decision["evaluator_revision"]["sha256"] != digest(files["verify.py"]):
            raise ValueError(f"{case}: report or evaluator differs from decision")
        members = FILES
        if case == "hard-fault":
            action = json.loads((folder / "checklist-action.json").read_bytes())
            status = json.loads((folder / "artifact-status.json").read_bytes())
            if not (
                json.loads(raw)["exit_code"] == 0
                and decision["verifier_exit"] == decision["consumer_exit"] == action["exit"] == 70
                and action["state"] == "OPEN"
                and status["unavailable"] == ["detail.md"]
                and status["invocation_id"] == action["invocation_id"] == decision["invocation_id"]
                and not (folder / "detail.md").exists()
            ):
                raise ValueError("Fault sample must preserve the real processing exits and absent detail output")
            members = tuple(name for name in FILES if name != "detail.md") + ("artifact-status.json",)
        for name in members:
            files[f"reports/{case}/{name}"] = (folder / name).read_bytes()
        note = files[f"reports/{case}/note.txt"].decode()
        if not note.startswith(("Through attempt ", "For supplied evidence declared through attempt ",
                                "Across ", "With attempt scope unverified, ")):
            raise ValueError(f"{case}: note lacks a first-sentence attempt scope")
        # Keep the producer's artifact name fetchable as well as its plain-text reader link.
        files[f"reports/{case}/note.md"] = files[f"reports/{case}/note.txt"]
        for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", note):
            if not target.startswith("https://") and f"reports/{case}/{target}" not in files:
                raise ValueError(f"{case}: note links to absent artifact {target}")
        for name in decision["artifacts"].values():
            if case == "hard-fault" and name == "detail.md":
                continue
            if f"reports/{case}/{name}" not in files:
                raise ValueError(f"{case}: missing decision artifact {name}")
    template_key = "consumer/external-check-existing-comment.yml.in"
    workflow_key = "consumer/.github/workflows/check-existing-comment.yml"
    template = files[template_key]
    token = b"__TRACEVITY_DEMO_REVISION__"
    if template.count(token) != 2:
        raise ValueError("Pin both external jobs to the immutable release source")
    external_job = template.replace(token, rev.encode("ascii"))
    if external_job.count(b"repository: independent-product-lab/tracevity-github-effect-demo") != 2:
        raise ValueError("Each external job must select the trusted release repository")
    files[workflow_key] = external_job
    reader = json.loads(files["reader/evidence.json"])
    for case in ("saved", "wrong"):
        decision = json.loads(files[f"reports/{case}/completion-decision.v1.json"])
        if any(reader[case][key] != decision[key] for key in ("verdict","action","consumer_exit","verifier_exit")):
            raise ValueError("Reader disagrees with generated " + case + " verdict or actual exit")
    public_reader = json.loads(files["reader/evidence.v2.json"])
    if set(reader["artifacts"]) != set(public_reader["artifacts"]) or len(reader["artifacts"]) != 10:
        raise ValueError("Reader artifact inventory differs")
    for key, locator in public_reader["artifacts"].items():
        if (locator["public_url"] != reader["artifacts"][key] or
                not locator["public_url"].startswith("https://tracevity.com/downloads/comment-completion/") or
                digest(files[locator["bundle_path"]]) != locator["sha256"]):
            raise ValueError("Reader locator or offline evidence digest differs for " + key)
    mirror_revision = public_reader["github_fallback_url"].split("/blob/")[1].split("/")[0]
    for name in ("README.md", "evidence.txt"):
        if git("show", f"{mirror_revision}:{SOURCE}reader/{name}") != files["reader/" + name]:
            raise ValueError("Pinned GitHub mirror differs from " + name)
    for case in public_reader["cases"]:
        prefix = "reports/" + case["case"] + "/"
        report, invocation, policy, action = (
            json.loads(files[prefix + name]) for name in
            ("completion-report.v1.json", "invocation.v1.json", "completion-decision.v1.json", "checklist-action.json")
        )
        recorded = (report["verdict"], report["reasons"][0], invocation["verifier_exit"],
                    policy["consumer_exit"], action["exit"], action["action"], action["state"])
        if recorded != tuple(case[field] for field in
                            ("verdict", "reason", "verifier_exit", "consumer_exit", "checklist_exit", "action", "state")):
            raise ValueError("Reader matrix differs from the actual case " + case["case"])
    manifest = {
        "schema_version": "1", "example_tag": TAG, "source": rev,
        "gh_aw_compiler": "1.4.2", "profile": "gh-aw-1.4.2-add-comment",
        "additional_reviewed_producers": [{
            "compiler": "1.4.5", "repository": "github/gh-aw-firewall",
            "workflow": ".github/workflows/smoke-chroot.lock.yml",
            "lock_sha256": "72a4ab46772d06c568b2740f75ee62bac67ea0d8750d974e087b8578999f25b9",
        }],
        "python": "3.11+", "standalone_verifier_sha256": digest(files["verify.py"]),
        "report_schema": "completion-report.v1", "decision_schema": "completion-decision.v1",
        "cli_package": "0.5.14", "standalone_requires_cli_package": False, "inspector_gate_engine": "0.5.10",
        "original_fixture_revision": "6eda9e443362ad200f50163c03806eb648128360",
        "licenses": ["LICENSE", "LICENSE.gh-aw", "LICENSE.gh-aw-firewall"],
        "files": {name: digest(content) for name, content in sorted(files.items())},
    }
    args.out.mkdir(parents=True, exist_ok=False)
    files["manifest.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    archive = args.out / (NAME + ".zip")
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as output:
        for name, content in sorted(files.items()):
            entry = ZipInfo(NAME + "/" + name, (2026, 12, 2, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = modes.get(name, 0o100644) << 16
            output.writestr(entry, content, compress_type=ZIP_DEFLATED, compresslevel=9)
            if name in ("manifest.json", "contract.txt") or name.startswith(("reports/", "reader/")):
                dest = args.out / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content)
    (args.out / "check-existing-comment.yml").write_bytes(external_job)
    (args.out / "SHA256SUMS").write_text(f"{digest(archive.read_bytes())}  {archive.name}\n")
    print((args.out / "SHA256SUMS").read_text(), end="")


if __name__ == "__main__":
    main()
