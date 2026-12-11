"""Websocket commands of inverter control (E4b prepared, D-098): preview, send, on/off.

The preview is read only and works while writes are locked: it lists exactly what a send would
write. Send, enable and disable go through ``ControlService`` and its guard; until E4b they are
refused with the reasons (writes locked).
"""

from __future__ import annotations

from typing import Any

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
import probatio as vol

from .const import DOMAIN, SIGNAL_UPDATE
from .coordinator import VoltemsConfigEntry, VoltemsRuntimeData
from .executor.checklist import MANUAL_ITEMS, Item, blockers_of
from .executor.control import TargetKind
from .executor.probe import HOLD_CHOICES

_VALUE = vol.Any(bool, int, float, vol.All(str, vol.Length(max=64)))


def _runtime(hass: HomeAssistant) -> VoltemsRuntimeData | None:
    entries: list[VoltemsConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    for entry in entries:
        runtime = getattr(entry, "runtime_data", None)
        if isinstance(runtime, VoltemsRuntimeData):
            return runtime
    return None


def _not_configured(connection: websocket_api.ActiveConnection, msg_id: int) -> None:
    connection.send_error(msg_id, "not_configured", "VoltEMS is not configured")


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/control/preview",
        vol.Optional("kind", default=TargetKind.SEND.value): vol.In([k.value for k in TargetKind]),
    }
)
@websocket_api.require_admin
@callback
def ws_control_preview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """List the exact service calls a send (or the safe profile) would make now."""
    runtime = _runtime(hass)
    if runtime is None:
        _not_configured(connection, msg["id"])
        return
    try:
        preview = runtime.control.preview(TargetKind(msg["kind"]))
    except (KeyError, TypeError, ValueError) as err:
        connection.send_error(msg["id"], "invalid_settings", str(err))
        return
    connection.send_result(msg["id"], preview)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/control/send"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_control_send(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send the target to the inverter (refused with the reasons while blocked)."""
    runtime = _runtime(hass)
    if runtime is None:
        _not_configured(connection, msg["id"])
        return
    result = await runtime.control.async_send()
    async_dispatcher_send(hass, SIGNAL_UPDATE)
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/control/enable"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_control_enable(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Switch control on, or return why not."""
    runtime = _runtime(hass)
    if runtime is None:
        _not_configured(connection, msg["id"])
        return
    blocked = await runtime.control.async_enable()
    async_dispatcher_send(hass, SIGNAL_UPDATE)
    connection.send_result(
        msg["id"], {"enabled": runtime.control.enabled, "blocked": [b.value for b in blocked]}
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/control/disable",
        vol.Optional("safe_profile", default=True): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_control_disable(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Switch control off, loading the safe profile first when asked."""
    runtime = _runtime(hass)
    if runtime is None:
        _not_configured(connection, msg["id"])
        return
    result = await runtime.control.async_disable(safe_profile=msg["safe_profile"])
    async_dispatcher_send(hass, SIGNAL_UPDATE)
    connection.send_result(msg["id"], {"enabled": runtime.control.enabled, "result": result})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/control/checklist"})
@websocket_api.require_admin
@callback
def ws_control_checklist(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the checklist before switching control on (D-105), read live."""
    runtime = _runtime(hass)
    if runtime is None:
        _not_configured(connection, msg["id"])
        return
    try:
        items = runtime.control.checklist()
    except (KeyError, TypeError, ValueError) as err:
        connection.send_error(msg["id"], "invalid_settings", str(err))
        return
    connection.send_result(
        msg["id"],
        {
            "items": [i.to_dict() for i in items],
            "blocked": [b.value for b in blockers_of(items)],
            "unlocked": runtime.control.checklist_inputs().unlocked,
            "enabled": runtime.control.enabled,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/control/confirm",
        vol.Required("item"): vol.In([i.value for i in MANUAL_ITEMS]),
        vol.Required("confirmed"): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_control_confirm(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Confirm a manual checklist item for the rest of the day (or withdraw it)."""
    runtime = _runtime(hass)
    if runtime is None:
        _not_configured(connection, msg["id"])
        return
    await runtime.control.async_confirm(Item(msg["item"]), confirmed=msg["confirmed"])
    connection.send_result(msg["id"], {"item": msg["item"], "confirmed": msg["confirmed"]})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/control/probe_preview",
        vol.Optional("field"): vol.All(str, vol.Length(max=64)),
        vol.Optional("value"): _VALUE,
        vol.Optional("hold_min", default=0): vol.In(HOLD_CHOICES),
    }
)
@websocket_api.require_admin
@callback
def ws_control_probe_preview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """List the test-writable fields and, for a choice, the exact write and restore calls."""
    runtime = _runtime(hass)
    if runtime is None:
        _not_configured(connection, msg["id"])
        return
    connection.send_result(
        msg["id"],
        runtime.control.probe_preview(msg.get("field"), msg.get("value"), msg["hold_min"]),
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/control/probe",
        vol.Required("field"): vol.All(str, vol.Length(max=64)),
        vol.Required("value"): _VALUE,
        vol.Optional("hold_min", default=0): vol.In(HOLD_CHOICES),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_control_probe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Test-write one field, confirm it, restore it (refused with the reasons while blocked)."""
    runtime = _runtime(hass)
    if runtime is None:
        _not_configured(connection, msg["id"])
        return
    result = await runtime.control.async_probe(msg["field"], msg["value"], msg["hold_min"])
    async_dispatcher_send(hass, SIGNAL_UPDATE)
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/control/probe_release"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_control_probe_release(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Restore a held test write now."""
    runtime = _runtime(hass)
    if runtime is None:
        _not_configured(connection, msg["id"])
        return
    result = await runtime.control.async_probe_release()
    async_dispatcher_send(hass, SIGNAL_UPDATE)
    connection.send_result(msg["id"], {"result": result})


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the control commands."""
    for command in (
        ws_control_preview,
        ws_control_send,
        ws_control_enable,
        ws_control_disable,
        ws_control_checklist,
        ws_control_confirm,
        ws_control_probe_preview,
        ws_control_probe,
        ws_control_probe_release,
    ):
        websocket_api.async_register_command(hass, command)
