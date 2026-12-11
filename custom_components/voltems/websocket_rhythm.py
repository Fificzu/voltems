"""Websocket commands of the day rhythm (D-134): the switch and the day labels.

Saved in the rhythm Store, without reloading the entry; the forecast refits at once and the panel
refreshes through the forecast listener. A label of today or tomorrow changes the plan, so it is
logged.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Final

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import probatio as vol

from .audit.model import AuditEvent, EventType, Severity
from .const import DOMAIN
from .coordinator import VoltemsConfigEntry, VoltemsRuntimeData
from .data.consumption_rhythm import Rhythm

WEEKS_BACK: Final = 1
WEEKS_AHEAD: Final = 1


def _runtime(hass: HomeAssistant) -> VoltemsRuntimeData | None:
    entries: list[VoltemsConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    for entry in entries:
        runtime = getattr(entry, "runtime_data", None)
        if isinstance(runtime, VoltemsRuntimeData):
            return runtime
    return None


def editable_days(today: date) -> list[date]:
    """Monday of the previous week to Sunday of the next one."""
    first = today - timedelta(days=today.weekday() + 7 * WEEKS_BACK)
    return [first + timedelta(days=k) for k in range(7 * (WEEKS_BACK + 1 + WEEKS_AHEAD))]


def _view(runtime: VoltemsRuntimeData) -> dict[str, Any]:
    forecast = runtime.forecast
    store = forecast.rhythm
    today = dt_util.now().date()
    labels = store.labels if store is not None else {}
    return {
        **forecast.rhythm_status(),
        "today_date": today.isoformat(),
        "days": [
            {"day": d.isoformat(), "rhythm": r.value if (r := labels.get(d)) else None}
            for d in editable_days(today)
        ],
    }


def _not_loaded(connection: websocket_api.ActiveConnection, msg_id: int) -> None:
    connection.send_error(msg_id, "not_loaded", "VoltEMS is not loaded")


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/rhythm/get"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_rhythm_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the switch, how far the model learned, today's rhythm and the labels."""
    runtime = _runtime(hass)
    if runtime is None or runtime.forecast.rhythm is None:
        _not_loaded(connection, msg["id"])
        return
    connection.send_result(msg["id"], _view(runtime))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/rhythm/set",
        vol.Optional("enabled"): bool,
        vol.Optional("day"): vol.All(str, vol.Length(max=10)),
        vol.Optional("rhythm"): vol.Any(None, vol.In([r.value for r in Rhythm])),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_rhythm_set(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Turn the rhythm on or off, or label one day (``rhythm: null`` clears it)."""
    runtime = _runtime(hass)
    store = runtime.forecast.rhythm if runtime is not None else None
    if runtime is None or store is None:
        _not_loaded(connection, msg["id"])
        return
    today = dt_util.now().date()
    events: list[tuple[str, dict[str, Any]]] = []
    if "day" in msg:
        try:
            day = date.fromisoformat(msg["day"])
        except ValueError:
            day = None
        if day is None or day not in editable_days(today) or "rhythm" not in msg:
            connection.send_error(msg["id"], "invalid_day", "Day outside the editable weeks")
            return
        rhythm = Rhythm(msg["rhythm"]) if msg["rhythm"] is not None else None
        if store.labels.get(day) != rhythm:
            await store.async_set_day(day, rhythm, today)
            if store.enabled and day in (today, today + timedelta(days=1)):
                key = f"rhythm_day_{msg['rhythm'] or 'none'}"
                events.append((key, {"day": f"{day.day}.{day.month:02d}"}))
    if "enabled" in msg and msg["enabled"] != store.enabled:
        await store.async_set_enabled(msg["enabled"])
        events.append(("rhythm_enabled" if msg["enabled"] else "rhythm_disabled", {}))
    for key, params in events:
        runtime.audit.async_add(
            AuditEvent(
                ts=dt_util.utcnow(),
                type=EventType.CONFIG_CHANGE,
                severity=Severity.INFO,
                key=key,
                params=params,
            )
        )
    connection.send_result(msg["id"], _view(runtime))


def async_register(hass: HomeAssistant) -> None:
    """Register the rhythm commands."""
    websocket_api.async_register_command(hass, ws_rhythm_get)
    websocket_api.async_register_command(hass, ws_rhythm_set)
