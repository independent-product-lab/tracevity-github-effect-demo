# Did this agent post the GitHub comment it promised?

[Run the offline example](#run-the-offline-example) · [Verify an existing workflow](#verify-an-existing-workflow)

**Supported request:** create one new, top-level PR conversation comment with the Copilot deferred `safeoutputs-add_comment` profile exercised on gh-aw 1.4.2. It uses the original session and both safe-output receipt files. An OpenTelemetry export is optional. Inline review comments, edits and status-comment reuse require a different check.

## Run the offline example

From the root of this checkout, use Python 3.11 or newer.

```sh
python3 examples/gh-aw-comment-completion/verify.py --example
```

No install, network or token is needed. Both cases follow the same selected call and execution. The first supplies the result comment, **7328836108**. The other supplies the workflow's separate status comment, **7328433959**, on the very same PR. The fixture uses the observed public identifiers and sanitized session and destination records. Its body text is synthetic. Compare the [expected positive](fixtures/result-expected.json) and [expected rejection](fixtures/status-expected.json).

| Supplied destination | Completion verdict | Claim exit |
| --- | --- | --- |
| Result comment on PR 12481 | `ESTABLISHED` for the supplied snapshot | 0 |
| Status comment on PR 12481 | `CONTRADICTORY / WRONG_COMMENT` | 2 |

The example command exits zero when it reproduces *both* expected outcomes. Its second completion report retains exit 2.

## Verify an existing workflow

**First select the task.** Record the repository, PR number, operation, object type, workflow lock path, run ID and attempt horizon independently of the destination. Select the original tool-call ID. For a workflow that knows the exact requested text in advance, set `tool_call_id` to null and `request_body_sha256` to its lowercase SHA-256 over UTF-8. The verifier selects the unique native start row for that body and explicit PR. Missing or ambiguous selection withholds completion. The separate optional `body_sha256` checks the **destination** body byte-for-byte, including any producer footer or newline.

**Prerequisites.** The offline verifier uses Python's standard library. The live job additionally uses GitHub CLI, access to Actions artifacts, repository contents and issue comments, and the maintainer-reviewed producer lock. The example targets GitHub.com. Use a trusted workflow revision and a reader token with `actions: read`, `contents: read` and `issues: read`. Raw artifacts stay on the runner in a temporary directory that the adapter removes. The job uploads only its completion report.

### Copy the downstream job

1. From this pinned checkout, vendor this example directory at `examples/gh-aw-comment-completion/` in the consuming repository. Copy the [shared verification job](consumer/.github/workflows/shared/verify-comment.md) to `.github/workflows/shared/verify-comment.md`. Keep its checkout pointed at the trusted base revision on PRs. The consumer must already contain the reviewed verifier and producer lock on that revision.
2. Add `shared/verify-comment.md` to the existing producer's frontmatter `imports`. The [complete illustrative producer](consumer/.github/workflows/comment-producer.md) shows how to provide the target PR and an independent task expectation. Its own manual producer creates a comment when separately dispatched. The downstream job only reads. In an existing workflow, map `workflow_task()` to the task's recorded tool-call ID or the expected body digest and its actual target PR. The supplied producer's exact body is `Receipt check for run RUN_ID on PR #PR.` including the period and no trailing newline. Each team can preserve its own task's comment format.
3. Compile the producer with [gh-aw **v1.4.2**](https://github.com/github/gh-aw/releases/tag/v1.4.2). From the consuming repository root, run `gh aw compile comment-producer` with that version, substituting your producer name. Review the [compiled example](consumer/.github/workflows/comment-producer.lock.yml). Verify the generated `verify_comment` job depends on `agent` and `safe_outputs`, uses `always()` including failed terminal outcomes, has only the three read permissions, and resolves vendored code from trusted source. gh-aw can add detection conditions for other configurations. Preserve your workflow's protections and review its emitted job before relying on that integration. The reference producer uses the smoke producer's detection setting.
4. Read the uploaded `completion-report-N` artifact (member `completion-report.json`) in the finalizing job, including failed runs. Use its `allowed_claim` and `reasons` directly. The verifier writes the same decision to the Actions step summary and exits with the verdict's code. GitHub's `always()` upload step preserves that report on a negative verdict. Re-reading is the recovery action for acquisition failure.

### Map original artifacts to a run

| Producer asset | Original member | What the verifier reads |
| --- | --- | --- |
| `agent` | `agent-session.jsonl` | Original tool-call identity, arguments, success and server-generated `output_id` inside `data.result.content` |
| `safe-outputs-items` | `safe-output-executions.jsonl` | Selected `output_id`, successful execution and exact comment URL |
| `safe-outputs-items` | `safe-output-items.jsonl` | Item type, numeric comment ID, repository and PR `number`; the item has no `output_id` |
| GitHub issue-comment API | `GET /repos/OWNER/REPO/issues/comments/ID` | Provider's record of the selected comment at acquisition time |

The adapter checks the run's repository, workflow path and current attempt horizon. It compares the compiled workflow to the maintainer's reviewed digest, inspects its compiler/engine/setup/gateway and supported creation configuration, then reads all declared attempts. A matching artifact must fall in the corresponding producer job's named upload step and have a matching provider archive digest. Ambiguous or unavailable coverage leaves a gap. Neither a job-wide first `comment_id` nor a temporary reference selects the destination. Repeated receipts for one ID do not by themselves demonstrate duplicate writes. Two distinct successful effects for the selected call violate the one-comment claim.

**Example with an existing public run.** While its two Actions artifacts remain available, the following reads the original job's files and requests the exact current GitHub comment. It needs a GitHub CLI session with artifact-read access. If an artifact expires or the comment disappears, keep the resulting unconfirmed verdict. This root-relative command uses the inspected workflow's immutable lock digest.

```sh
example=examples/gh-aw-comment-completion
python3 -c 'import json,sys; e=json.load(open(sys.argv[1])); e["claim_scope"]="fresh_destination"; print(json.dumps(e))' \
  "$example/fixtures/expected-request.json" > expected-request.json
python3 "$example/downstream.py" --expect expected-request.json \
  --trusted-lock-sha256 b697cf9b8389579fb6e7e4014fbc0ca86f2c85f0cdd4aedb8b223d19f3843960 \
  --github-read --out completion-report.json --summary completion-summary.md
```

For a saved destination, use a historical expectation and replace `--github-read` with `--from-file saved-comment.json`. The adapter still reads run artifacts through GitHub. To work completely offline on already acquired originals, supply the paths and SHA-256 values in an [attempt-scoped bundle](fixtures/run-evidence.json) and use the same evaluator directly.

```sh
example=examples/gh-aw-comment-completion
python3 "$example/verify.py" --profile gh-aw-1.4.2-add-comment \
  --expect "$example/fixtures/expected-request.json" --bundle "$example/fixtures/run-evidence.json" \
  --from-file "$example/fixtures/result-comment.json" \
  --out completion-report.json --summary completion-summary.md
```

### Read the result

| State | Exit | How to use it |
| --- | --- | --- |
| `ESTABLISHED` | 0 | Report the link within the inspected attempts and claim scope. A supplied snapshot remains `USER_PROVIDED`. |
| `PENDING` | 3 | The selected request was accepted and execution is still outstanding. Report it as queued. |
| `MISSING_EVIDENCE`, `ACQUISITION_UNAVAILABLE`, `AMBIGUOUS` | 3 | Say “Cannot confirm.” Use the reported gaps, acquisition details, or candidates to find the next evidence. |
| `CONTRADICTORY` | 2 | Identify the concrete conflict, such as `WRONG_COMMENT` or `MULTIPLE_DISTINCT_COMMENTS`. |
| `INVALID_INPUT`, `UNSUPPORTED`, `INTERNAL_ERROR` | 4, 5, 70 | Withhold completion and report the supplied reason. |

The agent JSON follows the [v1 completion report schema](completion-report.v1.schema.json). The report scopes uniqueness to the covered attempts. A successful read does not authenticate application receipts or prove global exactly-once execution. The checker makes no GitHub write, does not retry creation, and cannot certify the semantic quality of a comment. A CLI Inspect result addresses record-to-span association. Gate evaluates regression against a baseline. Use this receipt check for request-to-record linkage.

### Source and license

The [inspected run](https://github.com/github/gh-aw-firewall/actions/runs/46764076028), [producer source and lock](https://github.com/github/gh-aw-firewall/tree/042d0eaa3fc7b870bdd7b7dd384b677068a22566/.github/workflows), and [recorded result comment](https://github.com/github/gh-aw-firewall/pull/12481#issuecomment-7328836108) identify the supported pattern. The pinned compiler uses Copilot CLI 1.0.101, gh-aw-actions setup `d7852d91d5d1d13e7848771edab8bd1792a08651`, MCP Gateway v0.5.16 and AWF v0.29.22. The generated lock includes the action SHAs and image digests.

New example code, documentation and fixtures in this directory are [MIT licensed](LICENSE). Compiler-generated material incorporates GitHub's [gh-aw MIT notice](LICENSE.gh-aw). The referenced smoke workflow is distributed under the [gh-aw-firewall MIT notice](LICENSE.gh-aw-firewall). Each external action and image retains its upstream license.
