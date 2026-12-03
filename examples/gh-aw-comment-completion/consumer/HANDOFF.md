# Keep the assignment with the native producer

The sample producer assigns the PR and the first line of the requested comment before the agent writes its report. After the agent finishes, its selector reads the original native session. It emits a call ID only when a single original on that PR has the assigned first line. The selector does not query the destination.

Each attempt uploads one `tracevity-task-handoff-N` artifact containing `task-handoff.v1.json`. The file records the repository, PR, run ID, attempt, reviewed workflow path, revision, lock SHA-256, create operation, marker, selection status and original call ID when available. A failed or ambiguous selection leaves the call ID null. The artifact carries no destination comment ID.

The hosted reader first checks the reviewed workflow and run coordinates. It ties the named upload to the selector job and attempt, checks that step’s provider log for the exact artifact ID and SHA-256, checks the downloaded ZIP, and validates the closed JSON. If the logs or archive have expired, an independently known original call ID or preassigned selector can still identify the task. The verifier also requires the underlying native receipts.

The shared `verify-comment.md` job runs the official checker with the task-selected call ID or assigned marker, PR and reviewed producer lock. A separate runner downloads that invocation’s decision and verifies the job result, exit, invocation ID and decision digest before acting on its own checklist.

## Check a producer that already ran

Save the [standalone workflow](https://tracevity.com/downloads/comment-completion/v1.3.0/check-existing-comment.yml) into your repository as `.github/workflows/check-existing-comment.yml`. The same file is available in the release ZIP at `consumer/.github/workflows/check-existing-comment.yml` and from the [GitHub release mirror](https://github.com/independent-product-lab/tracevity-github-effect-demo/releases/download/gh-aw-comment-completion-v1.3.0/check-existing-comment.yml). Both jobs check out the verifier from the public example repository at the release commit.

Run it from the Actions tab with the producer’s run URL and the assigned PR. Supply the independent original call ID if your producer did not emit a trusted handoff. A run URL alone cannot identify which comment was promised. For a new producer lock, set `reviewed_lock_path` to the independently reviewed `.github/workflows/NAME.lock.yml` in your own repository at the workflow revision. The job reads that exact file and compares it to the compiled workflow used in the producer run. Known reviewed producer locks need no additional path.

You can also call the saved workflow from another Actions job after your producer finishes. Pass the same typed inputs under `with`. Give the calling job `actions: read`, `contents: read` and `issues: read`. The workflow uses the caller’s ephemeral token. Reading originals from a different private repository requires a separately authorized reader with access to that repository. A missing decision keeps the separate checklist open.

The local repository workflow with the same name checks out its own reviewed source. Use the published standalone file when installing it in another repository.
