# Did this agent post the GitHub comment it promised?

[Check my workflow](https://tracevity.com/verify-comment/#workflow) · [Run the offline example](https://tracevity.com/verify-comment/#offline) · [Read the evidence on Tracevity](https://tracevity.com/verify-comment/#reports) · [Pinned GitHub reader](https://github.com/independent-product-lab/tracevity-github-effect-demo/blob/8acebd8acbda5ce1dddb72d3a9c0db079b6b1b3c/examples/gh-aw-comment-completion/reader/README.md) · [Raw evidence text](https://raw.githubusercontent.com/independent-product-lab/tracevity-github-effect-demo/8acebd8acbda5ce1dddb72d3a9c0db079b6b1b3c/examples/gh-aw-comment-completion/reader/evidence.txt)

The [Tracevity CLI on PyPI](https://pypi.org/project/tracevity/0.5.15/) is version **0.5.15**. Run `tracevity verify-comment` to print the trusted ZIP address and expected SHA-256 digest. The standalone **v1.3.3** comment kit works without installing the CLI.

Download the **release asset** and its checksum with Python 3.11 or newer available. The release ZIP contains the runnable command, native fixtures, generated reports and licenses.

```sh
release=https://github.com/independent-product-lab/tracevity-github-effect-demo/releases/download/gh-aw-comment-completion-v1.3.3
curl -fsSLO "$release/tracevity-comment-completion-v1.3.3.zip" &&
curl -fsSLO "$release/SHA256SUMS" &&
if command -v sha256sum >/dev/null; then sha256sum -c SHA256SUMS; else shasum -a 256 -c SHA256SUMS; fi &&
python3 -m zipfile -e tracevity-comment-completion-v1.3.3.zip . &&
cd tracevity-comment-completion-v1.3.3
```

For your own run, select the original Copilot tool call using the task assignment. The [supported producers and ID lookup](examples/gh-aw-comment-completion/README.md#find-the-original-request) cover the gh-aw 1.4.2 create-only profile and one reviewed Smoke Chroot lock compiled with gh-aw 1.4.5. The command reads a supported GitHub Actions run with an authenticated GitHub CLI. If the task supplied a marker, replace `--tool-call-id "$ORIGINAL_CALL_ID"` with `--marker "$ASSIGNED_MARKER"`.

```sh
python3 check_comment.py --run-url "${RUN_URL:?Set RUN_URL to your GitHub Actions run URL}" --tool-call-id "${ORIGINAL_CALL_ID:?Set ORIGINAL_CALL_ID from your independent task assignment}" --policy fresh --output checks
```

To see eligible original requests from the extracted bundle, set `RUN_URL` to your run and use `python3 check_comment.py --run-url "${RUN_URL:?Set RUN_URL}" --list-requests --output checks`. Discovery keeps the checklist open with exit 3 and zero destination reads when originals are available.

For a fully offline check, use the original evidence folder and a saved GitHub comment. This packaged example selects the result on `github/gh-aw-firewall` PR #12481.

```sh
python3 check_comment.py --evidence-dir fixtures --tool-call-id toolu_01YFchigJYZMB1qWT3BUf3JR --policy historical --output checks
```

On each invocation the final JSON line identifies the fresh output directory, note, verifier and policy exits, and separate checklist receipt. The command returns the witnessed checklist exit. [Supported inputs, permissions and recovery](examples/gh-aw-comment-completion/README.md) · [Separate CI job](examples/gh-aw-comment-completion/consumer/HANDOFF.md) · [First-party reference](https://tracevity.com/verify-comment/) · [Public corrections](https://github.com/independent-product-lab/tracevity-feedback)

## Immediate-write OpenTelemetry demo

<a href="https://tracevity.com/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/brand/tracevity-lockup-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset=".github/brand/tracevity-lockup-light.svg">
    <img alt="Tracevity home" src=".github/brand/tracevity-readme.png" width="160">
  </picture>
</a>

This public reference workflow exercises one exact path:

```text
MLflow Tracing 3.15.2
→ real OTLP HTTP/protobuf export
→ Tracevity loopback capture
→ real GitHub issue comments
→ Tracevity GitHub issue-comment evidence adapter v0.1
→ Inspect + deterministic HTML/Markdown report
→ broken and repaired Gate comparisons
```

It demonstrates a narrow but consequential result: the GitHub action can still happen and the OTLP can still be valid while a release loses the identifier needed to reconstruct the external effect.

### Start with the offline trace fixture

[Download the ZIP from GitHub](https://github.com/independent-product-lab/tracevity-github-effect-demo/releases/download/offline-fixture-v0.1/tracevity-offline-effect-v0.1.zip)
and [its SHA-256 checksum](https://github.com/independent-product-lab/tracevity-github-effect-demo/releases/download/offline-fixture-v0.1/SHA256SUMS).
The [offline bootstrap](offline/v0.1/README.md) shows one local Inspect command and the expected result. Its
[versioned JSON](offline/v0.1/bootstrap.json) provides the same download and checksum contract for scripts.
The fixture uses a synthetic OpenTelemetry trace and a separate destination record and requires no GitHub issue or workflow run.

To apply the check to an export you already have, follow the [own-trace quickstart](https://tracevity.com/quickstart/#capture).

### Run the public black-box workflow

1. Fork or clone this repository into a GitHub repository where Actions may comment on issues.
2. Create one issue and note its number.
3. Open **Actions → Public Tracevity GitHub-effect acceptance → Run workflow**.
4. Enter the issue number.
5. Download the workflow artifact after the job completes.

The historical immediate-write workflow pins `tracevity==0.5.10` for reproducibility from public PyPI and `mlflow-tracing==3.15.2`. It does not check out or access Tracevity's private source repository. Its only write authority is the repository-scoped `GITHUB_TOKEN`, with `contents: read` and `issues: write`. It runs only by explicit `workflow_dispatch`; untrusted fork pull requests never receive the write-enabled job.

## Expected outcomes

| Run | GitHub comment | Valid MLflow OTLP | Dedicated structured operation ID | Reconstruction | Gate |
| --- | --- | --- | --- | --- | --- |
| Baseline | created | yes | yes | external effect established to the declared assurance | baseline |
| Broken | created | yes | no | tool output contains the ID, but the structured association is missing | `FAIL_RECONSTRUCTION_REGRESSION` |
| Repaired | created | yes | yes | exact join restored | `PASS` |

In all three variants, the tool output includes `comment_id`. The broken variant omits `tracevity.external.operation.id`, the dedicated structured field used by this release check. Inspect evaluates record-to-span association. Request linkage was not evaluated. Gate checks for regression against a baseline. A pass can preserve the same evidence gap in both versions. The adapter acquisition is a provider API read, not cryptographic authenticity proof. TLS, ETag, and GitHub request identifiers do not make the record signed or independently verifiable.

## Command-specific network model

- `pip install` reads public PyPI.
- `tracevity capture otlp` listens only on `127.0.0.1`.
- `scripts/create_effect.py` performs the declared GitHub comment write.
- `tracevity evidence github issue-comment` performs one explicit read from `api.github.com`.
- `tracevity inspect`, `tracevity report render`, `tracevity traces list`, and `tracevity gate` make no network requests and contain no analytics.

The workflow uses no model API, Tracevity API, Tracevity secret, personal access token, hosted Inspector, or trace upload.

## Public evidence and privacy boundary

Each run exposes the real demo comments and retains its complete evidence bundle as a GitHub Actions artifact: captured OTLP, capture receipts, destination evidence envelopes, Reconstruction Reports, rendered HTML/Markdown, Gate inputs/reports, public object URLs, and SHA-256 digests. These are deliberately generated public demo artifacts, not customer production traces.

Never adapt this repository by posting private prompts, credentials, source code, logs, or production traces to a public issue or workflow artifact.

## Versions

- [Current Tracevity CLI](https://tracevity.com/cli/) `0.5.15`
- Standalone comment kit `v1.3.3`
- Historical immediate-write reference and engine compatibility version `0.5.10`
- MLflow Tracing: `3.15.2`
- OTLP HTTP exporter: `1.44.0`
- Inspection Manifest: `0.2`
- Trace Reconstruction Requirements: `0.3`
- Correlated Evidence Envelope: `0.2`
- Reconstruction Report: `0.2`
- Gate Suite / Gate Report: `0.2`
- GitHub issue-comment evidence adapter: `0.1`

The authoritative machine-readable quickstart is at <https://tracevity.com/machine/quickstarts/github-effect.json>.
