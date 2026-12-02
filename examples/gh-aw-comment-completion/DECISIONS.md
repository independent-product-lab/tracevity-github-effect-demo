# Apply a completion decision to a checklist

Select the original request and policy before running the check. For a current release item, require a fresh GitHub observation. The default policy requires that observation. A saved report may be sufficient for a historical item. The same saved evidence can therefore advance one item and leave the other open.

## Run the offline handoff

Use Python 3.11 or later from the example directory. Choose a new output directory for each invocation.

```sh
python3 offline.py --out-dir first-check
```

The first case uses a saved, sanitized record of comment 7328836108 on PR 12481. Only the destination changes in the second case, to real status comment 7328433959 on the same PR. The last case applies a second, predeclared policy to the first verifier process and report.

| Folder | Verifier exit | Consumer exit | Separate checklist process |
| --- | ---: | ---: | --- |
| saved | 0 | 0 | ADVANCE, state ADVANCED, exit 0 |
| wrong | 2 | 2 | INVESTIGATE, state OPEN, exit 2 |
| pending | 3 | 3 | RECHECK once after the producer finishes, state OPEN, exit 3 |
| terminal-missing | 3 | 3 | INVESTIGATE missing receipts, state OPEN, exit 3 |
| saved-requires-fresh | 0 | 3 | INVESTIGATE the missing GitHub observation, state OPEN, exit 3 |

Each folder contains the unchanged v1 evaluator report, its detailed summary, a one-sentence handoff and next step in `note.md`, a separate decision and an invocation receipt. `checklist-action.json` and `release-checklist.json` record what the second process actually did. An overall exit 0 from the example means every expected action and individual exit matched.

## Run a single case

With prepared original inputs and a trusted expectation, run the same decision consumer. Use `--github-read` for an explicit GET to the receipt-selected comment. For a saved case, use `--from-file saved-comment.json`. The destination switch and policy are independent. The observed process exit belongs to this single case.

```sh
python3 decision.py --expect expected-request.json --bundle run-evidence.json \
  --from-file saved-comment.json --policy historical --out-dir history-check
```

Use `--require-exact-content` when the task predeclares a destination `body_sha256`. This is a byte-for-byte check including footers and newlines. A `request_body_sha256` selects the original request. Use `--producer-origin provider` when the item also requires direct, scoped acquisition of the original GitHub Actions artifacts by the hosted adapter. Imported files with archive digests retain their local origin. A fresh destination GET confirms visibility at the recorded read time and leaves the origin of any supplied local receipts unchanged. A saved observation with unknown acquisition time cannot meet the fresh policy.

The shared workflow's `verify_comment` job runs the same consumer under a fresh-observation and provider-origin policy. It preserves the verifier's actual exit even if a valid report was written before a later write error. Its separate `release_checklist` job requires the upstream job to succeed, `advance_allowed == 'true'`, and `consumer_exit == '0'` before advancing. Its diagnostic path records a held checklist after failures or skipped inputs. The local equivalent below runs the actual consumer and then passes its observed exit, decision digest and invocation ID to the separate checklist program. Supply a fresh directory.

```sh
python3 - <<'PY'
from pathlib import Path
import subprocess
import sys
from offline import witness

out = Path("one-release-item")
run = subprocess.run([
    sys.executable, "decision.py", "--expect", "expected-request.json",
    "--bundle", "run-evidence.json", "--from-file", "saved-comment.json",
    "--policy", "historical", "--out-dir", str(out)
], check=False)
observed = witness(out, run.returncode)
print(observed)
sys.exit(observed["checklist_exit"])
PY
```

Treat the decision and outputs as artifacts from the trusted producing job. A copied JSON report or note alone records someone else's observation. It supplies no new process exit or live authorization. The full evaluator schema and separate decision schema are in this directory. The handoff assumes a caller-controlled output directory and trusted checkout. A checksum identifies captured bytes.
