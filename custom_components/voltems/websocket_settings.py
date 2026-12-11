"""Panel settings: battery, tariff, PV forecast (D-080).

The same validation as the options flow (``setup_logic``, ``settings_logic``). The commands work
on an entry that is not configured yet (the panel's setup screen), so they read the entry, not
its runtime. Saving makes a backup (when running), updates the options and reloads the entry.
Secrets never go back to the panel: the Solcast key is write-only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util
import probatio as vol

from .adapter.mapping import InverterMapping
from .audit.backup import diff_sections, strip_secrets
from .audit.model import AuditEvent, EventType, Severity
from .const import (
    DOMAIN,
    OPT_BATTERY,
    OPT_DYNAMIC,
    OPT_HEATING,
    OPT_INSTALLATION,
    OPT_INVERTER,
    OPT_SELL,
    OPT_SOLCAST,
    OPT_TARIFF,
)
from .coordinator import VoltemsRuntimeData
from .data.heating import HeatingSettings, validate
from .data.price_service import async_get_catalog, selection_from_options
from .data.solcast_source import MAX_DAILY_BUDGET, SolcastSettings
from .data.tariff_form import parse_tariff
from .payloads import products_payload, settings_payload
from .planner.model import NORMAL_VARIANTS, WorkMode
from .planner.settings import InstallationSettings
from .settings_logic import (
    async_solcast_settings,
    dynamic_price_candidates,
    temperature_candidates,
)
from .setup_logic import BatterySettings, parse_battery

BACKUP_REASON = "panel_settings"


def _entry(hass: HomeAssistant) -> ConfigEntry | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0] if entries else None


def _mapping(entry: ConfigEntry) -> InverterMapping | None:
    raw = entry.options.get(OPT_INVERTER)
    try:
        return InverterMapping.from_dict(raw) if raw else None
    except KeyError, TypeError, ValueError:
        return None


def _solcast(options: Mapping[str, Any]) -> SolcastSettings | None:
    raw = options.get(OPT_SOLCAST)
    try:
        return SolcastSettings.from_dict(raw) if raw else None
    except KeyError, TypeError, ValueError:
        return None


async def _async_save(
    hass: HomeAssistant,
    entry: ConfigEntry,
    updates: Mapping[str, Any],
    drop: tuple[str, ...] = (),
) -> None:
    options = {**entry.options, **updates}
    for key in drop:
        options.pop(key, None)
    runtime = getattr(entry, "runtime_data", None)
    if isinstance(runtime, VoltemsRuntimeData):
        # 07: every configuration change is preceded by a backup and logged.
        await runtime.backups.async_create(BACKUP_REASON, entry.options, runtime.schedule.as_dict())
        changes = diff_sections(strip_secrets(entry.options), strip_secrets(options))
        runtime.audit.async_add(
            AuditEvent(
                ts=dt_util.utcnow(),
                type=EventType.CONFIG_CHANGE,
                severity=Severity.INFO,
                key="config_settings",
                params={"sections": len(changes)},
                details={"changes": changes},
            )
        )
        await runtime.audit.async_flush()
        await runtime.schedule.async_flush()
    hass.config_entries.async_update_entry(entry, options=options)
    hass.config_entries.async_schedule_reload(entry.entry_id)


def _no_entry(connection: websocket_api.ActiveConnection, msg_id: int) -> None:
    connection.send_error(msg_id, "not_loaded", "VoltEMS is not loaded")


# ── read ────────────────────────────────────────────────────────────────


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/settings/get"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_settings_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the battery, tariff and forecast settings (never the Solcast key)."""
    entry = _entry(hass)
    if entry is None:
        _no_entry(connection, msg["id"])
        return
    options = entry.options
    mapping = _mapping(entry)
    catalog = await async_get_catalog(hass)
    selection = selection_from_options(options)
    solcast = _solcast(options)
    connection.send_result(
        msg["id"],
        settings_payload(
            options,
            inverter={
                "preset": mapping.preset_id,
                "fields": len(mapping.fields),
                "soc_min": mapping.capabilities.soc_min,
            }
            if mapping is not None
            else None,
            catalog=catalog,
            selection=selection,
            solcast={
                "configured": solcast is not None,
                "sites": [site.name for site in solcast.sites] if solcast else [],
                "daily_budget": solcast.daily_budget if solcast else None,
            },
            max_daily_budget=MAX_DAILY_BUDGET,
        ),
    )


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/settings/products", vol.Required("osd"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_settings_products(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Seller products available for an OSD (with their tariff and verification)."""
    catalog = await async_get_catalog(hass)
    if catalog is None:
        connection.send_error(msg["id"], "catalog_unavailable", "Tariff catalog unavailable")
        return
    connection.send_result(msg["id"], products_payload(catalog, msg["osd"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/settings/dynamic_candidates"})
@websocket_api.require_admin
@callback
def ws_settings_dynamic_candidates(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Sensors that carry hourly prices (choices for the dynamic price entity)."""
    connection.send_result(msg["id"], dynamic_price_candidates(hass))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/settings/temperature_candidates"}
)
@websocket_api.require_admin
@callback
def ws_settings_temperature_candidates(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Outdoor temperature sources and the suggested ones (D-133)."""
    connection.send_result(msg["id"], temperature_candidates(hass))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/heating",
        vol.Required("electric"): bool,
        vol.Optional("measure"): vol.Any(None, str),
        vol.Optional("forecast"): vol.Any(None, str),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_settings_heating(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Store electric heating and the temperature sources (D-133)."""
    entry = _entry(hass)
    if entry is None:
        _no_entry(connection, msg["id"])
        return
    settings = HeatingSettings(
        electric=msg["electric"], measure=msg.get("measure"), forecast=msg.get("forecast")
    )
    candidates = temperature_candidates(hass)
    errors = validate(
        settings,
        {c["entity_id"] for c in candidates["measure"]},
        {c["entity_id"] for c in candidates["forecast"]},
    )
    if errors:
        connection.send_result(msg["id"], {"saved": False, "errors": errors})
        return
    await _async_save(hass, entry, {OPT_HEATING: settings.to_dict()})
    connection.send_result(msg["id"], {"saved": True, "errors": {}})


# ── write ───────────────────────────────────────────────────────────────


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/settings/battery", vol.Required("battery"): dict}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_settings_battery(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Validate and store the battery; field errors come back as i18n keys."""
    entry = _entry(hass)
    mapping = _mapping(entry) if entry is not None else None
    if entry is None or mapping is None:
        _no_entry(connection, msg["id"])
        return
    try:
        current_raw = entry.options.get(OPT_BATTERY)
        current = BatterySettings.from_dict(current_raw) if current_raw else None
        settings, errors = parse_battery(msg["battery"], mapping.capabilities.soc_min, current)
    except TypeError, ValueError:
        settings, errors = None, {"base": "invalid_number"}
    if settings is None:
        connection.send_result(msg["id"], {"saved": False, "errors": errors})
        return
    await _async_save(hass, entry, {OPT_BATTERY: settings.to_dict()})
    connection.send_result(msg["id"], {"saved": True, "errors": {}})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/installation",
        vol.Required("normal_variant"): vol.In(sorted(v.value for v in NORMAL_VARIANTS)),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_settings_installation(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Store how the house loads are connected (LOAD port only, or also on the grid side)."""
    entry = _entry(hass)
    if entry is None:
        _no_entry(connection, msg["id"])
        return
    current = InstallationSettings.from_dict(entry.options.get(OPT_INSTALLATION))
    updated = replace(current, normal_variant=WorkMode(msg["normal_variant"]))
    await _async_save(hass, entry, {OPT_INSTALLATION: updated.to_dict()})
    connection.send_result(msg["id"], {"saved": True, "errors": {}})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/tariff",
        vol.Required("osd"): str,
        vol.Required("product"): str,
        vol.Required("meter_clock"): str,
        vol.Required("sell"): {
            vol.Required("multiplier"): vol.Coerce(float),
            vol.Required("negative_as_zero"): bool,
        },
        vol.Optional("dynamic", default={}): {
            vol.Optional("entity_id"): vol.Any(None, str),
            vol.Optional("role"): str,
        },
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_settings_tariff(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Validate and store the tariff, the sell rule and the optional dynamic price."""
    entry = _entry(hass)
    catalog = await async_get_catalog(hass)
    if entry is None or catalog is None:
        _no_entry(connection, msg["id"])
        return
    dynamic = msg["dynamic"]
    if dynamic.get("entity_id") and dynamic["entity_id"] not in {
        c["entity_id"] for c in dynamic_price_candidates(hass)
    }:
        connection.send_result(
            msg["id"], {"saved": False, "errors": {"dynamic": "dynamic_invalid"}}
        )
        return
    choice, error = parse_tariff(
        catalog,
        osd=msg["osd"],
        product=msg["product"],
        meter_clock=msg["meter_clock"],
        sell=msg["sell"],
        dynamic=dynamic,
    )
    if choice is None:
        connection.send_result(msg["id"], {"saved": False, "errors": {"base": error}})
        return
    updates: dict[str, Any] = {
        OPT_TARIFF: choice.selection.to_dict(),
        OPT_SELL: choice.sell.to_dict(),
    }
    drop: tuple[str, ...] = ()
    if choice.dynamic is not None:
        updates[OPT_DYNAMIC] = choice.dynamic.to_dict()
    else:
        drop = (OPT_DYNAMIC,)
    await _async_save(hass, entry, updates, drop)
    connection.send_result(msg["id"], {"saved": True, "errors": {}})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/solcast",
        vol.Optional("api_key", default=""): str,
        vol.Required("daily_budget"): vol.Coerce(int),
        vol.Optional("disable", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_settings_solcast(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Store the forecast settings; a new key is checked with Solcast first."""
    entry = _entry(hass)
    if entry is None:
        _no_entry(connection, msg["id"])
        return
    current = _solcast(entry.options)
    result = await async_solcast_settings(
        hass,
        current,
        api_key=msg["api_key"],
        daily_budget=msg["daily_budget"],
        disable=msg["disable"],
    )
    if result.error is not None:
        connection.send_result(msg["id"], {"saved": False, "errors": {"base": result.error}})
        return
    if result.settings is None:
        await _async_save(hass, entry, {}, (OPT_SOLCAST,))
    else:
        await _async_save(hass, entry, {OPT_SOLCAST: result.settings.to_dict()})
    connection.send_result(msg["id"], {"saved": True, "errors": {}})


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the settings commands."""
    for command in (
        ws_settings_get,
        ws_settings_products,
        ws_settings_dynamic_candidates,
        ws_settings_temperature_candidates,
        ws_settings_heating,
        ws_settings_battery,
        ws_settings_installation,
        ws_settings_tariff,
        ws_settings_solcast,
    ):
        websocket_api.async_register_command(hass, command)
