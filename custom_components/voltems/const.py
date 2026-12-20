"""Constants for the VoltEMS integration."""

from __future__ import annotations

from typing import Final
from zoneinfo import ZoneInfo

DOMAIN: Final = "voltems"

# Only language shipped in v1. Used as fallback when the HA UI language has no translation.
BASE_LANGUAGE: Final = "pl"

# ── Panel ────────────────────────────────────────────────────────────────
PANEL_URL_PATH: Final = "voltems"
PANEL_WEBCOMPONENT: Final = "voltems-panel"
PANEL_TITLE: Final = "VoltEMS"  # brand name, intentionally not translated
PANEL_ICON: Final = "mdi:home-lightning-bolt"
PANEL_REQUIRE_ADMIN: Final = True

# URL prefix under which the built panel bundle directory is served.
STATIC_URL_PATH: Final = "/voltems_static"
FRONTEND_DIR: Final = "frontend"
PANEL_BUNDLE: Final = "voltems-panel.js"

# Presence of this file in FRONTEND_DIR switches the panel to dev mode (no cache headers).
# Uploaded by `npm run dev`, removed by `npm run deploy`.
DEV_MARKER: Final = ".dev"

# ── Config entry options (D-024) ─────────────────────────────────────────
OPT_INVERTER: Final = "inverter"
OPT_BATTERY: Final = "battery"
OPT_TARIFF: Final = "tariff"
OPT_SELL: Final = "sell"
OPT_SOLCAST: Final = "solcast"
OPT_DYNAMIC: Final = "dynamic_price"
OPT_INSTALLATION: Final = "installation"
OPT_PROFILES: Final = "profiles"
OPT_MODE: Final = "mode"
OPT_AUTO: Final = "auto"
OPT_NOTIFY: Final = "notify"
OPT_HEATING: Final = "heating"

# Polish tariff zones, RCE days and the hourly settlement run on Polish time, whatever the time
# zone of Home Assistant (20.12, Filip): in UTC the RCE day was never complete (92 of 96
# quarters, refetched every 15 min) and the G12 zones moved by 1-2 h.
PRICE_TZ: Final = ZoneInfo("Europe/Warsaw")

# ── Repairs ──────────────────────────────────────────────────────────────
ISSUE_NOT_CONFIGURED: Final = "not_configured"
ISSUE_TIME_ZONE: Final = "time_zone"
ISSUE_CATALOG_OUTDATED: Final = "catalog_outdated"
ISSUE_TARIFF_MISSING: Final = "tariff_missing"
# Sign of a mapped power looks reversed (D-158): issue id = translation key.
ISSUE_SIGN_PREFIX: Final = "sign_"

# ── Signals ──────────────────────────────────────────────────────────────
# Fired after every coordinator update and control change; the panel subscription listens to it.
SIGNAL_UPDATE: Final = f"{DOMAIN}_update"
