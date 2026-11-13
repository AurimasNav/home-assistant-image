"""Fetch the pinned custom integrations from components.yaml (image build step).

Usage: python3 fetch_components.py <components.yaml> <out dir>

Writes <out>/custom_components/<domain>/ for every entry, plus
<out>/requirements.txt (every manifest `requirements` line),
<out>/licenses/<domain>.txt (the upstream repo's licence file, when it has one)
and <out>/custom_components/.components.json (what was installed, used by the
startup copy as its version marker).

Source checkouts are fetched by commit SHA and checked against it; for a
`tag` entry the tag must still point at that commit. Release zips are checked
against their sha256. Any mismatch fails the build.
"""

import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import yaml


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def tag_commit(repo, tag):
    """Commit a tag points at (peels annotated tags), via ls-remote."""
    out = git("ls-remote", "--tags", f"https://github.com/{repo}", f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}")
    refs = dict(reversed(line.split("\t")) for line in out.splitlines())
    sha = refs.get(f"refs/tags/{tag}^{{}}") or refs.get(f"refs/tags/{tag}")
    if not sha:
        raise SystemExit(f"{repo}: tag {tag} not found")
    return sha


def fetch_github(entry, dest, licence_dir):
    repo, commit, domain = entry["repo"], entry["commit"], entry["domain"]
    if "tag" in entry:
        actual = tag_commit(repo, entry["tag"])
        if actual != commit:
            raise SystemExit(f"{repo}: tag {entry['tag']} points at {actual}, pinned {commit}")
    with tempfile.TemporaryDirectory() as tmp:
        git("init", "-q", tmp)
        git("fetch", "-q", "--depth", "1", f"https://github.com/{repo}", commit, cwd=tmp)
        git("checkout", "-q", "FETCH_HEAD", cwd=tmp)
        head = git("rev-parse", "HEAD", cwd=tmp)
        if head != commit:
            raise SystemExit(f"{repo}: fetched {head}, pinned {commit}")
        src = Path(tmp, "custom_components", domain)
        if not src.is_dir():
            raise SystemExit(f"{repo}@{commit}: no custom_components/{domain}")
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__"))
        licences = sorted(p for p in Path(tmp).iterdir() if p.is_file() and p.name.upper().startswith(("LICENSE", "LICENCE", "COPYING")))
        if licences:
            licence_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(licences[0], licence_dir / f"{domain}.txt")


def fetch_release(entry, dest, licence_dir):
    repo, tag, asset, want = entry["repo"], entry["tag"], entry["asset"], entry["sha256"].lower()
    url = f"https://github.com/{repo}/releases/download/{tag}/{asset}"
    with urllib.request.urlopen(url, timeout=120) as resp:
        data = resp.read()
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise SystemExit(f"{url}: sha256 {got}, pinned {want}")
    dest.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            if not (dest / name).resolve().is_relative_to(dest.resolve()):
                raise SystemExit(f"{url}: unsafe path {name}")
        zf.extractall(dest)


def main():
    spec, out = Path(sys.argv[1]), Path(sys.argv[2])
    entries = yaml.safe_load(spec.read_text())
    root = out / "custom_components"
    root.mkdir(parents=True)
    licence_dir = out / "licenses"
    licence_dir.mkdir(parents=True)
    installed, requirements = {}, []
    for entry in entries:
        domain = entry["domain"]
        dest = root / domain
        {"github": fetch_github, "release": fetch_release}[entry["source"]](entry, dest, licence_dir)
        manifest = json.loads((dest / "manifest.json").read_text())
        if manifest.get("domain") != domain:
            raise SystemExit(f"{domain}: manifest says domain {manifest.get('domain')!r}")
        reqs = manifest.get("requirements") or []
        requirements += reqs
        pin = entry.get("commit") or entry["sha256"]
        installed[domain] = {
            "repo": entry["repo"],
            "ref": entry.get("tag") or entry.get("branch"),
            "pin": pin,
            "manifest_version": manifest.get("version"),
            "requirements": reqs,
        }
        files = sum(1 for p in dest.rglob("*") if p.is_file())
        print(f"{domain}: {entry['repo']} {installed[domain]['ref']} ({pin[:12]}), "
              f"version {manifest.get('version')}, {files} files, requirements {reqs}")
    (root / ".components.json").write_text(json.dumps(installed, indent=2, sort_keys=True) + "\n")
    (out / "requirements.txt").write_text("".join(f"{r}\n" for r in requirements))


if __name__ == "__main__":
    main()
