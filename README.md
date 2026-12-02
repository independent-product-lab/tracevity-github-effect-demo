# Did this agent post the GitHub comment it promised?

[Run the offline check](https://tracevity.com/verify-comment/#offline) · [Check my workflow](https://tracevity.com/verify-comment/#workflow) · [Read a report without running code](https://tracevity.com/verify-comment/#reports)

From a new directory, download and verify the v1.2.0 bundle. Once acquired, the replay uses Python 3.11+ and runs offline.

```sh
work=$(mktemp -d) && cd "$work" &&
curl -fsSLO https://tracevity.com/downloads/comment-completion/v1.2.0/tracevity-comment-completion-v1.2.0.zip &&
curl -fsSLO https://tracevity.com/downloads/comment-completion/v1.2.0/SHA256SUMS &&
shasum -a 256 -c SHA256SUMS &&
python3 -m zipfile -e tracevity-comment-completion-v1.2.0.zip . &&
python3 tracevity-comment-completion-v1.2.0/offline.py --out-dir results
```

For the selected gh-aw request on PR #12481, the supplied saved result comment `7328836108` permits a historical checklist item to advance. The same report leaves an item requiring current visibility open. Substituting the status comment `7328433959` yields `WRONG_COMMENT` and keeps the item open. Inspect `results/witnessed-actions.json` for the verifier, consumer and next-job exits and state. [Verifier source and fixture licenses](examples/gh-aw-comment-completion/) · [GitHub release mirror](https://github.com/independent-product-lab/tracevity-github-effect-demo/releases/tag/gh-aw-comment-completion-v1.2.0)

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

The workflow installs `tracevity==0.5.10` from public PyPI and `mlflow-tracing==3.15.2`. It does not check out or access Tracevity's private source repository. Its only write authority is the repository-scoped `GITHUB_TOKEN`, with `contents: read` and `issues: write`. It runs only by explicit `workflow_dispatch`; untrusted fork pull requests never receive the write-enabled job.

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

- Tracevity CLI: `0.5.10`
- MLflow Tracing: `3.15.2`
- OTLP HTTP exporter: `1.44.0`
- Inspection Manifest: `0.2`
- Trace Reconstruction Requirements: `0.3`
- Correlated Evidence Envelope: `0.2`
- Reconstruction Report: `0.2`
- Gate Suite / Gate Report: `0.2`
- GitHub issue-comment evidence adapter: `0.1`

The authoritative machine-readable quickstart is at <https://tracevity.com/machine/quickstarts/github-effect.json>.
