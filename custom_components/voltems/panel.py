"""Sidebar panel registration.

The built bundle is served from two static routes registered once per HA run:

- ``STATIC_URL_PATH``        with long-lived cache headers (production),
- ``STATIC_URL_PATH + _dev`` without cache headers (``npm run dev``).

Which one the panel uses is decided on every config entry setup (dev marker file present or not),
so switching modes or picking up a new bundle only needs a config entry reload, not an HA restart.
The bundle hash is used as cache buster, so a redeploy of the same version never serves a stale
bundle.

The sidebar entry survives entry reloads (every saved setting reloads the entry): removing it,
even for a moment, makes the HA frontend leave the open panel for the default dashboard. It is
removed only when the integration is disabled or deleted (``__init__``).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.loader import async_get_integration
from homeassistant.util.hass_dict import HassKey

from .const import (
    DEV_MARKER,
    DOMAIN,
    FRONTEND_DIR,
    PANEL_BUNDLE,
    PANEL_ICON,
    PANEL_REQUIRE_ADMIN,
    PANEL_TITLE,
    PANEL_URL_PATH,
    PANEL_WEBCOMPONENT,
    STATIC_URL_PATH,
)

DEV_STATIC_URL_PATH = f"{STATIC_URL_PATH}_dev"

_STATIC_REGISTERED: HassKey[bool] = HassKey(f"{DOMAIN}_static_registered")
# Module URL of the registered sidebar entry: an entry reload with the same bundle keeps it.
_PANEL_MODULE: HassKey[str] = HassKey(f"{DOMAIN}_panel_module")


@dataclass(frozen=True, slots=True)
class BundleInfo:
    """Facts about the built panel bundle on disk."""

    digest: str
    dev_mode: bool


def frontend_dir() -> Path:
    """Return the directory holding the built panel bundle."""
    return Path(__file__).parent / FRONTEND_DIR


def read_bundle_info(directory: Path) -> BundleInfo | None:
    """Hash the bundle and detect dev mode. Blocking I/O, run in executor."""
    bundle = directory / PANEL_BUNDLE
    if not bundle.is_file():
        return None
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()[:12]
    return BundleInfo(digest=digest, dev_mode=(directory / DEV_MARKER).is_file())


def module_url(info: BundleInfo) -> str:
    """Build the panel module URL with a content-hash cache buster."""
    base = DEV_STATIC_URL_PATH if info.dev_mode else STATIC_URL_PATH
    return f"{base}/{PANEL_BUNDLE}?v={info.digest}"


async def async_register_panel(hass: HomeAssistant) -> None:
    """Serve the bundle and add the VoltEMS entry to the sidebar."""
    directory = frontend_dir()
    info = await hass.async_add_executor_job(read_bundle_info, directory)
    if info is None:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="panel_bundle_missing",
            translation_placeholders={"file": PANEL_BUNDLE},
        )

    if not hass.data.get(_STATIC_REGISTERED):
        await hass.http.async_register_static_paths(
            [
                StaticPathConfig(STATIC_URL_PATH, str(directory), cache_headers=True),
                StaticPathConfig(DEV_STATIC_URL_PATH, str(directory), cache_headers=False),
            ]
        )
        hass.data[_STATIC_REGISTERED] = True

    integration = await async_get_integration(hass, DOMAIN)
    url = module_url(info)
    registered = PANEL_URL_PATH in hass.data.get(frontend.DATA_PANELS, {})
    if registered and hass.data.get(_PANEL_MODULE) == url:
        return  # a reload with the same bundle: the open panel stays where it is
    if registered:
        # A new bundle (a deploy during development): replaced in the same step of the event
        # loop, so the frontend never sees the panel missing.
        frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_WEBCOMPONENT,
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        module_url=url,
        require_admin=PANEL_REQUIRE_ADMIN,
        config={"version": str(integration.version), "dev": info.dev_mode},
    )
    hass.data[_PANEL_MODULE] = url


def async_unregister_panel(hass: HomeAssistant) -> None:
    """Remove the sidebar entry. Static routes stay until HA restarts (aiohttp limitation)."""
    frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
    hass.data.pop(_PANEL_MODULE, None)
