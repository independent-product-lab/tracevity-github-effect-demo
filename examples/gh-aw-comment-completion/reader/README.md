# Did the selected request post the result comment?

Through attempt 1 in the supplied evidence for github/gh-aw-firewall PR #12481, the selected request links to [result comment 7328836108](https://github.com/github/gh-aw-firewall/pull/12481#issuecomment-7328836108). GitHub returned it at 2026-12-02T15:58:59Z. [Status comment 7328433959](https://github.com/github/gh-aw-firewall/pull/12481#issuecomment-7328433959) is a different comment on the same PR. Current visibility requires a fresh exact-ID read. The full body was not compared with independently expected content, and the posted report’s substantive claims were not evaluated.

## Original request and receipts

The sanitized original request toolu_01YFchigJYZMB1qWT3BUf3JR called safeoutputs-add_comment with the text “Synthetic result for the offline fixture.”

The queue acknowledged output_id so_w9g4tk0QRomG. The execution receipt names comment 7328836108. The item receipt names the same comment on PR #12481.

The saved observation yields ESTABLISHED / EXACT_REQUEST_TO_RECORD, exits 0/0/0, and an ADVANCED historical checklist. The other comment yields CONTRADICTORY / WRONG_COMMENT, exits 2/2/2, and an OPEN checklist.

The producer receipts are sanitized projections. Their hashes identify the supplied bytes.

## Check current visibility

For a fresh read, request GET https://api.github.com/repos/github/gh-aw-firewall/issues/comments/7328836108.

With authenticated GitHub CLI, run `gh api --method GET repos/github/gh-aw-firewall/issues/comments/7328836108`.

With a GitHub connector, request that exact issue-comment ID in github/gh-aw-firewall. Record the returned PR, permalink and observation time.

## Evidence files

### Saved result

- [Saved completion report](https://tracevity.com/downloads/comment-completion/v1.3.2/reports/saved/completion-report.v1.json)
- [Historical policy decision](https://tracevity.com/downloads/comment-completion/v1.3.2/reports/saved/completion-decision.v1.json)

### Wrong comment

- [Different comment report](https://tracevity.com/downloads/comment-completion/v1.3.2/reports/wrong/completion-report.v1.json)
- [Different comment decision](https://tracevity.com/downloads/comment-completion/v1.3.2/reports/wrong/completion-decision.v1.json)

### Archival observation

- [Timestamped GitHub observation](https://tracevity.com/downloads/comment-completion/v1.2.0/reports/fresh/completion-report.v1.json)
- [Decision at the observation time](https://tracevity.com/downloads/comment-completion/v1.2.0/reports/fresh/completion-decision.v1.json)

### Failure records

- [Missing terminal receipt note](https://tracevity.com/downloads/comment-completion/v1.3.2/reports/terminal-missing/note.txt)
- [Verifier fault note](https://tracevity.com/downloads/comment-completion/v1.3.2/reports/hard-fault/note.txt)
- [Verifier fault decision](https://tracevity.com/downloads/comment-completion/v1.3.2/reports/hard-fault/completion-decision.v1.json)
- [Artifacts present after the fault](https://tracevity.com/downloads/comment-completion/v1.3.2/reports/hard-fault/artifact-status.json)
