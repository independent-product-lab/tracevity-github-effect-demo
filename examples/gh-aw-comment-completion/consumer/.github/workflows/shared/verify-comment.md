---
jobs:
  verify_comment:
    name: Verify the selected comment
    needs: [agent, safe_outputs, select_request]
    if: ${{ always() }}
    runs-on: ubuntu-latest
    timeout-minutes: 10
    permissions:
      actions: read
      contents: read
      issues: read
    outputs:
      advance_allowed: ${{ steps.completion.outputs.advance_allowed }}
      action: ${{ steps.completion.outputs.action }}
      verifier_exit: ${{ steps.completion.outputs.verifier_exit }}
      consumer_exit: ${{ steps.completion.outputs.consumer_exit }}
      verdict: ${{ steps.completion.outputs.verdict }}
      reasons: ${{ steps.completion.outputs.reasons }}
      invocation_id: ${{ steps.completion.outputs.invocation_id }}
      decision_sha256: ${{ steps.completion.outputs.decision_sha256 }}
    steps:
      - name: Check out the maintainer-reviewed verifier and producer lock
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          ref: ${{ github.event.pull_request.base.sha || github.workflow_sha }}
          persist-credentials: false
          sparse-checkout: |
            examples/gh-aw-comment-completion
            .github/workflows
      - name: Check request-to-record linkage and release policy
        id: completion
        env:
          GH_TOKEN: ${{ github.token }}
          EXPECTED_PR: ${{ github.event.pull_request.number || inputs.pr_number }}
          ASSIGNED_ORIGINAL: ${{ needs.select_request.outputs.original_tool_call_id }}
          SAFE_OUTPUTS_STATE: ${{ needs.safe_outputs.result }}
          JOB_COMMENT_ID: ${{ needs.safe_outputs.outputs.comment_id }}
        run: |
          workflow_lock="${GITHUB_WORKFLOW_REF#"$GITHUB_REPOSITORY"/}"
          assigned_marker="Build report for run ${GITHUB_RUN_ID} on PR #${EXPECTED_PR}"
          selector=(--marker "$assigned_marker")
          if [[ -n "$ASSIGNED_ORIGINAL" ]]; then selector=(--tool-call-id "$ASSIGNED_ORIGINAL"); fi
          python3 examples/gh-aw-comment-completion/check_comment.py \
            --run-url "https://github.com/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID" \
            --pr "$EXPECTED_PR" "${selector[@]}" --reviewed-lock "${workflow_lock%@*}" \
            --policy fresh --producer-origin provider --output "$RUNNER_TEMP/comment-checks"
      - name: Preserve the agent's completion report
        if: ${{ always() }}
        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9
        with:
          name: completion-report-${{ github.run_attempt }}
          path: ${{ steps.completion.outputs.decision_dir }}
          if-no-files-found: error
          retention-days: "7"
  release_checklist:
    name: Apply the decision to a disposable release checklist
    needs: [verify_comment]
    if: ${{ always() }}
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      actions: read
      contents: read
    env:
      DECISION_RESULT: ${{ needs.verify_comment.result }}
      ADVANCE_OUTPUT: ${{ needs.verify_comment.outputs.advance_allowed }}
      CONSUMER_EXIT_OUTPUT: ${{ needs.verify_comment.outputs.consumer_exit }}
      INVOCATION_ID: ${{ needs.verify_comment.outputs.invocation_id }}
      DECISION_SHA256: ${{ needs.verify_comment.outputs.decision_sha256 }}
    steps:
      - name: Check out the reviewed checklist caller
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          ref: ${{ github.event.pull_request.base.sha || github.workflow_sha }}
          persist-credentials: false
          sparse-checkout: examples/gh-aw-comment-completion
      - name: Download this attempt's decision
        uses: actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333
        with:
          name: completion-report-${{ github.run_attempt }}
          path: ${{ runner.temp }}/received-decision
      - name: Advance the release checklist
        id: advance
        if: ${{ success() && needs.verify_comment.result == 'success' && needs.verify_comment.outputs.advance_allowed == 'true' && needs.verify_comment.outputs.consumer_exit == '0' }}
        run: |
          python3 examples/gh-aw-comment-completion/checklist.py \
            --decision-dir "$RUNNER_TEMP/received-decision" \
            --state "$RUNNER_TEMP/release-checklist.json" --receipt "$RUNNER_TEMP/checklist-action.json"
      - name: Record the held release checklist
        id: hold
        if: ${{ always() && steps.advance.outcome == 'skipped' }}
        env:
          ADVANCE_OUTPUT: "false"
        run: |
          python3 examples/gh-aw-comment-completion/checklist.py \
            --decision-dir "$RUNNER_TEMP/received-decision" \
            --state "$RUNNER_TEMP/release-checklist.json" --receipt "$RUNNER_TEMP/checklist-action.json"
      - name: Preserve the resulting checklist and action receipt
        if: ${{ always() }}
        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9
        with:
          name: release-checklist-${{ github.run_attempt }}
          path: |
            ${{ runner.temp }}/release-checklist.json
            ${{ runner.temp }}/checklist-action.json
          if-no-files-found: error
          retention-days: "7"
---
