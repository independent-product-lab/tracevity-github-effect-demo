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
  group: ipl-tracevity-demo-comments
  cancel-in-progress: false
  job-discriminator: ${{ github.run_id }}
engine:
  id: copilot
  model: claude-haiku-5.5
  version: 1.0.101
  checksums-sha256: 018625eac68670d66ede904b9b82cdcd6ab8f87ba20e6e1fbdf0b62c8295d5be
sandbox:
  agent:
    id: awf
tools:
  bash: false
  cli-proxy: false
  github:
    mode: local
safe-outputs:
  threat-detection:
    enabled: false
  add-comment:
    target: "*"
jobs:
  select_request:
    name: Select the original request from the trusted task
    needs: [agent]
    if: ${{ always() }}
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      actions: read
      contents: read
    outputs:
      expectation_json: ${{ steps.select.outputs.expectation_json }}
      selection_status: ${{ steps.select.outputs.selection_status }}
      original_tool_call_id: ${{ steps.select.outputs.original_tool_call_id }}
    steps:
      - name: Check out the reviewed request selector
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          ref: ${{ github.event.pull_request.base.sha || github.workflow_sha }}
          persist-credentials: false
          sparse-checkout: |
            examples/gh-aw-comment-completion
            .github/workflows
      - name: Nominate from the original request session
        id: select
        env:
          GH_TOKEN: ${{ github.token }}
          EXPECTED_PR: ${{ github.event.pull_request.number || inputs.pr_number }}
        run: |
          python3 examples/gh-aw-comment-completion/select_request.py \
            --marker "Build report for run ${GITHUB_RUN_ID} on PR #${EXPECTED_PR}" \
            --handoff "$RUNNER_TEMP/task-handoff.v1.json"
      - name: Archive the task assignment and original selection
        id: archive_handoff
        if: ${{ always() }}
        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9
        with:
          name: tracevity-task-handoff-${{ github.run_attempt }}
          path: ${{ runner.temp }}/task-handoff.v1.json
          if-no-files-found: error
          retention-days: "7"
      - name: Record this task handoff upload
        if: ${{ always() && steps.archive_handoff.outcome == 'success' }}
        env:
          HANDOFF_ID: ${{ steps.archive_handoff.outputs.artifact-id }}
          HANDOFF_DIGEST: ${{ steps.archive_handoff.outputs.artifact-digest }}
        run: |
          printf 'TRACEVITY_HANDOFF_UPLOAD %s %s\n' "$HANDOFF_ID" "${HANDOFF_DIGEST#sha256:}"
  qualify_terminal_omission:
    name: Qualify a controlled terminal receipt omission on the demo
    needs: [safe_outputs, select_request]
    if: ${{ github.repository_id == '1352945937' && needs.safe_outputs.result == 'success' && needs.select_request.result == 'success' }}
    runs-on: ubuntu-latest
    timeout-minutes: 8
    permissions:
      contents: read
      actions: read
    steps:
      - name: Check out the reviewed workflow and qualification driver
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          ref: ${{ github.workflow_sha }}
          persist-credentials: false
      - name: Withhold only the terminal archive from the compiled consumer
        env:
          GH_TOKEN: ${{ github.token }}
          EXPECTED_PR: ${{ inputs.pr_number }}
          TRUSTED_EXPECTATION_JSON: ${{ needs.select_request.outputs.expectation_json }}
          SELECTION_STATUS: ${{ needs.select_request.outputs.selection_status }}
          SAFE_OUTPUTS_STATE: ${{ needs.safe_outputs.result }}
          JOB_COMMENT_ID: ${{ needs.safe_outputs.outputs.comment_id }}
        run: |
          python3 examples/gh-aw-comment-completion/qualification/readback.py \
            --owned-terminal --out-dir "$RUNNER_TEMP/controlled-terminal"
      - name: Preserve the held checklist and observed exits
        if: ${{ always() }}
        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9
        with:
          name: controlled-terminal-${{ github.run_attempt }}
          path: ${{ runner.temp }}/controlled-terminal
          if-no-files-found: error
          retention-days: "7"
imports:
  - shared/verify-comment.md
---

Write a short report describing this workflow and a useful maintenance question for its owner.
Request one new top-level conversation comment on PR #${{ inputs.pr_number }} in this
repository. Invoke the native safeoutputs add_comment tool once and supply the explicit item number. Make the first
line of the body exactly the following task marker. After a blank line, write the original
report in your own words. The report body is unknown to the verifier before the run.

Build report for run ${{ github.run_id }} on PR #${{ inputs.pr_number }}

Report queue acceptance when the tool accepts the request. The downstream verifier evaluates completion.
