# Did the selected request post the result comment?

Through attempt 1 in the supplied evidence, the selected request links to GitHub comment 7328836108 on github/gh-aw-firewall PR #12481.

Original safeoutputs-add_comment call toolu_01YFchigJYZMB1qWT3BUf3JR acknowledged output_id so_w9g4tk0QRomG. The execution receipt names comment 7328836108. The item receipt names the same record on PR #12481.

The sanitized original request asks to post this text: “Synthetic result for the offline fixture.”

Result comment: https://github.com/github/gh-aw-firewall/pull/12481#issuecomment-7328836108

The saved result yields ESTABLISHED and ADVANCED with verifier, policy and checklist exits 0/0/0.

Substituting the real status comment 7328433959 on that PR yields WRONG_COMMENT. The item stays OPEN with exits 2/2/2.

Other comment: https://github.com/github/gh-aw-firewall/pull/12481#issuecomment-7328433959

GitHub returned the result comment on 2026-12-02T15:58:59Z.

The producer session and receipt projections are sanitized. Their hashes apply to the supplied fixture bytes.

The full destination body was not compared with an independently expected body. The comment's substantive claims were not evaluated.

The archived GET establishes visibility at its timestamp. Current visibility and later attempts require a new read.

To check current visibility with a read-only client, use this endpoint:
https://api.github.com/repos/github/gh-aw-firewall/issues/comments/7328836108
With GitHub CLI, run gh api --method GET repos/github/gh-aw-firewall/issues/comments/7328836108. In a GitHub connector request that exact issue-comment ID in github/gh-aw-firewall. Record the returned PR, permalink and observation time.

[saved report](https://tracevity.com/downloads/comment-completion/v1.3.1/reports/saved/completion-report.v1.json) · [saved decision](https://tracevity.com/downloads/comment-completion/v1.3.1/reports/saved/completion-decision.v1.json) · [wrong report](https://tracevity.com/downloads/comment-completion/v1.3.1/reports/wrong/completion-report.v1.json) · [wrong decision](https://tracevity.com/downloads/comment-completion/v1.3.1/reports/wrong/completion-decision.v1.json) · [terminal missing note](https://tracevity.com/downloads/comment-completion/v1.3.1/reports/terminal-missing/note.txt) · [fault note](https://tracevity.com/downloads/comment-completion/v1.3.1/reports/hard-fault/note.txt) · [fault decision](https://tracevity.com/downloads/comment-completion/v1.3.1/reports/hard-fault/completion-decision.v1.json) · [fault artifact status](https://tracevity.com/downloads/comment-completion/v1.3.1/reports/hard-fault/artifact-status.json) · [archived report](https://tracevity.com/downloads/comment-completion/v1.2.0/reports/fresh/completion-report.v1.json) · [archived decision](https://tracevity.com/downloads/comment-completion/v1.2.0/reports/fresh/completion-decision.v1.json)
