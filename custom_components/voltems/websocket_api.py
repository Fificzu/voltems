"""Websocket API for the panel (read-only in E2).

``voltems/subscribe`` streams a snapshot after every coordinator update, control change, price
change and full hour. It listens to a hass-wide signal, so the subscription survives config entry
reloads (e.g. after the options flow). ``voltems/prices/get`` returns the hourly price rows of a
day; the panel refetches them when ``prices.revision`` in the snapshot moves. All values are
canonical (W, kWh, %, °C, PLN/kWh) and language-neutral; the panel formats and translates them.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Final

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util
import probatio as vol

from .audit.model import AuditEvent, EventType, Severity
from .const import DOMAIN, SIGNAL_UPDATE
from .coordinator import VoltemsConfigEntry, VoltemsRuntimeData, describe_issue
from .data.consumption import HISTORY_DAYS
from .data.consumption_temp import MIN_TEMPERATURE_DAYS
from .data.forecast_service import ForecastService
from .executor.reconcile import episode_summary
from .executor.snapshot import InverterSnapshot
from .payloads import forecast_payload, prices_payload, stats_payload
from .schedule_view import program_to_dict
from .setup_logic import setup_state
from .stats.model import Period

PAYLOAD_VERSION: Final = 1


def _loaded_runtime(hass: HomeAssistant) -> VoltemsRuntimeData | None:
    entries: list[VoltemsConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    for entry in entries:
        runtime = getattr(entry, "runtime_data", None)
        if isinstance(runtime, VoltemsRuntimeData):
            return runtime
    return None


def build_payload(
    runtime: VoltemsRuntimeData | None, setup: dict[str, bool] | None = None
) -> dict[str, Any]:
    """Snapshot for the panel.

    ``configured: False`` until the inverter, battery and tariff are set; ``setup`` then says
    which of them are (the panel shows its setup screen, D-080).
    """
    if runtime is None or runtime.coordinator.data is None:
        return {"v": PAYLOAD_VERSION, "configured": False, "setup": setup}

    data = runtime.coordinator.data
    state = data.read.state
    return {
        "v": PAYLOAD_VERSION,
        "configured": True,
        "version": runtime.version,
        "status": data.status.value,
        "issues": [describe_issue(issue) for issue in data.read.issues],
        "features": {
            "read": data.features.read,
            "tou": data.features.tou,
            "control": data.features.control,
        },
        "mode": runtime.controls.mode,
        "control_enabled": runtime.controls.control_enabled,
        "execution": runtime.control.execution_view(),
        "battery": {
            "capacity_kwh": runtime.battery.capacity_kwh,
            "reserve_soc": runtime.battery.reserve_soc,
            "soc_min": runtime.coordinator.mapping.capabilities.soc_min,
        },
        "state": None
        if state is None
        else {
            "read_at": state.read_at.isoformat(),
            "heartbeat_at": state.heartbeat_at.isoformat(),
            "battery_soc": state.battery_soc,
            "battery_power_w": state.battery_power_w,
            "pv_power_w": state.pv_power_w,
            "grid_power_w": state.grid_power_w,
            "load_power_w": state.load_power_w,
            "battery_temperature_c": state.battery_temperature_c,
            "battery_voltage_v": state.battery_voltage_v,
            "inverter_temperature_dc_c": state.inverter_temperature_dc_c,
            "inverter_temperature_ac_c": state.inverter_temperature_ac_c,
            "pv_strings_w": list(state.pv_strings_w),
            "grid_phases_w": list(state.grid_phases_w),
            "load_phases_w": list(state.load_phases_w),
            "fault": state.fault,
        },
        "today": data.today.to_dict() if data.today is not None else None,
        "prices": _prices_snapshot(runtime),
        "forecast": {
            "revision": runtime.forecast.revision,
            "configured": runtime.forecast.configured,
        },
        "tou": {
            "revision": runtime.tou.revision,
            "status": runtime.tou.report.status.value,
        },
        "auto": {
            "mode": runtime.auto.mode,
            "revision": runtime.auto.revision,
            "error": runtime.auto.error,
            # The adopted plan's value against plain self-use, for the Start view (20.12).
            "vs_baseline_pln": (runtime.auto.snapshot or {}).get("vs_baseline_pln"),
            "horizon_end": (runtime.auto.snapshot or {}).get("horizon_end"),
        },
        "stats": {"revision": runtime.stats.revision},
    }


def _prices_snapshot(runtime: VoltemsRuntimeData) -> dict[str, Any]:
    prices = runtime.prices
    now = prices.now()
    return {
        "revision": prices.revision,
        "tariff_configured": prices.configured,
        "now": now.to_dict() if now is not None else None,
        "today_money": prices.today_money.to_dict() if prices.today_money is not None else None,
    }


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the panel commands (once per HA run)."""
    websocket_api.async_register_command(hass, ws_subscribe)
    websocket_api.async_register_command(hass, ws_prices_get)
    websocket_api.async_register_command(hass, ws_forecast_get)
    websocket_api.async_register_command(hass, ws_tou_get)
    websocket_api.async_register_command(hass, ws_tou_snapshots)
    websocket_api.async_register_command(hass, ws_tou_snapshot)
    websocket_api.async_register_command(hass, ws_stats_get)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe"})
@websocket_api.require_admin
@callback
def ws_subscribe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Stream panel snapshots until the client unsubscribes."""
    msg_id: int = msg["id"]

    @callback
    def _push() -> None:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        setup = setup_state(entries[0].options) if entries else None
        connection.send_message(
            websocket_api.event_message(msg_id, build_payload(_loaded_runtime(hass), setup))
        )

    connection.subscriptions[msg_id] = async_dispatcher_connect(hass, SIGNAL_UPDATE, _push)
    connection.send_result(msg_id)
    _push()


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/prices/get",
        vol.Optional("day", default="today"): vol.In(["today", "tomorrow"]),
    }
)
@websocket_api.require_admin
@callback
def ws_prices_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Hourly BUY/SELL rows of today or tomorrow, with components and tariff info."""
    runtime = _loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    prices = runtime.prices
    today = dt_util.now().date()
    day = today + timedelta(days=1) if msg["day"] == "tomorrow" else today
    connection.send_result(
        msg["id"],
        prices_payload(
            day,
            revision=prices.revision,
            rce_complete=prices.rce.is_complete(day),
            vat_rate=prices.catalog.vat_rate if prices.catalog is not None else None,
            tariff=prices.tariff_info(),
            sell=prices.sell,
            rows=prices.day(day),
        ),
    )


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/forecast/get",
        vol.Optional("day", default="today"): vol.In(["today", "tomorrow"]),
    }
)
@websocket_api.require_admin
@callback
def ws_forecast_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Hourly PV (p10/p50/p90, actual) and consumption forecast of today or tomorrow."""
    runtime = _loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    forecast = runtime.forecast
    today = dt_util.now().date()
    day = today + timedelta(days=1) if msg["day"] == "tomorrow" else today
    rows, summary = forecast.day(day)
    solcast = forecast.solcast
    connection.send_result(
        msg["id"],
        forecast_payload(
            day,
            revision=forecast.revision,
            solcast=None
            if solcast is None
            else {
                "status": solcast.status.value,
                "last_fetch": _iso(solcast.last_fetch),
                "next_update": _iso(solcast.next_update()),
                "used_today": solcast.used_today(),
                "daily_budget": solcast.settings.daily_budget,
                "sites": [site.name for site in solcast.settings.sites],
            },
            consumption=_consumption_status(forecast),
            accuracy=forecast.accuracy(),
            summary=summary,
            rows=rows,
        ),
    )


def _consumption_status(forecast: ForecastService) -> dict[str, Any]:
    """How far the consumption forecast has learned (D-133)."""
    temperature = forecast.temperature
    heating = temperature is not None and temperature.settings.electric
    return {
        "history_days": forecast.history_days,
        "learning": forecast.learning,
        "full_days": HISTORY_DAYS,
        "model": forecast.model,
        "heating": heating,
        "temperature_source": temperature.settings.measure if heating and temperature else None,
        "temperature_days": forecast.temperature_days,
        "temperature_needed": MIN_TEMPERATURE_DAYS,
        "open_meteo": bool(temperature and heating and temperature.open_meteo_used),
        "accuracy": forecast.consumption_accuracy,
        "rhythm": forecast.rhythm_status(),
    }


TOU_EPISODES_LIMIT: Final = 20


def _snapshots(runtime: VoltemsRuntimeData) -> dict[str, Any]:
    return {"snapshots": [s.to_dict() for s in runtime.snapshots.snapshots]}


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/tou/snapshots"})
@websocket_api.require_admin
@callback
def ws_tou_snapshots(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """List the saved copies of the inverter settings, newest first (D-094)."""
    runtime = _loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    connection.send_result(msg["id"], _snapshots(runtime))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/tou/snapshot",
        vol.Optional("label", default=""): vol.All(str, vol.Length(max=60)),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_tou_snapshot(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Save a copy of the inverter's ToU and controls as read now (read only, D-094)."""
    runtime = _loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    snapshot = InverterSnapshot(dt_util.utcnow(), msg["label"].strip(), dict(runtime.tou.values))
    await runtime.snapshots.async_add(snapshot)
    runtime.audit.async_add(
        AuditEvent(
            snapshot.created,
            EventType.CONFIG_CHANGE,
            Severity.INFO if snapshot.complete else Severity.WARNING,
            "inverter_snapshot_saved",
            {"complete": snapshot.complete},
        )
    )
    connection.send_result(msg["id"], _snapshots(runtime))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/tou/get"})
@websocket_api.require_admin
@callback
def ws_tou_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Physical ToU: read program, sync status, control values and external change episodes."""
    runtime = _loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    monitor = runtime.tou
    report = monitor.report
    open_episode = monitor.open_episode
    tou_fields = {name: value for name, value in monitor.values.items() if name.startswith("prog")}
    connection.send_result(
        msg["id"],
        {
            "revision": monitor.revision,
            "status": report.status.value,
            "differences": [[slot, part] for slot, part in report.differences],
            "actual": program_to_dict(monitor.program),
            "unreadable_fields": sorted(k for k, v in tou_fields.items() if v is None),
            "controls": {
                name: value for name, value in monitor.values.items() if not name.startswith("prog")
            },
            "open_episode": episode_summary(open_episode) if open_episode else None,
            "episodes": [
                e.to_dict()
                for e in runtime.audit.events([EventType.TOU_CHANGE], TOU_EPISODES_LIMIT)
            ],
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/stats/get",
        vol.Optional("period", default=Period.DAY.value): vol.In([p.value for p in Period]),
        vol.Optional("date"): cv.date,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_stats_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Settled money and energy of a day, week, month or year (E7, D-079)."""
    runtime = _loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    stats = runtime.stats
    today = dt_util.now().date()
    period = Period(msg["period"])
    anchor = min(msg.get("date") or today, today)
    summary = await stats.async_summary(period, anchor)
    connection.send_result(
        msg["id"],
        stats_payload(
            summary,
            anchor=anchor,
            today=today,
            earliest=min(stats.days) if stats.days else today,
            revision=stats.revision,
            backfill=stats.backfill_status(),
        ),
    )
