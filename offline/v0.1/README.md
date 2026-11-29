# Verify one synthetic tool call offline

1. In a clean directory, use Python 3.11–3.14 and install `tracevity==0.5.10` from [PyPI](https://pypi.org/project/tracevity/0.5.10/), preferably in an isolated environment.
2. Download the [fixture ZIP](https://github.com/independent-product-lab/tracevity-github-effect-demo/releases/download/offline-fixture-v0.1/tracevity-offline-effect-v0.1.zip) and the [checksum](https://github.com/independent-product-lab/tracevity-github-effect-demo/releases/download/offline-fixture-v0.1/SHA256SUMS). Verify the ZIP with `sha256sum -c SHA256SUMS` or `shasum -a 256 -c SHA256SUMS` on macOS.
3. Extract the ZIP. From the `tracevity-offline-effect-v0.1` directory, run:

```sh
tracevity inspect --manifest matched/manifest.json --requirements requirements.json --evidence destination-evidence.json --out matched-report.json
```

Expect exit `0`, requirement result `REQUIREMENTS_SATISFIED`, and external-effect state `ESTABLISHED`. Inspect writes a local report. Setup downloads require network access. Inspect itself runs offline and sends no trace data.

## Apply the same check to one operation

Open the tool span in your existing OpenTelemetry export and note its `gen_ai.tool.call.id`. Find that same value in an independently recorded event at the destination, such as a sandbox audit record. In the fixture both values are `synthetic-call-002`. The trace ID selects the trace, and the tool-call ID joins the operation to the separate record. If your destination never recorded a shared operation ID, the join is still unproven. Follow the [local own-trace instructions](https://tracevity.com/quickstart/#capture) to declare your export and evidence format.

This fixture establishes a synthetic effect under its declared requirement. MCP conformance, authorization, trace retention, and settlement require their own evidence.

Scripts can read the [pinned bootstrap JSON](bootstrap.json) for the URLs, digest, input paths, command, and expected result.
