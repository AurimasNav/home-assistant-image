# home-assistant-image

Home Assistant with our custom integrations, their Python packages and the Lovelace
cards our dashboards use baked in. A restart needs neither GitHub nor PyPI. Deployed by
[AurimasNav/k8s-at-home](https://github.com/AurimasNav/k8s-at-home) (`gitops/home-assistant`).

**The repo is public, the image is private:** the repo holds only pins and our own code.
The image contains the integrations themselves, and Mammotion-HA had no licence up to the
version pinned here, so it can't be republished.

## What is in it

- `Dockerfile`: the official `ghcr.io/home-assistant/home-assistant` image, pinned by tag and digest.
- `components.yaml`: the integrations and cards, each pinned to immutable content (a commit
  SHA, or a release asset's sha256). `scripts/fetch_components.py` fetches them at build time
  and fails the build when a tag no longer points at its pinned commit or a hash doesn't match.
- Their `manifest.json` requirements, installed at build time with Home Assistant's own
  constraints file and index strategy, so Home Assistant finds them satisfied and never calls pip.
- `rootfs/etc/cont-init.d/50-custom-components`: runs at every container start before Home
  Assistant and copies the baked integrations to `/config/custom_components` (Home Assistant
  only loads custom integrations from the config dir). It only touches the domains this image
  ships, replaces one only when its pin changed (atomic swap), and never blocks Home Assistant.
- `custom_components/image_cards`: our own integration, which serves the baked cards and loads
  them in every browser (see [Lovelace cards](#lovelace-cards)). It ships through the same
  startup copy, pinned by a hash of its files.
- Upstream licence files, where the repo has one: `/opt/home-assistant-image/licenses/`.

## CI (`.github/workflows/build.yaml`)

Every PR and every push to main:

1. builds the image;
2. `scripts/check_image.py`, offline inside the image: every requirement satisfied (Home
   Assistant's own `is_installed`), every integration module imports, Home Assistant's
   requirement processing resolves every integration with pip trapped, no new `uv pip check`
   issues, every card file matches its pinned sha256 and `image_cards` is set up for the
   startup copy;
3. `scripts/start_test.sh`: starts the image twice with no network and a `/config` holding only
   a `configuration.yaml` (`default_config:` and `image_cards:`) and a finished onboarding.
   The first start must install every integration, the second must find them all in place,
   and Home Assistant must answer on :8123 both times without trying to install a package.
   After each start every card must come back from `/image-cards/<card>.js` with its pinned
   sha256, the frontend page must import it as `/image-cards/<card>.js?v=<hash>`, and
   `image_cards` must log no errors.

A push to main then publishes `ghcr.io/aurimasnav/home-assistant-image:<HA version>.<run number>`.
Renovate in k8s-at-home picks up the new tag.

## Updates

Renovate bumps Home Assistant (tag + digest) and each integration and card (tag + commit, or
version + sha256) here. Minor and patch updates merge themselves when CI is green. Two kinds wait
for a human: ignitis_energysmart, which tracks a branch of our fork by commit, and cards, because CI
only checks a card's bytes, not that the dashboards still render with it.

## Adding an integration

Add an entry to `components.yaml` (copy one of the same `source` type: `github` for a repo
with `custom_components/<domain>/`, `release` for a release zip of that folder) with its tag
and the commit or sha256, then open a PR. Check the repo's licence first.

Our own integrations live in this repo under `custom_components/<domain>/` and use
`source: local` with a `path:`. Their pin is a hash of their files (without `__pycache__`),
computed at build time, so any code change reinstalls them on the next start.

## Lovelace cards

Our dashboards are YAML-mode files in k8s-at-home, and some use custom cards (e.g.
`custom:apexcharts-card`). A card is one JavaScript file, too big for a ConfigMap
(apexcharts-card is 1.6 MB), and it has to be there on a restart without GitHub, so the image
carries it: `fetch_components.py` puts every `card:` entry of `components.yaml` in
`/opt/home-assistant-image/www/<card>.js` and lists it with its sha256 in
`/opt/home-assistant-image/cards.json`.

The `image_cards` integration serves that directory at `/image-cards/` and adds every card to
the frontend (`frontend.add_extra_js_url`), so every browser loads it on every dashboard and no
`resources:` entry is needed. The URL is `/image-cards/<card>.js?v=<first 12 hex digits of the
sha256>`: Home Assistant serves static files, `/local` included, with a 31-day cache header, so
a card bumped under an unchanged URL would stay stale in browsers for a month. The query string
changes with the content, so a bump is picked up on the next page load.

Enable it in Home Assistant's `configuration.yaml` (it takes no options):

```yaml
image_cards:
```

Then use the card in a YAML dashboard like any custom card:

```yaml
- type: custom:apexcharts-card
  graph_span: 24h
  series:
    - entity: sensor.outdoor_temperature
```

**Adding a card:** add a `card:` entry to `components.yaml` (copy the apexcharts-card one): the
release tag, the asset (one `.js` file) and its sha256 (`gh release download <tag> -R <repo>
-p <asset>` and `sha256sum`). Keep the `# renovate:` comment directly above `tag:`, `asset:`
and `sha256:`, so Renovate bumps the tag and hash together like the release integrations. Check
the licence; the repo's licence file at the tag lands in `licenses/<card>.txt`. Cards that need
more than one file aren't supported.
