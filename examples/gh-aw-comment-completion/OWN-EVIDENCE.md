# Check a second workflow from its original files

This path checks a new top-level PR conversation comment created by gh-aw 1.4.2 through native `safeoutputs-add_comment`. Python 3.11+ and the downloaded standalone example are sufficient for saved evidence. The original producer owns the write. The example uses local files and a disposable checklist.

## Obtain and assign the originals

1. From the run page, record the repository, PR, workflow lock path, run ID and latest attempt. Check the pinned workflow's safe-output configuration at the run's commit. This profile requires a new top-level comment. Status replacement, updates and discussion comments need different evidence. Check every attempt's jobs and terminal or in-progress state.
2. Download the original `agent` and `safe-outputs-items` archives for each attempt. Use the upload job and step, its times, and the provider's artifact ID/archive digest to identify the physical upload. An authenticated reader with repository Actions read access can retrieve the archives. The Actions UI or `gh api repos/OWNER/REPO/actions/runs/RUN_ID/artifacts` lists them. To save one, use `gh api repos/OWNER/REPO/actions/artifacts/ARTIFACT_ID/zip > archive.zip`. Verify the downloaded archive's SHA-256 against GitHub. Keep raw originals local. Extract just `agent-session.jsonl` from agent and `safe-output-executions.jsonl` and `safe-output-items.jsonl` from safe-outputs-items. Keep each attempt's files under its own directory.
3. Choose intent before reading destinations. Use the original tool-call ID captured by the task dispatcher, the digest of the full predeclared UTF-8 request body or the exact first-line task marker promised by the producer. The latter two selectors examine native start events for `safeoutputs-add_comment` on the explicit PR. Two matching original IDs are ambiguous. Supply original sessions for every eligible attempt. The live adapter can verify a bounded native forward handoff. A local handoff assertion cannot supply a missing session.
4. Join the native request’s queue acknowledgement, successful execution and item receipt to obtain the exact comment ID. For a historical replay, save the response to `gh api repos/OWNER/REPO/issues/comments/COMMENT_ID > destination.json` and retain the acquisition time. For a fresh read, let the evaluator GET the selected comment. Keep originals and the acquisition log out of source control.

Run the following from the unpacked example directory. Set the variables to your trusted assignment and use your actual attempt numbers, states and relative source paths. The helper computes file hashes. A known original ID can come from a selected task record separate from the comment lookup.

```sh
python3 prepare_evidence.py --input-dir "$INPUT" \
  --repository "$REPOSITORY" --pr "$PR" --workflow "$WORKFLOW" \
  --run-id "$RUN_ID" --last-attempt 1 --create-only \
  --attempt 1 success \
  --file 1 session agent-session.jsonl \
  --file 1 executions safe-output-executions.jsonl \
  --file 1 items safe-output-items.jsonl \
  --destination destination.json --tool-call-id "$ORIGINAL_CALL_ID" \
  --out-dir prepared
```

Repeat `--attempt N STATE` and `--file N ROLE PATH` for the actual observed attempts. Use `--marker "$FIRST_LINE"` or `--request-body-sha256 "$EXPECTED_REQUEST_SHA256"` in place of the call ID if that was the independently assigned criterion. A separate `--body-sha256 "$EXPECTED_DESTINATION_SHA256"` checks the entire destination body, including footers and newlines. Set `--claim-scope fresh_destination` and omit `--destination` when preparing a fresh observation.

## Preserve an acquisition record

If your acquisition tool recorded an assignment file, use `python3 prepare_evidence.py --assign PATH/assignments.json --tool-call-id "$ORIGINAL_CALL_ID" --out-dir prepared`. A runnable sanitized example is `fixtures/assignments.example.json`. Each record explicitly assigns a run, attempt and role. Optional fields include `acquired_at` (timezone-qualified original acquisition time), `source_locator` (stable HTTPS URL), `artifact_id`, `archive_sha256`, `archive_member`, `upload_job_id` and `upload_step`. An optional input `sha256` is checked against the bytes. The output preserves those bytes and hashes. A file or archive assigned to conflicting attempts/roles is rejected. Equal bytes alone cannot establish their physical origin.

`evidence-provenance.v1.json` binds the emitted expectation and bundle hashes, lists gaps, and records each input’s origin and original acquisition time separately from this import. `provider_recorded` describes metadata transcribed from provider records. `adopter_declared` describes a local assignment. `sanitized_fixture` identifies illustrative inputs. Local declarations cannot satisfy a policy requiring authenticated producer acquisition. When acquisition time is unknown, the manifest keeps it null across imports. A new import never makes an older observation fresh.

## Observe the actual checklist action

Run once per folder with a new output path. This command observes the real consumer exit and gives it to the real checklist caller. Both write their own results. The historical policy accepts an identity-only saved comment. The maintainer note, full report, decision and `checklist-action.json` remain in `decision-out/`.

```sh
python3 - <<'PY'
from pathlib import Path
import subprocess, sys
from offline import witness

out = Path("decision-out")
args = [sys.executable, "decision.py", "--expect", "prepared/expected-request.json",
        "--bundle", "prepared/run-evidence.json", "--from-file", "prepared/destination.json",
        "--policy", "historical", "--out-dir", str(out)]
result = subprocess.run(args)
if not (out / "completion-decision.v1.json").is_file():
    raise SystemExit(4)
observed = witness(out, result.returncode)
print(observed)
raise SystemExit(observed["checklist_exit"])
PY
```

For a live destination replace `--from-file prepared/destination.json` with `--github-read` and use `--policy fresh`. `--require-exact-content` requires a checked destination-body digest. `--producer-origin provider` requires authenticated acquisition of the producer archives in the hosted path. Offline reports keep the local source boundary even when accompanied by a provider acquisition log. Use a new decision directory for each invocation.

## Saved response formats and time

The standalone verifier's saved identity example contains the exact comment ID, GitHub API URL, HTML link and issue URL. That suffices for identity-only comparison. For exact content supply the original complete `body`. The separate Tracevity CLI importer also requires the full response fields, including node ID, author identity, created/updated times and body. Try its labeled synthetic full response with an installed Tracevity CLI.

```sh
tracevity evidence github issue-comment --repo example/maintenance --issue-number 7 --comment-id 101 \
  --from-file fixtures/synthetic-full-comment.json --observed-at 2026-12-02T08:00:00Z \
  --out imported-comment.json
```

On a file import, `--observed-at` controls the timestamp assigned by the importer. It does not establish when GitHub returned the original bytes. GitHub's created/updated timestamps describe the comment itself. Preserve the independently recorded acquisition time, or its unknown age, in the provenance manifest.
