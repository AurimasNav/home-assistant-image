# syntax=docker/dockerfile:1
# Home Assistant with our custom integrations and their Python packages baked in,
# so a restart needs neither GitHub nor PyPI. components.yaml pins the integrations;
# the FROM line pins Home Assistant (tag + digest, Renovate bumps both).

FROM ghcr.io/home-assistant/home-assistant:2026.11.3@sha256:24e541ddae5818bf8eb27898b9ba00d0c344a655aa5097e9e9bd4b19356be847 AS base

# Fetch the integrations at their pinned commits / release hashes.
FROM base AS fetch
RUN apk add --no-cache git
COPY components.yaml scripts/fetch_components.py /build/
RUN python3 /build/fetch_components.py /build/components.yaml /out

FROM base
LABEL org.opencontainers.image.source="https://github.com/AurimasNav/home-assistant-image" \
      org.opencontainers.image.description="Home Assistant with pinned custom integrations and their requirements preinstalled"

ARG IMAGE_DIR=/opt/home-assistant-image
COPY --from=fetch /out/custom_components ${IMAGE_DIR}/custom_components
COPY --from=fetch /out/licenses ${IMAGE_DIR}/licenses
COPY --from=fetch /out/requirements.txt ${IMAGE_DIR}/requirements.txt

# Install the integrations' manifest requirements the way Home Assistant would at
# runtime (same constraints file, same index strategy), so it finds them already
# satisfied on start and never calls pip. No --upgrade: packages Home Assistant
# already ships stay as they are unless a requirement needs another version.
# A conflict with Home Assistant's pins fails the build here instead of a component
# failing to load later. The freezes and pip checks before/after feed check_image.py.
RUN set -e \
    && HA_PKG="$(python3 -c 'import homeassistant, os; print(os.path.dirname(homeassistant.__file__))')" \
    && uv pip freeze > ${IMAGE_DIR}/freeze-base.txt \
    && { uv pip check > ${IMAGE_DIR}/pipcheck-base.txt 2>&1 || true; } \
    && uv pip install \
        --index-strategy unsafe-first-match \
        --constraint "${HA_PKG}/package_constraints.txt" \
        -r ${IMAGE_DIR}/requirements.txt \
    && uv pip freeze > ${IMAGE_DIR}/freeze-image.txt \
    && python3 -m compileall -q ${IMAGE_DIR}/custom_components

COPY scripts/check_image.py ${IMAGE_DIR}/check_image.py

# Copies the baked integrations to /config/custom_components on every start
# (s6 cont-init, runs before Home Assistant). See the script header.
COPY rootfs /
RUN chmod 0755 /etc/cont-init.d/50-custom-components
