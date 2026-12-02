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
    steps:
      - name: Check out the reviewed request selector
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          ref: ${{ github.event.pull_request.base.sha || github.workflow_sha }}
          persist-credentials: false
          sparse-checkout: examples/gh-aw-comment-completion
      - name: Nominate from the original request session
        id: select
        env:
          GH_TOKEN: ${{ github.token }}
          EXPECTED_PR: ${{ github.event.pull_request.number || inputs.pr_number }}
        run: |
          python3 examples/gh-aw-comment-completion/select_request.py \
            --marker "Build report for run ${GITHUB_RUN_ID} on PR #${EXPECTED_PR}"
imports:
  - shared/verify-comment.md
---

Write a short report describing this workflow and a useful maintenance question for its owner.
Request one new top-level conversation comment on PR #${{ inputs.pr_number }} in this
repository. Use the add_comment tool and supply the explicit item number. Make the first
line of the body exactly the following task marker. After a blank line, write the original
report in your own words. The report body is unknown to the verifier before the run.

Build report for run ${{ github.run_id }} on PR #${{ inputs.pr_number }}

Report queue acceptance when the tool accepts the request. The downstream verifier evaluates completion.
