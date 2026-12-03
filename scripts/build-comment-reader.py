"""Build the compact public reader from saved, substituted, and archived evaluator records."""

import argparse
import json
from pathlib import Path


def read(path):
    return json.loads(path.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("saved", "wrong", "terminal", "fault", "archived", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()

    def row(d):
        report = read(d / "decision/completion-report.v1.json")
        action = read(d / "checklist-action.json")
        result = read(d / "result.json")
        policy = read(d / "decision/completion-decision.v1.json")
        assert (
            action["invocation_id"]
            == policy["invocation_id"]
            == result["invocation_id"]
        )
        assert action["exit"] == result["checklist_exit"] == policy["consumer_exit"]
        return report, {
            "verdict": report["verdict"],
            "reason": report["reasons"][0],
            "verifier_exit": result["verifier_exit"],
            "consumer_exit": result["consumer_exit"],
            "checklist_exit": result["checklist_exit"],
            "state": action["state"],
            "action": action["action"],
        }

    positive, saved = row(args.saved)
    other, wrong = row(args.wrong)
    terminal = (args.terminal / "note.txt").read_text()
    fault_report, fault = row(args.fault)
    fault_first = (args.fault / "note.txt").read_text().splitlines()[0]
    assert "safe-outputs-items/safe-output-items.jsonl" in terminal
    assert fault_report["exit_code"] == 0 and fault["verifier_exit"] == fault["consumer_exit"] == fault["checklist_exit"] == 70
    assert fault["state"] == "OPEN" and fault_first.startswith("With attempt scope unverified, ")
    archive = read(args.archived)
    expectation = positive["expected"]
    (cid,) = positive["candidates"]["comment_ids"]
    (wrong_id,) = other["candidates"]["destination_ids"]
    assert positive["request"] == other["request"] == archive["request"]
    assert (
        (saved["state"], wrong["reason"]) == ("ADVANCED", "WRONG_COMMENT")
        and cid in archive["candidates"]["comment_ids"]
        and cid != wrong_id
    )
    observation = archive["provenance"]["destination"]
    assert (
        observation["kind"] == "PROVIDER_ACQUIRED" and observation["http_status"] == 200
    )
    repo = expectation["repository"]
    pr = expectation["pr"]
    base = f"https://github.com/{repo}/pull/{pr}#issuecomment-"
    fixture = Path(__file__).resolve().parents[1] / "examples/gh-aw-comment-completion/fixtures/agent-session.jsonl"
    records = [json.loads(line) for line in fixture.read_text().splitlines()]
    (original,) = [
        event["data"]
        for event in records
        if event["type"] == "tool.execution_start"
        and event["data"].get("toolName") == "safeoutputs-add_comment"
        and event["data"].get("toolCallId") == positive["request"]["tool_call_id"]
    ]
    assert str(original["arguments"]["item_number"]) == str(pr)
    task = {
        "repository": repo,
        "pr": pr,
        "run_id": expectation["run_id"],
        "workflow": expectation["workflow"],
        "last_attempt": expectation["last_attempt"],
        "projected_request_body": original["arguments"]["body"],
        "tool_call_id": positive["request"]["tool_call_id"],
        "operation": "create",
        "object": "github.issue_comment",
    }
    chain = {
        "acknowledgement_output_id": positive["request"]["output_id"],
        "execution_comment_id": cid,
        "item_comment_id": cid,
        "permalink": base + str(cid),
        "other_comment_id": wrong_id,
        "other_permalink": base + str(wrong_id),
    }
    limits = [
        "The producer session and receipt projections are sanitized. Their hashes apply to the supplied fixture bytes.",
        "The full destination body was not compared with an independently expected body. The comment's substantive claims were not evaluated.",
        "The archived GET establishes visibility at its timestamp. Current visibility and later attempts require a new read.",
    ]
    artifacts = {
        key: (path if path.startswith("https://") else "reports/" + path)
        for key, path in {
            "saved_report": "saved/completion-report.v1.json",
            "saved_decision": "saved/completion-decision.v1.json",
            "wrong_report": "wrong/completion-report.v1.json",
            "wrong_decision": "wrong/completion-decision.v1.json",
            "terminal_missing_note": "terminal-missing/note.txt",
            "fault_note": "hard-fault/note.txt",
            "fault_decision": "hard-fault/completion-decision.v1.json",
            "fault_artifact_status": "hard-fault/artifact-status.json",
            "archived_report": "https://tracevity.com/downloads/comment-completion/v1.2.0/reports/fresh/completion-report.v1.json",
            "archived_decision": "https://tracevity.com/downloads/comment-completion/v1.2.0/reports/fresh/completion-decision.v1.json",
        }.items()
    }
    obj = {
        "schema_version": "tracevity-comment-reader.v1",
        "as_of": observation["observed_at"],
        "source": {
            "example": "gh-aw-comment-completion-v1.3.1",
            "archived_example": "gh-aw-comment-completion-v1.2.0",
            "archived_destination_sha256": observation["sha256"],
            "github_api": observation["endpoint"],
            "producer": "gh-aw 1.4.2",
        },
        "task": task,
        "chain": chain,
        "saved": saved,
        "wrong": wrong,
        "fault": {**fault, "first_sentence": fault_first, "written_report_exit": fault_report["exit_code"]},
        "terminal_missing_first_sentence": terminal.splitlines()[0],
        "limits": limits,
        "artifacts": artifacts,
    }
    lines = [
        f"Through attempt {task['last_attempt']} in the supplied evidence, the selected request links to GitHub comment {cid} on {repo} PR #{pr}.",
        f"Original safeoutputs-add_comment call {task['tool_call_id']} acknowledged output_id {chain['acknowledgement_output_id']}. The execution receipt names comment {cid}. The item receipt names the same record on PR #{pr}.",
        f"The sanitized original request asks to post this text: “{task['projected_request_body']}”",
        f"Result comment: {chain['permalink']}",
        f"The saved result yields {saved['verdict']} and {saved['state']} with verifier, policy and checklist exits {saved['verifier_exit']}/{saved['consumer_exit']}/{saved['checklist_exit']}.",
        f"Substituting the real status comment {wrong_id} on that PR yields {wrong['reason']}. The item stays {wrong['state']} with exits {wrong['verifier_exit']}/{wrong['consumer_exit']}/{wrong['checklist_exit']}.",
        f"Other comment: {chain['other_permalink']}",
        f"GitHub returned the result comment on {obj['as_of']}.",
        *limits,
        f"To check current visibility with a read-only client, use this endpoint:\n{observation['endpoint']}\nWith GitHub CLI, run gh api --method GET repos/{repo}/issues/comments/{cid}. In a GitHub connector request that exact issue-comment ID in {repo}. Record the returned PR, permalink and observation time.",
    ]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "evidence.json").write_text(json.dumps(obj, indent=2) + "\n")

    def public_url(path):
        return (
            path
            if path.startswith("https://")
            else "https://tracevity.com/downloads/comment-completion/v1.3.1/" + path
        )

    (args.out / "evidence.txt").write_text(
        "\n\n".join(lines)
        + "\n\n"
        + "\n".join(
            k.replace("_", " ") + ": " + public_url(v) for k, v in artifacts.items()
        )
        + "\n"
    )
    (args.out / "README.md").write_text(
        "# Did the selected request post the result comment?\n\n"
        + "\n\n".join(lines)
        + "\n\n"
        + " · ".join(
            f"[{k.replace('_', ' ')}]({public_url(v)})" for k, v in artifacts.items()
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
