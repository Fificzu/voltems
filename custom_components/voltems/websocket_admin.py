"""Websocket commands of the log, notifications and backups (E5, D-074).

Nothing here touches the inverter.
"""

from __future__ import annotations

from typing import Any, Final

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util
import probatio as vol

from .adapter.mapping import InverterMapping
from .audit.backup import (
    ImportProblem,
    diff_sections,
    export_payload,
    keep_secrets,
    strip_secrets,
    validate_import,
)
from .audit.model import AuditEvent, EventType, Severity
from .audit.notify import CATEGORIES, NotifySettings, available_targets
from .const import DOMAIN, OPT_INVERTER, OPT_NOTIFY
from .coordinator import VoltemsConfigEntry, VoltemsRuntimeData
from .ha_adapter import foreign_writable

MAX_EVENTS: Final = 500


def _loaded(hass: HomeAssistant) -> tuple[ConfigEntry, VoltemsRuntimeData] | None:
    entries: list[VoltemsConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    for entry in entries:
        runtime = getattr(entry, "runtime_data", None)
        if isinstance(runtime, VoltemsRuntimeData):
            return entry, runtime
    return None


async def async_backup(entry: ConfigEntry, runtime: VoltemsRuntimeData, reason: str) -> None:
    """Snapshot the configuration before changing it (07)."""
    await runtime.backups.async_create(reason, entry.options, runtime.schedule.as_dict())


def _not_configured(connection: websocket_api.ActiveConnection, msg_id: int) -> None:
    connection.send_error(msg_id, "not_configured", "VoltEMS is not configured")


# ── log ─────────────────────────────────────────────────────────────────


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/audit/list",
        vol.Optional("types"): [vol.In([t.value for t in EventType])],
        vol.Optional("limit", default=200): vol.All(int, vol.Range(min=1, max=MAX_EVENTS)),
    }
)
@websocket_api.require_admin
@callback
def ws_audit_list(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Newest events first, optionally filtered by type."""
    loaded = _loaded(hass)
    if loaded is None:
        _not_configured(connection, msg["id"])
        return
    types = [EventType(t) for t in msg["types"]] if "types" in msg else None
    events = loaded[1].audit.events(types, msg["limit"])
    connection.send_result(msg["id"], {"events": [e.to_dict() for e in events]})


# ── notifications ──────────────────────────────────────────────────────


def _notify_view(
    hass: HomeAssistant, entry: ConfigEntry, runtime: VoltemsRuntimeData
) -> dict[str, Any]:
    services = hass.services.async_services_for_domain("notify")
    return {
        "settings": runtime.notifier.settings.to_dict(),
        "targets": available_targets(services),
        "categories": list(CATEGORIES),
    }


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/notify/get"})
@websocket_api.require_admin
@callback
def ws_notify_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Notification settings and the devices to choose from."""
    loaded = _loaded(hass)
    if loaded is None:
        _not_configured(connection, msg["id"])
        return
    connection.send_result(msg["id"], _notify_view(hass, *loaded))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/notify/set", vol.Required("settings"): dict}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_notify_set(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Save notification settings (the target must be an existing notify service)."""
    loaded = _loaded(hass)
    if loaded is None:
        _not_configured(connection, msg["id"])
        return
    entry, runtime = loaded
    try:
        settings = NotifySettings.from_dict(msg["settings"])
    except (TypeError, ValueError) as err:
        connection.send_error(msg["id"], "invalid_settings", str(err))
        return
    services = hass.services.async_services_for_domain("notify")
    if settings.target is not None and settings.target not in available_targets(services):
        connection.send_error(msg["id"], "unknown_target", settings.target)
        return
    await async_backup(entry, runtime, "notify")
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, OPT_NOTIFY: settings.to_dict()}
    )
    connection.send_result(msg["id"], _notify_view(hass, entry, runtime))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/notify/test"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_notify_test(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send a test notification to the saved target."""
    loaded = _loaded(hass)
    if loaded is None:
        _not_configured(connection, msg["id"])
        return
    await loaded[1].notifier.async_send_test()
    connection.send_result(msg["id"], {"sent": True})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/notify/summary"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_notify_summary(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send yesterday's summary now (checking it does not need to wait for the hour)."""
    loaded = _loaded(hass)
    if loaded is None:
        _not_configured(connection, msg["id"])
        return
    sent = await loaded[1].notifier.async_send_summary()
    connection.send_result(msg["id"], {"sent": sent})


# ── backups, export, import ────────────────────────────────────────────


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/backup/list"})
@websocket_api.require_admin
@callback
def ws_backup_list(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Backups, newest first, with what restoring each would change."""
    loaded = _loaded(hass)
    if loaded is None:
        _not_configured(connection, msg["id"])
        return
    entry, runtime = loaded
    connection.send_result(
        msg["id"],
        {
            "backups": [
                {**b.summary(), "changes": diff_sections(entry.options, b.options)}
                for b in runtime.backups.list()
            ]
        },
    )


async def _apply(  # noqa: PLR0913 - keyword-only, one call site each
    hass: HomeAssistant,
    entry: ConfigEntry,
    runtime: VoltemsRuntimeData,
    *,
    options: dict[str, Any],
    schedule: dict[str, Any] | None,
    reason: str,
) -> None:
    """Back up, apply options and schedule, log, then reload the entry."""
    await async_backup(entry, runtime, f"before_{reason}")
    await runtime.schedule.async_restore(schedule)
    runtime.audit.async_add(
        AuditEvent(
            ts=dt_util.utcnow(),
            type=EventType.CONFIG_CHANGE,
            severity=Severity.INFO,
            key=f"config_{reason}",
            params={"sections": len(diff_sections(entry.options, options))},
            details={"changes": diff_sections(entry.options, options)},
        )
    )
    await runtime.audit.async_flush()
    hass.config_entries.async_update_entry(entry, options=options)
    hass.config_entries.async_schedule_reload(entry.entry_id)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/backup/restore", vol.Required("backup_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_backup_restore(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Restore a backup (a backup of the current state is taken first)."""
    loaded = _loaded(hass)
    if loaded is None:
        _not_configured(connection, msg["id"])
        return
    entry, runtime = loaded
    backup = runtime.backups.get(msg["backup_id"])
    if backup is None:
        connection.send_error(msg["id"], "not_found", msg["backup_id"])
        return
    await _apply(
        hass, entry, runtime, options=backup.options, schedule=backup.schedule, reason="restored"
    )
    connection.send_result(msg["id"], {"restored": backup.id})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/config/export",
        vol.Optional("include_secrets", default=False): bool,
    }
)
@websocket_api.require_admin
@callback
def ws_config_export(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Export file content (secrets only when explicitly asked)."""
    loaded = _loaded(hass)
    if loaded is None:
        _not_configured(connection, msg["id"])
        return
    entry, runtime = loaded
    connection.send_result(
        msg["id"],
        export_payload(
            entry.options,
            runtime.schedule.as_dict(),
            runtime.version,
            include_secrets=msg["include_secrets"],
        ),
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/config/import",
        vol.Required("payload"): dict,
        vol.Optional("confirm", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_config_import(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Validate an export file; without ``confirm`` only report what would change."""
    loaded = _loaded(hass)
    if loaded is None:
        _not_configured(connection, msg["id"])
        return
    entry, runtime = loaded
    try:
        options, schedule = validate_import(msg["payload"])
    except ImportProblem as err:
        connection.send_error(msg["id"], err.code, str(err))
        return
    # D-107: an imported mapping writes only the inverter's own entities (20.12 review).
    foreign = foreign_writable(hass, InverterMapping.from_dict(options[OPT_INVERTER]))
    if foreign:
        connection.send_error(msg["id"], "foreign_entities", ", ".join(foreign))
        return
    merged = keep_secrets(options, entry.options)
    changes = diff_sections(strip_secrets(entry.options), strip_secrets(merged))
    if not msg["confirm"]:
        connection.send_result(msg["id"], {"applied": False, "changes": changes})
        return
    await _apply(hass, entry, runtime, options=merged, schedule=schedule, reason="imported")
    connection.send_result(msg["id"], {"applied": True, "changes": changes})


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the admin commands."""
    for command in (
        ws_audit_list,
        ws_notify_get,
        ws_notify_set,
        ws_notify_test,
        ws_notify_summary,
        ws_backup_list,
        ws_backup_restore,
        ws_config_export,
        ws_config_import,
    ):
        websocket_api.async_register_command(hass, command)
