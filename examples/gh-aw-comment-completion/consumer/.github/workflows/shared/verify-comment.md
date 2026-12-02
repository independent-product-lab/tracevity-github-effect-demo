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
    steps:
      - name: Check out the maintainer-reviewed verifier and producer lock
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          ref: ${{ github.event.pull_request.base.sha || github.workflow_sha }}
          persist-credentials: false
          sparse-checkout: |
            examples/gh-aw-comment-completion
            .github/workflows
      - name: Check request-to-record linkage
        id: completion
        env:
          GH_TOKEN: ${{ github.token }}
          EXPECTED_PR: ${{ github.event.pull_request.number || inputs.pr_number }}
          TRUSTED_EXPECTATION_JSON: ${{ needs.select_request.outputs.expectation_json }}
          SELECTION_STATUS: ${{ needs.select_request.outputs.selection_status }}
          SAFE_OUTPUTS_STATE: ${{ needs.safe_outputs.result }}
          JOB_COMMENT_ID: ${{ needs.safe_outputs.outputs.comment_id }}
        run: |
          python3 examples/gh-aw-comment-completion/downstream.py --workflow-task \
            --github-read --out "$RUNNER_TEMP/completion-report.json" \
            --summary "$GITHUB_STEP_SUMMARY"
      - name: Preserve the agent's completion report
        if: ${{ always() }}
        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9
        with:
          name: completion-report-${{ github.run_attempt }}
          path: ${{ runner.temp }}/completion-report.json
          if-no-files-found: error
          retention-days: "7"
---
