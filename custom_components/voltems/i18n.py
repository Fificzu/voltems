"""Backend i18n for texts that Home Assistant does not render itself.

Push notifications, status summaries built in code etc. Templates live in
``translations/<lang>.json``: free-form texts under the ``common`` category (flat slug keys, which
keeps the file valid against hassfest's strings schema), and existing labels can be reused from any
other category (e.g. field labels from ``config``). Texts HA renders itself (config flow, entity
names, exceptions) never go through this module.
"""

from __future__ import annotations

import logging
from typing import Final

from homeassistant.core import HomeAssistant
from homeassistant.helpers.translation import async_get_translations

from .const import BASE_LANGUAGE, DOMAIN

_LOGGER = logging.getLogger(__name__)

CATEGORY: Final = "common"


def full_key(key: str, category: str = CATEGORY) -> str:
    """Return HA's flattened translation key."""
    return f"component.{DOMAIN}.{category}.{key}"


def interpolate(template: str, params: dict[str, object]) -> str:
    """Substitute ``{name}`` placeholders. Missing params stay visible instead of raising."""

    class _Keep(dict[str, object]):
        def __missing__(self, name: str) -> str:
            return "{" + name + "}"

    return template.format_map(_Keep(params))


async def async_lookup(hass: HomeAssistant, category: str, key: str) -> str | None:
    """Raw template for ``key`` in the HA UI language, falling back to the base language."""
    for language in dict.fromkeys((hass.config.language, BASE_LANGUAGE)):
        strings = await async_get_translations(hass, language, category, [DOMAIN])
        if (template := strings.get(full_key(key, category))) is not None:
            return template
    return None


async def async_t(hass: HomeAssistant, key: str, **params: object) -> str:
    """Translate a ``common`` key. A missing key is logged and returned as-is (visible)."""
    template = await async_lookup(hass, CATEGORY, key)
    if template is None:
        _LOGGER.warning("Missing translation key: %s", key)
        return key
    return interpolate(template, params)
