"""Serve the Lovelace cards baked into the image and load them in every frontend.

The cards (components.yaml, fetched by fetch_components.py) live in the image, not
in /config/www, so a restart needs neither GitHub nor a hand-copied file, and
YAML dashboards need no `resources:` entry. Home Assistant serves static paths
with month-long cache headers, so every card URL carries the start of its sha256:
a bumped card gets a new URL instead of browsers keeping the old one.

Enable with `image_cards:` in configuration.yaml.
"""

import json
import logging
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

DOMAIN = "image_cards"
URL_PATH = "/image-cards"
IMAGE_DIR = Path("/opt/home-assistant-image")
WWW_DIR = IMAGE_DIR / "www"
CARDS_MANIFEST = IMAGE_DIR / "cards.json"

CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)

_LOGGER = logging.getLogger(__name__)


def _baked_cards() -> dict[str, str]:
    """File name -> sha256 of every card in the manifest whose file is present."""
    manifest = json.loads(CARDS_MANIFEST.read_text())
    cards = {}
    for name, meta in manifest.items():
        if (WWW_DIR / name).is_file():
            cards[name] = meta["sha256"]
        else:
            _LOGGER.warning("%s is listed in %s but missing, not loading it", WWW_DIR / name, CARDS_MANIFEST)
    return cards


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register /image-cards and add every baked card to the frontend."""
    try:
        cards = await hass.async_add_executor_job(_baked_cards)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        # Not an image build with cards (or a broken one): say so, keep Home Assistant up.
        _LOGGER.warning("No baked cards to serve: %s", exc)
        return True
    if not cards:
        _LOGGER.warning("No baked cards to serve: %s lists none that exist in %s", CARDS_MANIFEST, WWW_DIR)
        return True

    await hass.http.async_register_static_paths([StaticPathConfig(URL_PATH, str(WWW_DIR), cache_headers=True)])
    # The frontend keeps these URLs in a set, so load order between cards isn't defined.
    for name, sha256 in cards.items():
        add_extra_js_url(hass, f"{URL_PATH}/{name}?v={sha256[:12]}")
    return True
