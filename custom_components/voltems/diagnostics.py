"""HA diagnostics download (07): configuration without secrets, health, recent events."""

from __future__ import annotations

from typing import Any, Final

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .coordinator import VoltemsRuntimeData

TO_REDACT: Final = {"api_key", "serial", "device_id"}
EVENTS: Final = 200


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Diagnostics of the VoltEMS entry."""
    result: dict[str, Any] = {
        "version": entry.version,
        "options": async_redact_data(dict(entry.options), TO_REDACT),
    }
    runtime = getattr(entry, "runtime_data", None)
    if not isinstance(runtime, VoltemsRuntimeData):
        return {**result, "loaded": False}
    data = runtime.coordinator.data
    solcast = runtime.forecast.solcast
    result.update(
        {
            "loaded": True,
            "integration_version": runtime.version,
            "status": data.status.value,
            "features": {
                "read": data.features.read,
                "tou": data.features.tou,
                "control": data.features.control,
            },
            "field_statuses": {k: v.value for k, v in data.field_statuses.items()},
            "sources": {
                "tariff_configured": runtime.prices.configured,
                "solcast": None
                if solcast is None
                else {
                    "status": solcast.status.value,
                    "used_today": solcast.used_today(),
                    "budget": solcast.settings.daily_budget,
                },
                "consumption_history_days": runtime.forecast.history_days,
            },
            "tou": {
                "status": runtime.tou.report.status.value,
                "differences": list(runtime.tou.report.differences),
            },
            "auto": {k: v for k, v in runtime.auto.view().items() if k != "plan"},
            "events": [e.to_dict() for e in runtime.audit.events(limit=EVENTS)],
        }
    )
    return result
