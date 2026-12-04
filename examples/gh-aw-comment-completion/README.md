# Check one promised GitHub PR comment

Use this check with the reviewed gh-aw 1.4.2 create-only profile or the specific gh-aw 1.4.5 Smoke Chroot lock listed below. The selected operation must create a new top-level PR conversation comment. The official command runs the existing selector, receipt verifier, declared policy and a separate disposable checklist process. It requires Python 3.11 or newer. The offline path uses the Python standard library.

## Check my workflow

From the extracted [release bundle](https://github.com/independent-product-lab/tracevity-github-effect-demo/releases/tag/gh-aw-comment-completion-v1.3.3), run:

```sh
python3 check_comment.py --run-url "${RUN_URL:?Set RUN_URL to your GitHub Actions run URL}" --tool-call-id "${ORIGINAL_CALL_ID:?Set ORIGINAL_CALL_ID from your independent task assignment}" --policy fresh --output checks
```

Use a normal `https://github.com/OWNER/REPO/actions/runs/NUMBER` URL and an independent task assignment. With the owned producer, the command can read the recorded assignment from its attempt-bound handoff when the workflow lock is reviewed. An existing producer can supply an original call ID, an exact preassigned first-line `--marker`, or an independently predeclared `--request-body-sha256`. Without an assignment the command lists eligible original calls, holds the checklist open, and performs zero destination reads. To force discovery even when a task handoff is available, use `--list-requests`. Use the task owner's assignment to choose among them.

The online path uses `gh api` with GET. The credential needs read access to Actions runs, jobs, artifacts and repository contents. It also needs read access to the PR and selected issue comment. Public Actions artifact downloads can require a signed-in reader. The command reads the run's PR association or attempts to resolve the exact run commit to a PR. If GitHub cannot identify one, add the assigned `--pr NUMBER`. For an unfamiliar 1.4.2 producer, review the compiled lock from the run's workflow revision and supply `--reviewed-lock PATH`. The verifier computes its digest and checks the pinned create-only profile. `reviewed-locks.json` contains the independently reviewed smoke locks. A job-wide comment ID is only a cross-check.

The command checks the attempt horizon against GitHub again before a whole-run result. A changed horizon, inaccessible original or ambiguous assignment keeps the item open. One selected positive issues one exact comment GET. A queued result permits one read-only recheck after the producer finishes.

## Find the original request

Run `--list-requests` on the Actions run when the assignment gives you a description instead of a call ID. It lists eligible producer requests and leaves the checklist open without reading a destination comment. Match the assignment to the original Copilot session. In an `assistant.message` record, look for the assigned `safeoutputs-add_comment` entry in `data.toolRequests` and read its `toolCallId`. The corresponding `tool.execution_start` carries the same ID. The queued safe-output ID and GitHub's numeric comment ID identify later steps. If multiple requests fit, ask the task owner for the intended one.

## Reviewed producer compatibility

| Producer | Accepted workflow |
| --- | --- |
| gh-aw 1.4.2 | The existing reviewed create-only profile and an independently reviewed matching lock. The reference compiler and consumer fixtures remain at this version. |
| gh-aw 1.4.5 | Only `github/gh-aw-firewall` at `.github/workflows/smoke-chroot.lock.yml` with SHA-256 `72a4ab46772d06c568b2740f75ee62bac67ea0d8750d974e087b8578999f25b9`. A different lock, repository, workflow path or compiler requires a new review. |

The two Smoke Chroot locks pin Copilot 1.0.101, the same MCP gateway and the same add-comment configuration. Their setup revisions contain identical add-comment, execution and handler code. The newer safe-output manifest also handles replies and other result shapes. The verifier independently checks a top-level create request, its execution URL, item receipt and exact GitHub destination. A changed or unreviewed 1.4.5 lock withholds the result before any comment read, including when supplied with `--reviewed-lock`. [Reviewed workflow](https://github.com/github/gh-aw-firewall/blob/5dbbade76ca5c38abe8f8492ae28a2ae993b6d1b/.github/workflows/smoke-chroot.lock.yml) · [Pinned upstream comparison](https://github.com/github/gh-aw-actions/compare/d7852d91d5d1d13e7848771edab8bd1792a08651...a83eaf07e756a15e65f669eb32d00787cf5a2569)

The completion-report profile identifies the stable evaluator contract. The online acquisition receipt records the producer's actual `workflow_compiler`, reviewed lock digest and workflow revision. The saved example has its original historical evidence window.

## Run the offline example

```sh
python3 check_comment.py --evidence-dir fixtures --tool-call-id toolu_01YFchigJYZMB1qWT3BUf3JR --policy historical --output checks
python3 check_comment.py --evidence-dir fixtures --tool-call-id toolu_01YFchigJYZMB1qWT3BUf3JR --saved-comment fixtures/status-comment.json --policy historical --output checks
```

The first invocation advances from the matching saved result. The second returns 2 and holds on the different real comment. Both write separate invocation directories. Running the first with `--policy fresh` leaves the item open with exit 3 because the offline destination is a snapshot.

For your own original folder, supply `assignments.json` with per-attempt source paths, or a small `request.json` with repository, PR, compiled workflow, decimal-string run ID, last attempt, independent assignment, create-only declaration and safe-output states, plus the original files at these names:

```text
request.json
attempt-1/agent-session.jsonl
attempt-1/safe-output-executions.jsonl
attempt-1/safe-output-items.jsonl
destination.json
```

```json
{"repository":"OWNER/REPO","pr":7,"workflow":".github/workflows/producer.lock.yml","run_id":"123","last_attempt":1,"operation":"create","object":"github.issue_comment","create_only":true,"attempt_states":{"1":"success"},"tool_call_id":"original_task_call"}
```

Supply each eligible attempt's own original files. Keep absent or unreadable evidence absent. An optional `run.json` or `run-provider.json` can cross-check recorded scope and attempt count. A prepared folder containing `expected-request.json` and `run-evidence.json` is also supported. The command checks all supplied attempt records and recorded file hashes. A saved folder establishes evidence through the declared attempt horizon. Only an online recheck can establish the current horizon. [Original artifact roles and provenance](OWN-EVIDENCE.md)

For identity only, `fixtures/result-comment.json` shows the minimal saved GitHub response. For the separate optional CLI REST importer, `fixtures/synthetic-full-comment.json` includes the full required values. To require exact destination text, give `--expected-body-file` with the independently expected complete UTF-8 GitHub body, including any footer and final newline. A byte match does not assess the truth of its contents. `--producer-origin provider` requires the authenticated producer-archive path.

## List original requests

From the extracted bundle with Python 3.11+ and authenticated read-only GitHub CLI access, set `RUN_URL` to your supported producer run. List the original calls without reading a destination comment, even if the producer supplied a task handoff. Select a call from the independent assignment before verifying it.

```sh
python3 check_comment.py --run-url "${RUN_URL:?Set RUN_URL to your GitHub Actions run URL}" --list-requests --output checks
```

With available sessions, discovery lists the eligible calls and returns 3 with an OPEN checklist. Missing access or an unreviewed workflow produces a recovery note.

## Consume the result

Read the final JSON line from your own process and the `note.txt` it identifies. Each invocation under `--output` is new. It contains the report, decision, acquisition facts, subprocess exits and a separate checklist-action receipt. Exit 0 advances the specific item. A different real comment or conflicting writes produce exit 2. Missing or pending evidence holds with exit 3. Invalid inputs return 4. A verifier execution failure can return 70 even if a successful-looking report was already written. Only the separate caller's witnessed action authorizes release work. [View the separate CI job](consumer/HANDOFF.md) · [Decision contract](DECISIONS.md)

## Read the evidence

[Pinned GitHub reader](https://github.com/independent-product-lab/tracevity-github-effect-demo/blob/8acebd8acbda5ce1dddb72d3a9c0db079b6b1b3c/examples/gh-aw-comment-completion/reader/README.md) · [Raw evidence text](https://raw.githubusercontent.com/independent-product-lab/tracevity-github-effect-demo/8acebd8acbda5ce1dddb72d3a9c0db079b6b1b3c/examples/gh-aw-comment-completion/reader/evidence.txt) · [First-party reader](https://tracevity.com/verify-comment/#reports) · [Corrections](https://github.com/independent-product-lab/tracevity-feedback)

## Historical v1.2 integration reference

### Reference scope

[First-use page](https://tracevity.com/verify-comment/) · [Working with original receipts](OWN-EVIDENCE.md) · [Apply the decision to the next job](DECISIONS.md) · [Plain-text interpretation contract](contract.txt)

From this example directory, run `python3 offline.py --out-dir results` to observe the verifier, consumer and separate checklist actions. The saved result is evaluated once and used for both historical and current-visibility policies. Give each replay a new output directory. The original paired-verdict command below remains available.



[Run the offline example](#run-the-offline-example) · [Verify an existing workflow](#verify-an-existing-workflow)

**Supported request.** create one new, top-level PR conversation comment with the Copilot deferred `safeoutputs-add_comment` profile exercised on the reviewed producers above. It uses the original session and both safe-output receipt files. An OpenTelemetry export is optional. Inline review comments, edits and status-comment reuse require a different check.

## Run the offline example

From this example directory or the unpacked standalone ZIP, use Python 3.11 or newer.

```sh
python3 verify.py --example
```

No install, network or token is needed. Both cases follow the same selected call and execution. The first supplies the result comment, **7328836108**. The other supplies the workflow's separate status comment, **7328433959**, on the very same PR. The fixture uses the observed public identifiers and sanitized session and destination records. Its body text is synthetic. Compare the [expected positive](fixtures/result-expected.json) and [expected rejection](fixtures/status-expected.json).

| Supplied destination | Completion verdict | Claim exit |
| --- | --- | --- |
| Result comment on PR 12481 | `ESTABLISHED` for the supplied snapshot | 0 |
| Status comment on PR 12481 | `CONTRADICTORY / WRONG_COMMENT` | 2 |

The example command exits zero when it reproduces *both* expected outcomes. Its second completion report retains exit 2.

## Verify an existing workflow

**Hosted sample qualification, December 2, 2026.** The demo's GitHub Actions run reached the native MCP configuration. Copilot returned HTTP 403 before inference, so the producer issued no native comment request or comment item. The verifier and consumer both exited 3 with `MISSING_EVIDENCE / TRUSTED_EXPECTATION_REQUIRED`. The separate checklist job recorded `OPEN / INVESTIGATE` and exited 3. To qualify a new write, the project owner must confirm that GitHub grants Copilot inference to this repository's Actions token with `copilot-requests: write`. A subsequent run must supply the native call, queue acknowledgment, execution and item receipts, exact new comment, and downstream checklist transition. [Hosted run and artifacts](https://github.com/independent-product-lab/tracevity-github-effect-demo/actions/runs/46919124231) · [Copilot inference and billing](https://github.github.com/gh-aw/reference/billing/)

**First select the task.** Record the repository, PR number, operation, object type, workflow lock path, run ID and attempt horizon independently of the destination. Select the original tool-call ID. For a workflow that knows the exact requested text in advance, set `tool_call_id` to null and `request_body_sha256` to its lowercase SHA-256 over UTF-8. The verifier selects the unique native start row for that body and explicit PR. Missing or ambiguous selection withholds completion. The separate optional `body_sha256` checks the **destination** body byte-for-byte, including any producer footer or newline.

**Prerequisites.** The offline verifier uses Python's standard library. The live job additionally uses GitHub CLI, access to Actions artifacts, repository contents and issue comments, and the maintainer-reviewed producer lock. The example targets GitHub.com. Use a trusted workflow revision and a reader token with `actions: read`, `contents: read` and `issues: read`. Raw artifacts stay on the runner in a temporary directory that the adapter removes. The `verify_comment` job uploads its invocation record, evaluator report, decision, detailed summary and maintainer note. The `release_checklist` job uploads the resulting checklist state and action receipt.

### Copy the downstream job

1. Vendor this example directory at `examples/gh-aw-comment-completion/` in the consuming repository. Copy the [shared verification job](consumer/.github/workflows/shared/verify-comment.md) to `.github/workflows/shared/verify-comment.md`. Its PR checkout uses the reviewed base revision. That revision must contain both the verifier and the reviewed producer lock.
2. Import `shared/verify-comment.md` from the producer. Provide a reviewed job named `select_request` with the outputs `expectation_json` and `selection_status`. The [complete producer](consumer/.github/workflows/comment-producer.md) shows a dynamically written report. Its dispatch input names the PR. Its prompt assigns a first-line marker containing the run and PR, then asks the agent to write the rest in its own words. The selector reads this attempt's original agent session, matches the assigned first line and explicit PR on the original add-comment request, and emits its unique call ID. It reads no execution, item or GitHub comment to choose the ID. A manual dispatch asks the producer to create a comment. The December 2 qualification stopped at the Copilot authorization step described above.
3. Compile with [gh-aw v1.4.2](https://github.com/github/gh-aw/releases/tag/v1.4.2) from the consuming repository root using `gh aw compile --validate comment-producer`, substituting the producer name. Review the [compiled example](consumer/.github/workflows/comment-producer.lock.yml). The verifier depends on `agent`, `safe_outputs` and `select_request`, runs under `always()`, and uses three read permissions. gh-aw can add detection conditions for other configurations. Preserve your workflow's protections and review its emitted job. The reference producer uses the smoke producer's detection setting.
4. In the Actions run, download `completion-report-N` from the verification job, where `N` is the run attempt. Open `completion-report.v1.json` for the evaluator’s claim and reasons, `completion-decision.v1.json` for the policy outcome, and `note.md` for the maintainer handoff. The separate checklist job uploads `release-checklist-N` with `release-checklist.json` and `checklist-action.json`. On a held run, inspect the decision and the checklist receipt before any read-only recheck.

#### Supply a trusted selector

| Independent input | Source in the compiled consuming workflow |
| --- | --- |
| Repository, workflow, run, attempt horizon | Native `GITHUB_REPOSITORY`, `GITHUB_WORKFLOW_REF`, `GITHUB_RUN_ID`, and `GITHUB_RUN_ATTEMPT`. The verifier inspects attempts 1 through that horizon. |
| Target PR | `EXPECTED_PR` from the triggering PR or a maintainer-selected dispatch input. |
| Operation and object | The configured task performs `create` of `github.issue_comment`. |
| Original call for a dynamic body | The reviewed `select_request` job matches its task marker against the original request in this attempt. Alternatively, a trusted producer may already have captured the ID when it issued the tool call. |
| Predeclared exact request text | The task owner computes the lowercase SHA-256 of the exact UTF-8 body before the agent runs. |
| Optional content comparison | A separate `body_sha256` covers the complete expected **destination** body, including any added footer. |

The shared job accepts compact JSON through `TRUSTED_EXPECTATION_JSON`. A producer can write the job outputs using any language. It must supply the complete trusted task scope and exactly one original request selector. Bind the producer's original assignment and code on a reviewed revision. An ID discovered in a destination, in an execution result, or by choosing whichever comment passed cannot supply that expectation.

```json
{"repository":"example/project","pr":37,"operation":"create","object":"github.issue_comment","workflow":".github/workflows/comment-producer.lock.yml","run_id":"12001","last_attempt":2,"tool_call_id":"recorded_original_call","claim_scope":"fresh_destination"}
```

The supplied helper writes `expectation_json` and `selection_status` to `GITHUB_OUTPUT`; each command below is an alternative invocation in the trusted producer job. The first uses the same marker that the task assigned. The second consumes the actual native ID captured by the calling producer. The third consumes a digest supplied by the task owner. Supply your own inputs in the workflow YAML. All three use the runner scope and `EXPECTED_PR` automatically.

```sh
example=examples/gh-aw-comment-completion
python3 "$example/select_request.py" --marker "$ASSIGNED_FIRST_LINE"
python3 "$example/select_request.py" --tool-call-id "$ORIGINAL_TOOL_CALL_ID"
python3 "$example/select_request.py" --request-body-sha256 "$PREDECLARED_REQUEST_BODY_SHA256"
```

The example marker can repeat on a rerun. Selection reads only the current attempt's agent archive and the independent expectation identifies its exact run and attempt horizon. An absent or malformed PR, missing or ambiguous selector, or stale expectation produces an actionable JSON verdict and job summary before any comment GET. The original request and its output must still join to execution and items within the verified attempt coverage. Both the local adapter and the job use `gh api --hostname github.com` for artifacts, workflow contents and the exact comment. Use the same authenticated GitHub CLI account or `GH_TOKEN` with access to all three resources in a private repository.

#### Exercise the compiled consumer

From a new directory, clone the reference tag and vendor its verifier and example workflow into a separate local Git repository. Use the pinned gh-aw v1.4.2 compiler and an authenticated GitHub CLI reader. These commands compile and exercise the steps locally. They create no issue or pull request comment.

```sh
git clone --depth 1 --branch gh-aw-comment-completion-v1.3.3 \
  https://github.com/independent-product-lab/tracevity-github-effect-demo.git reference
git init consumer
example=examples/gh-aw-comment-completion
mkdir -p consumer/examples
cp -R "reference/$example" consumer/examples/
cp -R "reference/$example/consumer/.github" consumer/
cd consumer
gh aw compile --validate comment-producer
cmp .github/workflows/comment-producer.lock.yml "$example/consumer/.github/workflows/comment-producer.lock.yml"
python3 -m unittest discover -s "$example" -v
python3 "$example/qualification/readback.py" --out-dir ../readback
```

The [hosted read-only workflow](https://github.com/independent-product-lab/tracevity-github-effect-demo/blob/gh-aw-comment-completion-v1.3.3/.github/workflows/comment-completion-readback.yml) exercises the same command. Its original-run report identifies whether the runner could read the historical Actions archives and exact GitHub comment. The remaining cases use controlled producer inputs with two existing public comments on the same PR, including reversed candidate order and incomplete or conflicting receipt histories. Only the selected positive cases permit a real comment GET. Each case saves its exit, endpoints, JSON verdict and Markdown summary. A runner with restricted access to the original archives preserves its acquisition failure separately.

### Map original artifacts to a run

| Producer asset | Original member | What the verifier reads |
| --- | --- | --- |
| `agent` | `agent-session.jsonl` | Original tool-call identity, arguments, success and server-generated `output_id` inside `data.result.content` |
| `safe-outputs-items` | `safe-output-executions.jsonl` | Selected `output_id`, successful execution and exact comment URL |
| `safe-outputs-items` | `safe-output-items.jsonl` | Item type, numeric comment ID, repository and PR `number`; the item has no `output_id` |
| GitHub issue-comment API | `GET /repos/OWNER/REPO/issues/comments/ID` | Provider's record of the selected comment at acquisition time |

The adapter checks the run's repository, workflow path and current attempt horizon. It compares the compiled workflow to the maintainer's reviewed digest, inspects its compiler/engine/setup/gateway and supported creation configuration, then reads all declared attempts. A matching artifact must fall in the corresponding producer job's named upload step and have a matching provider archive digest. An execution on a later attempt can use a request from an earlier attempt only when the verifier observes a forward handoff. For the supported gh-aw lock, its authenticated read must identify the one earlier agent archive downloaded by the consumer step, the original upload identity and digest, and the selected request and output in that archive's queue. A merged or unidentified download, reversed edge or caller-supplied assertion leaves a gap. For a retry without a new original session, a trusted producer that retained the original call ID can nominate it for the current attempt horizon with `--tool-call-id`. Ambiguous or unavailable coverage leaves a gap. Neither a job-wide first `comment_id` nor a temporary reference selects the destination. Repeated receipts for one ID do not by themselves demonstrate duplicate writes. Two distinct successful effects for the selected call violate the one-comment claim.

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
