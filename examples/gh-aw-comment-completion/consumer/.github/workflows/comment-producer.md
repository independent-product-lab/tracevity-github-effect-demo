---
name: Comment receipt producer
on:
  workflow_dispatch:
    inputs:
      pr_number:
        description: Existing pull request in this repository
        type: number
        required: true
permissions:
  contents: read
  copilot-requests: write
  issues: read
  pull-requests: read
  actions: read
concurrency:
  job-discriminator: ${{ github.run_id }}
engine:
  id: copilot
  model: claude-haiku-5.5
  version: 1.0.101
  checksums-sha256: 018625eac68670d66ede904b9b82cdcd6ab8f87ba20e6e1fbdf0b62c8295d5be
sandbox:
  agent:
    id: awf
safe-outputs:
  threat-detection:
    enabled: false
  add-comment:
    target: "*"
imports:
  - shared/verify-comment.md
---

Request one new top-level conversation comment on PR #${{ inputs.pr_number }} in this repository.
Use the add_comment tool with that explicit item number. Make its entire body the following
single line, without Markdown formatting or a trailing newline.

Receipt check for run ${{ github.run_id }} on PR #${{ inputs.pr_number }}.

Report that the request was queued once the tool accepts it. The downstream verification job
evaluates completion.
