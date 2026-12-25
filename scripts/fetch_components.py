"""Fetch the pinned custom integrations and cards from components.yaml (image build step).

Usage: python3 fetch_components.py <components.yaml> <out dir>

Writes <out>/custom_components/<domain>/ for every integration entry, plus
<out>/requirements.txt (every manifest `requirements` line),
<out>/licenses/<domain>.txt (the upstream repo's licence file, when it has one)
and <out>/custom_components/.components.json (what was installed, used by the
startup copy as its version marker).

Card entries (`card:` instead of `domain:`) become <out>/www/<card>.js, listed
with their sha256 in <out>/cards.json for the image_cards integration, with
<out>/licenses/<card>.txt from the repo at the release tag.

Source checkouts are fetched by commit SHA and checked against it; for a
`tag` entry the tag must still point at that commit. Release assets are checked
against their sha256. Any mismatch fails the build. `source: local` entries are
this repo's own integrations, pinned by a hash of their files so the startup
copy replaces them whenever their code changes.
"""

import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.error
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


def release_asset(entry):
    repo, tag, asset, want = entry["repo"], entry["tag"], entry["asset"], entry["sha256"].lower()
    url = f"https://github.com/{repo}/releases/download/{tag}/{asset}"
    with urllib.request.urlopen(url, timeout=120) as resp:
        data = resp.read()
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise SystemExit(f"{url}: sha256 {got}, pinned {want}")
    return url, data


def fetch_release(entry, dest, licence_dir):
    url, data = release_asset(entry)
    dest.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            if not (dest / name).resolve().is_relative_to(dest.resolve()):
                raise SystemExit(f"{url}: unsafe path {name}")
        zf.extractall(dest)


def fetch_local(entry, dest, base):
    """Copy one of this repo's own integrations; returns a hash of its files."""
    shutil.copytree(base / entry["path"], dest, ignore=shutil.ignore_patterns("__pycache__"))
    tree = hashlib.sha256()
    for path in sorted(p for p in dest.rglob("*") if p.is_file()):
        tree.update(f"{path.relative_to(dest).as_posix()}\0{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return tree.hexdigest()


def fetch_licence(repo, tag, dest):
    """The repo's licence file at the release tag (the release assets don't carry one)."""
    for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "COPYING"):
        try:
            with urllib.request.urlopen(f"https://raw.githubusercontent.com/{repo}/{tag}/{name}", timeout=60) as resp:
                dest.write_bytes(resp.read())
            return name
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
    return None


def fetch_card(entry, www, licence_dir):
    """A single-file Lovelace card (a release .js asset); returns its cards.json entry."""
    card, asset = entry["card"], entry["asset"]
    if entry["source"] != "release" or not asset.endswith(".js"):
        raise SystemExit(f"{card}: cards must be `source: release` with a single .js asset")
    _, data = release_asset(entry)
    name = f"{card}.js"
    (www / name).write_bytes(data)
    licence = fetch_licence(entry["repo"], entry["tag"], licence_dir / f"{card}.txt")
    print(f"card {card}: {entry['repo']} {entry['tag']} ({entry['sha256'][:12]}), {len(data)} bytes -> www/{name}, "
          f"licence {licence or 'none upstream'}")
    return name, {"card": card, "repo": entry["repo"], "tag": entry["tag"], "asset": asset, "sha256": entry["sha256"].lower()}


def main():
    spec, out = Path(sys.argv[1]), Path(sys.argv[2])
    entries = yaml.safe_load(spec.read_text())
    root = out / "custom_components"
    root.mkdir(parents=True)
    licence_dir = out / "licenses"
    licence_dir.mkdir(parents=True)
    www = out / "www"
    www.mkdir(parents=True)
    installed, requirements, cards = {}, [], {}
    for entry in entries:
        if "card" in entry:
            name, meta = fetch_card(entry, www, licence_dir)
            if name in cards:
                raise SystemExit(f"{entry['card']}: listed twice")
            cards[name] = meta
            continue
        domain = entry["domain"]
        dest = root / domain
        if entry["source"] == "local":
            pin = fetch_local(entry, dest, spec.parent)
            repo, ref = entry["path"], f"local@{pin[:12]}"
        else:
            {"github": fetch_github, "release": fetch_release}[entry["source"]](entry, dest, licence_dir)
            pin = entry.get("commit") or entry["sha256"]
            repo, ref = entry["repo"], entry.get("tag") or entry.get("branch")
        manifest = json.loads((dest / "manifest.json").read_text())
        if manifest.get("domain") != domain:
            raise SystemExit(f"{domain}: manifest says domain {manifest.get('domain')!r}")
        reqs = manifest.get("requirements") or []
        # exact versions from components.yaml narrow the manifest's open ranges
        requirements += reqs + entry.get("pins", [])
        installed[domain] = {
            "repo": repo,
            "ref": ref,
            "pin": pin,
            "manifest_version": manifest.get("version"),
            "requirements": reqs,
        }
        files = sum(1 for p in dest.rglob("*") if p.is_file())
        print(f"{domain}: {repo} {ref} ({pin[:12]}), "
              f"version {manifest.get('version')}, {files} files, requirements {reqs}")
    (root / ".components.json").write_text(json.dumps(installed, indent=2, sort_keys=True) + "\n")
    (out / "requirements.txt").write_text("".join(f"{r}\n" for r in requirements))
    (out / "cards.json").write_text(json.dumps(cards, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
