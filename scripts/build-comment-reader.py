"""Render the public reader from the released report library, its manifest and the archived GET."""

import argparse
import hashlib
import json
from pathlib import Path
import re

TAG = "gh-aw-comment-completion-v1.3.2"
BASE = "https://tracevity.com/downloads/comment-completion/v1.3.2/"
CANONICAL = "https://tracevity.com/verify-comment/#reports"
REPO = "independent-product-lab/tracevity-github-effect-demo"
MIRROR_PATH = "examples/gh-aw-comment-completion/reader/"
LIBRARY_MANIFEST_SHA256 = "38b316f40e5872ff31b851b3f4ad84cd787a995fb8ff39b95b0482f92040a822"

ARTIFACT_LABELS = {
    "saved_report": ("Saved result", "Saved completion report"),
    "saved_decision": ("Saved result", "Historical policy decision"),
    "wrong_report": ("Wrong comment", "Different comment report"),
    "wrong_decision": ("Wrong comment", "Different comment decision"),
    "archived_report": ("Archival observation", "Timestamped GitHub observation"),
    "archived_decision": ("Archival observation", "Decision at the observation time"),
    "terminal_missing_note": ("Failure records", "Missing terminal receipt note"),
    "fault_note": ("Failure records", "Verifier fault note"),
    "fault_decision": ("Failure records", "Verifier fault decision"),
    "fault_artifact_status": ("Failure records", "Artifacts present after the fault"),
}
MEANINGS = {
    "saved": "The selected request matches the saved comment.",
    "wrong": "A different real comment was supplied on the same PR.",
    "pending": "The producer acknowledged the request and is still running.",
    "terminal-missing": "The producer finished with incomplete receipts.",
    "distinct-writes": "The request has receipts for multiple distinct comments.",
    "ambiguous": "More than one original request fits the selection.",
    "unavailable": "GitHub denied access to the producer evidence.",
    "hard-fault": "The verifier wrote a positive report and subsequently exited 70.",
    "saved-current": "The historical record leaves a current-visibility requirement open.",
    "fresh": "GitHub showed the exact comment at the time of this read.",
}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def rows(records):
    cases = []
    for case, meaning in MEANINGS.items():
        folder = f"reports/{case}/"
        report_raw = records[folder + "completion-report.v1.json"]
        report = json.loads(report_raw)
        policy, invocation, receipt, state = (
            json.loads(records[folder + name]) for name in (
                "completion-decision.v1.json", "invocation.v1.json",
                "checklist-action.json", "release-checklist.json",
            )
        )
        if not (
            digest(report_raw) == policy["report_sha256"] == invocation["report_sha256"]
            and receipt["invocation_id"] == invocation["invocation_id"] == policy["invocation_id"] == state["invocation_id"]
            and invocation["verifier_exit"] == policy["verifier_exit"]
            and state["state"] == receipt["state"] and state["action"] == receipt["action"]
            and receipt["state_sha256"] == digest(records[folder + "release-checklist.json"])
        ):
            raise ValueError(f"Inconsistent report, decision or witnessed checklist for {case}")
        cases.append(dict(case=case, meaning=meaning, verdict=report["verdict"], reason=report["reasons"][0],
                          written_report_exit=report["exit_code"], verifier_exit=invocation["verifier_exit"],
                          consumer_exit=policy["consumer_exit"], checklist_exit=receipt["exit"],
                          action=receipt["action"], state=receipt["state"], decision_reason=policy["decision_reason"]))
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", required=True, type=Path, help="Extracted official v1.3.1 ZIP")
    parser.add_argument("--archive", required=True, type=Path, help="Archived v1.2.0 report and decision directory")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--mirror-revision", help="Immutable Git commit containing this generated README and text")
    args = parser.parse_args()
    if args.mirror_revision and not re.fullmatch("[0-9a-f]{40}", args.mirror_revision):
        parser.error("--mirror-revision must be a full commit SHA")
    manifest = (args.library / "manifest.json").read_bytes()
    if digest(manifest) != LIBRARY_MANIFEST_SHA256:
        parser.error("Expected the frozen v1.3.1 release manifest")
    records = {}
    for key, expected in json.loads(manifest)["files"].items():
        raw = (args.library / key).read_bytes()
        if digest(raw) != expected:
            parser.error("Digest mismatch for " + key)
        records[key] = raw
    old = json.loads(records["reader/evidence.json"])
    artifact_meta = {}
    archived = {}
    for key, (group, label) in ARTIFACT_LABELS.items():
        value = old["artifacts"][key]
        if key.startswith("archived_"):
            name = value.rsplit("/", 1)[1]
            data = (args.archive / name).read_bytes()
            path = "reader/archive/" + name
            archived[name] = data
            url = value
        else:
            path = value
            data = records[path]
            url = BASE + path
        artifact_meta[key] = dict(label=label, group=group, public_url=url, bundle_path=path,
                                  media_type="application/json" if path.endswith(".json") else "text/plain",
                                  sha256=digest(data))
    archive_raw = archived["completion-report.v1.json"]
    # These are dated, released artifact bytes. A later successful GET cannot replace them.
    if (digest(archive_raw) != "6345f7d88a880a0458a0ee733e5ae95fce5687cad0a513992f17bb15bc80443a" or
            digest(archived["completion-decision.v1.json"]) != "40af4a9efb90fabf5ddc068897f44eeaca001dc935ede64e8475c59287c32a9f" or
            json.loads(archived["completion-decision.v1.json"])["report_sha256"] != digest(archive_raw)):
        parser.error("Archival report and decision differ from the released observation")
    archive = json.loads(archive_raw)
    observed = archive["provenance"]["destination"]["observed_at"]
    cases = rows(records)
    task, chain = old["task"], old["chain"]
    repo, pr, attempt = task["repository"], task["pr"], task["last_attempt"]
    cid, other = chain["item_comment_id"], chain["other_comment_id"]
    if not (observed == old["as_of"] and archive["request"]["tool_call_id"] == task["tool_call_id"]
            and archive["candidates"]["destination_ids"] == [cid] and chain["execution_comment_id"] == cid
            and archive["request"]["output_id"] == chain["acknowledgement_output_id"]):
        parser.error("Original request, destination and archival record differ")
    claim = (f"Through attempt {attempt} in the supplied evidence for {repo} PR #{pr}, "
             f"the selected request links to result comment {cid}. GitHub returned it at {observed}. "
             f"Status comment {other} is a different comment on the same PR. "
             "Current visibility requires a fresh exact-ID read. The full body was not compared "
             "with independently expected content, and the posted report’s substantive claims were not evaluated.")
    chain_lines = [
        f"The sanitized original request {task['tool_call_id']} called safeoutputs-add_comment with the text “{task['projected_request_body']}”",
        f"The queue acknowledged output_id {chain['acknowledgement_output_id']}. The execution receipt names comment {chain['execution_comment_id']}. The item receipt names the same comment on PR #{pr}.",
        f"The saved observation yields {old['saved']['verdict']} / {old['saved']['reason']}, exits 0/0/0, and an ADVANCED historical checklist. The other comment yields {old['wrong']['verdict']} / {old['wrong']['reason']}, exits 2/2/2, and an OPEN checklist.",
        "The producer receipts are sanitized projections. Their hashes identify the supplied bytes.",
    ]
    endpoint = archive["provenance"]["destination"]["endpoint"]
    instructions = [f"For a fresh read, request GET {endpoint}.",
                    f"With authenticated GitHub CLI, run `gh api --method GET repos/{repo}/issues/comments/{cid}`.",
                    f"With a GitHub connector, request that exact issue-comment ID in {repo}. Record the returned PR, permalink and observation time."]
    linked = claim.replace(f"result comment {cid}", f"[result comment {cid}]({chain['permalink']})").replace(
        f"Status comment {other}", f"[Status comment {other}]({chain['other_permalink']})")
    text_lines = [claim, f"Result permalink: {chain['permalink']}\nStatus permalink: {chain['other_permalink']}",
                  *chain_lines, *instructions]
    md = ["# Did the selected request post the result comment?", linked, "## Original request and receipts",
          *chain_lines, "## Check current visibility", *instructions, "## Evidence files"]
    for group in dict.fromkeys(a["group"] for a in artifact_meta.values()):
        md.extend([f"### {group}", "\n".join(f"- [{a['label']}]({a['public_url']})" for a in artifact_meta.values() if a["group"] == group)])
    args.out.mkdir(exist_ok=True, parents=True)
    (args.out / "README.md").write_text("\n\n".join(md) + "\n")
    text_lines.append("\n".join(a["label"] + ": " + a["public_url"] for a in artifact_meta.values()))
    (args.out / "evidence.txt").write_text("\n\n".join(text_lines) + "\n")
    if args.mirror_revision:
        legacy = {**old, "source": {**old["source"], "example": TAG}, "artifacts": {k:a["public_url"] for k,a in artifact_meta.items()}}
        obj = {**legacy, "schema_version":"tracevity-comment-reader.v2", "finding":claim, "cases":cases,
               "artifacts":artifact_meta, "canonical_reader_url":CANONICAL,
               "github_fallback_url":f"https://github.com/{REPO}/blob/{args.mirror_revision}/{MIRROR_PATH}README.md",
               "github_raw_url":f"https://raw.githubusercontent.com/{REPO}/{args.mirror_revision}/{MIRROR_PATH}evidence.txt"}
        (args.out / "evidence.json").write_bytes(json_bytes(legacy))
        (args.out / "evidence.v2.json").write_bytes(json_bytes(obj))
        (args.out / "archive").mkdir(exist_ok=True)
        for name, raw in archived.items():
            (args.out / "archive" / name).write_bytes(raw)


if __name__ == "__main__":
    main()
