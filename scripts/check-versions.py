"""Check the recommended CLI and comment kit against published, read-only artifacts."""
import hashlib
import json
from pathlib import Path
import re
import urllib.request

root = Path(__file__).resolve().parents[1]
readme = (root / "README.md").read_text()
start = readme.split("## ", 1)[0]
offline = root / "offline/v0.1"
version = json.loads((offline / "bootstrap.json").read_text())["cli"].split("==")[1]
assert re.fullmatch(r"\d+\.\d+\.\d+", version)
assert f"**{version}**" in start
assert f"project/tracevity/{version}/" in start
assert f"[Current Tracevity CLI](https://tracevity.com/cli/) `{version}`" in readme
assert f"tracevity=={version}" in (offline / "README.md").read_text()
kit = re.search(r"standalone \*\*(v\d+\.\d+\.\d+)\*\*", start).group(1)
assert set(re.findall(r"comment-completion-(v\d+\.\d+\.\d+)", readme)) == {kit}
assert f"Standalone comment kit `{kit}`" in readme


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "TracevityReleaseCheck/1.0"})
    with urllib.request.urlopen(req, timeout=30) as response:
        assert response.status == 200
        return response.read(16 * 1024 * 1024)


assert json.loads(fetch("https://pypi.org/pypi/tracevity/json"))["info"]["version"] == version
release = "https://github.com/independent-product-lab/tracevity-github-effect-demo/releases/download/"
prefix = release + "gh-aw-comment-completion-" + kit + "/"
filename = f"tracevity-comment-completion-{kit}.zip"
digest = hashlib.sha256(fetch(prefix + filename)).hexdigest()
assert [digest, filename] in [row.split() for row in fetch(prefix + "SHA256SUMS").decode().splitlines()]
print(f"Public installation instructions match CLI {version} and verified kit {kit}.")
