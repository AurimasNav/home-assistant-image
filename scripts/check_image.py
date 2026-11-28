"""Image self-test, run inside the built image by CI (no network needed).

1. Every manifest requirement of every baked integration is satisfied, checked
   with Home Assistant's own homeassistant.util.package.is_installed: the same
   test it runs before calling pip, so a pass means it won't install anything.
2. Every module of every baked integration imports.
3. `uv pip check` reports nothing that the base image didn't already report.
4. Home Assistant's own requirement processing (loader + requirements manager)
   resolves every integration with pip replaced by a recorder, so any install
   attempt fails the check.
5. Prints which packages the requirement install added or changed versus the base.
6. Every baked Lovelace card is in place with its pinned sha256, and image_cards
   (which serves them) is in the startup copy list with its files.

Exit code 1 on any failure in 1-4 or 6.
"""

import hashlib
import importlib
import json
import os
import pkgutil
import subprocess
import sys
import traceback
from pathlib import Path

from homeassistant.util.package import is_installed

IMAGE_DIR = Path("/opt/home-assistant-image")


def freeze(name):
    lines = (IMAGE_DIR / name).read_text().splitlines()
    return dict(line.split("==", 1) for line in lines if "==" in line)


def resolve_with_home_assistant(domains):
    """Run Home Assistant's own requirement processing for every baked integration,
    with pip replaced by a recorder: any install attempt is a failure."""
    import asyncio
    import tempfile

    from homeassistant import loader, requirements
    from homeassistant.core import HomeAssistant
    from homeassistant.util import package

    attempts = []

    def no_pip(pkg, *args, **kwargs):
        attempts.append(pkg)
        return False

    package.install_package = no_pip
    requirements.pkg_util.install_package = no_pip

    async def run(config_dir):
        hass = HomeAssistant(config_dir)
        loader.async_setup(hass)
        out = []
        for domain in domains:
            try:
                integration = await requirements.async_get_integration_with_requirements(hass, domain)
                print(f"  ok   {domain}: version {integration.version}")
            except Exception as exc:  # noqa: BLE001 - report every component
                print(f"  FAIL {domain}: {exc!r}")
                out.append(f"{domain}: Home Assistant requirement processing failed")
        return out

    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "custom_components").symlink_to(IMAGE_DIR / "custom_components")
        failures = asyncio.run(run(tmp))
    for pkg in attempts:
        print(f"  FAIL Home Assistant would pip install {pkg}")
    if attempts:
        failures.append(f"Home Assistant would pip install: {', '.join(attempts)}")
    return failures


def check_cards(components):
    """Cards in www/ match the pins fetch_components.py recorded in cards.json, nothing
    unlisted is served, and the image_cards integration ships to /config with them."""
    failures = []
    www = IMAGE_DIR / "www"
    cards = json.loads((IMAGE_DIR / "cards.json").read_text())
    for name, meta in sorted(cards.items()):
        path = www / name
        if not path.is_file():
            print(f"  FAIL {name}: missing")
            failures.append(f"card {name}: missing from {www}")
            continue
        got = hashlib.sha256(path.read_bytes()).hexdigest()
        if got != meta["sha256"]:
            print(f"  FAIL {name}: sha256 {got}, pinned {meta['sha256']}")
            failures.append(f"card {name}: sha256 does not match the pin")
            continue
        licence = f"licenses/{meta['card']}.txt"
        if not (IMAGE_DIR / licence).is_file():
            licence = "no licence file"
        print(f"  ok   {name}: {meta['repo']} {meta['tag']} ({got[:12]}), {path.stat().st_size} bytes, {licence}")
    for path in sorted(www.iterdir()):
        if path.name not in cards:
            print(f"  FAIL {path.name}: in {www} but not in cards.json")
            failures.append(f"card {path.name}: not listed in cards.json")
    if not cards:
        print("  no cards")
        return failures
    src = IMAGE_DIR / "custom_components" / "image_cards"
    missing = [f for f in ("__init__.py", "manifest.json") if not (src / f).is_file()]
    if "image_cards" not in components or missing:
        print(f"  FAIL image_cards: in .components.json {'image_cards' in components}, missing files {missing}")
        failures.append("image_cards: not set up for the startup copy, the cards would not be served")
    else:
        print(f"  ok   image_cards: {components['image_cards']['ref']}, copied to /config at start")
    return failures


def main():
    components = json.loads((IMAGE_DIR / "custom_components" / ".components.json").read_text())
    failures = []

    print("== requirements (homeassistant.util.package.is_installed)")
    for domain, meta in sorted(components.items()):
        for req in meta["requirements"]:
            ok = is_installed(req)
            print(f"  {'ok  ' if ok else 'FAIL'} {domain}: {req}")
            if not ok:
                failures.append(f"{domain}: requirement {req} not satisfied")

    print("== imports")
    sys.path.insert(0, str(IMAGE_DIR))
    for domain in sorted(components):
        name = f"custom_components.{domain}"
        count = 0
        try:
            pkg = importlib.import_module(name)
            count = 1
            for mod in pkgutil.walk_packages(pkg.__path__, prefix=f"{name}."):
                importlib.import_module(mod.name)
                count += 1
            print(f"  ok   {domain}: {count} modules")
        except Exception:  # noqa: BLE001 - report every component
            print(f"  FAIL {domain} after {count} modules:\n{traceback.format_exc()}")
            failures.append(f"{domain}: import failed")

    print("== uv pip check (new issues versus the base image)")
    base = set((IMAGE_DIR / "pipcheck-base.txt").read_text().splitlines())
    now = subprocess.run(["uv", "pip", "check"], capture_output=True, text=True, check=False)
    new = [line for line in (now.stdout + now.stderr).splitlines() if line.strip() and line not in base]
    issue_lines = [line for line in new if not line.startswith(("Checked", "Using Python", "Found", "All installed"))]
    for line in issue_lines:
        print(f"  NEW  {line}")
    if issue_lines:
        failures.append(f"uv pip check: {len(issue_lines)} new issue line(s)")
    else:
        print("  none")

    print("== packages added or changed by the requirement install")
    before, after = freeze("freeze-base.txt"), freeze("freeze-image.txt")
    changed = [f"  ~ {p} {before[p]} -> {v}" for p, v in sorted(after.items()) if p in before and before[p] != v]
    added = [f"  + {p} {v}" for p, v in sorted(after.items()) if p not in before]
    print("\n".join(changed + added) or "  none")

    print("== Home Assistant requirement processing (pip install trapped)")
    failures += resolve_with_home_assistant(sorted(components))

    print("== Lovelace cards (sha256 against the pins in cards.json)")
    failures += check_cards(components)

    if failures:
        print("\nFAILED:\n  " + "\n  ".join(failures))
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    # Home Assistant's import side effects can leave non-daemon threads behind.
    os._exit(code)
