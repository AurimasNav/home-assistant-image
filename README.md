# home-assistant-image

Home Assistant with our custom integrations and their Python packages baked in.
A restart needs neither GitHub nor PyPI. Deployed by
[AurimasNav/k8s-at-home](https://github.com/AurimasNav/k8s-at-home) (`gitops/home-assistant`).

**Private on purpose:** two of the integrations (Mammotion-HA, hass-eso) have no
licence, so their code can't be republished.

## What is in it

- `Dockerfile`: the official `ghcr.io/home-assistant/home-assistant` image, pinned by tag and digest.
- `components.yaml`: the integrations, each pinned to immutable content (a commit SHA, or a
  release zip's sha256). `scripts/fetch_components.py` fetches them at build time and fails
  the build when a tag no longer points at its pinned commit or a hash doesn't match.
- Their `manifest.json` requirements, installed at build time with Home Assistant's own
  constraints file and index strategy, so Home Assistant finds them satisfied and never calls pip.
- `rootfs/etc/cont-init.d/50-custom-components`: runs at every container start before Home
  Assistant and copies the baked integrations to `/config/custom_components` (Home Assistant
  only loads custom integrations from the config dir). It only touches the domains this image
  ships, replaces one only when its pin changed (atomic swap), and never blocks Home Assistant.
- Upstream licence files, where the repo has one: `/opt/home-assistant-image/licenses/`.

## CI (`.github/workflows/build.yaml`)

Every PR and every push to main:

1. builds the image;
2. `scripts/check_image.py`, offline inside the image: every requirement satisfied (Home
   Assistant's own `is_installed`), every integration module imports, Home Assistant's
   requirement processing resolves every integration with pip trapped, no new `uv pip check`
   issues;
3. `scripts/start_test.sh`: starts the image twice with no network and an empty `/config`.
   The first start must install every integration, the second must find them all in place,
   and Home Assistant must answer on :8123 both times without trying to install a package.

A push to main then publishes `ghcr.io/aurimasnav/home-assistant-image:<HA version>.<run number>`.
Renovate in k8s-at-home picks up the new tag.

## Updates

Renovate bumps Home Assistant (tag + digest) and each integration (tag + commit, or version +
sha256) here. Minor and patch updates merge themselves when CI is green. hass-eso has no
releases and tracks `main` by commit; those PRs wait for a human.

## Adding an integration

Add an entry to `components.yaml` (copy one of the same `source` type: `github` for a repo
with `custom_components/<domain>/`, `release` for a release zip of that folder) with its tag
and the commit or sha256, then open a PR. Check the repo's licence first.
