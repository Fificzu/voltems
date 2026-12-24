"""Websocket commands of the Manual schedule (E4a, D-058, D-060).

Nothing here writes to the inverter. The draft lives in the schedule Store; every command
returns the full view (draft, validation "X/6", compiled program, manual instruction), so the
panel never computes anything itself.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util
import probatio as vol

from .audit.model import AuditEvent, EventType, Severity
from .auto_service import is_own_entity
from .const import DOMAIN, OPT_INSTALLATION, OPT_PROFILES
from .coordinator import VoltemsConfigEntry, VoltemsRuntimeData
from .plan_compare import HISTORY_DAYS, history_payload
from .plan_review import review_payload
from .planner.auto_settings import STORM_DOMAINS, AutoSettings
from .planner.compiler import validate_hours
from .planner.full_charge import MAX_DAYS, MAX_HOURS
from .planner.model import (
    HOURS_PER_DAY,
    DaySchedule,
    format_hmm,
    schedule_from_list,
)
from .planner.schedule_store import AppliedSchedule
from .planner.settings import (
    InstallationSettings,
    Profiles,
)
from .planner.strategies import ArbitrageMode, Strategy
from .schedule_context import ScheduleContext


def _loaded(hass: HomeAssistant) -> tuple[ConfigEntry, VoltemsRuntimeData] | None:
    entries: list[VoltemsConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    for entry in entries:
        runtime = getattr(entry, "runtime_data", None)
        if isinstance(runtime, VoltemsRuntimeData):
            return entry, runtime
    return None


def _current_draft(ctx: ScheduleContext) -> DaySchedule:
    store = ctx.runtime.schedule
    if store.draft is None:
        store.async_set_draft(ctx.initial_draft())
    assert store.draft is not None
    return store.draft


Handler = Callable[
    [HomeAssistant, websocket_api.ActiveConnection, dict[str, Any], ScheduleContext], None
]


def _with_context(handler: Handler) -> websocket_api.WebSocketCommandHandler:
    @callback
    def wrapper(
        hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
    ) -> None:
        loaded = _loaded(hass)
        if loaded is None:
            connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
            return
        try:
            ctx = ScheduleContext(hass, *loaded)
        except (KeyError, TypeError, ValueError) as err:
            connection.send_error(msg["id"], "invalid_settings", str(err))
            return
        handler(hass, connection, msg, ctx)

    return wrapper


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/schedule/get"})
@websocket_api.require_admin
@_with_context
def ws_schedule_get(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    ctx: ScheduleContext,
) -> None:
    """Send the draft with validation and instruction (created on first use)."""
    connection.send_result(msg["id"], ctx.view(_current_draft(ctx)))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/schedule/save",
        vol.Required("hours"): vol.All(list, vol.Length(min=HOURS_PER_DAY, max=HOURS_PER_DAY)),
    }
)
@websocket_api.require_admin
@_with_context
def ws_schedule_save(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    ctx: ScheduleContext,
) -> None:
    """Replace the draft (nothing goes to the inverter)."""
    try:
        draft = schedule_from_list(msg["hours"])
    except (KeyError, TypeError, ValueError) as err:
        connection.send_error(msg["id"], "invalid_schedule", str(err))
        return
    ctx.runtime.schedule.async_set_draft(draft)
    connection.send_result(msg["id"], ctx.view(draft))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/schedule/reset",
        vol.Required("source"): vol.In(["applied", "inverter"]),
    }
)
@websocket_api.require_admin
@_with_context
def ws_schedule_reset(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    ctx: ScheduleContext,
) -> None:
    """Discard the draft: back to the applied schedule, or rebuilt from the inverter."""
    applied = ctx.runtime.schedule.applied
    if msg["source"] == "applied" and applied is not None:
        draft = applied.hours
    elif msg["source"] == "inverter" and ctx.physical is None:
        connection.send_error(msg["id"], "tou_unreadable", "The inverter program is not readable")
        return
    else:
        draft = ctx.initial_draft()
    ctx.runtime.schedule.async_set_draft(draft)
    connection.send_result(msg["id"], ctx.view(draft))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/schedule/mark_applied",
        vol.Optional("source", default="draft"): vol.In(["draft", "auto"]),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_schedule_mark_applied(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Mark the draft (or the AUTO schedule) as set by hand: its program becomes expected."""
    loaded = _loaded(hass)
    if loaded is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    try:
        ctx = ScheduleContext(hass, *loaded)
    except (KeyError, TypeError, ValueError) as err:
        connection.send_error(msg["id"], "invalid_settings", str(err))
        return
    if ctx.runtime.control.enabled:
        # With control on the marked schedule is what the 60 s check enforces (D-114): marking
        # would write it within a minute without the write preview. Use "Wyślij" (D-116).
        connection.send_error(msg["id"], "control_on", "Control is on: send the schedule instead")
        return
    if msg["source"] == "auto":
        auto_schedule = ctx.runtime.auto.schedule
        if auto_schedule is None:
            connection.send_error(msg["id"], "no_plan", "There is no AUTO plan yet")
            return
        draft = auto_schedule
    else:
        draft = _current_draft(ctx)
    result, _ = ctx.compile(draft)
    if result.program is None:
        connection.send_error(msg["id"], "schedule_invalid", "Fix the schedule first")
        return
    now = dt_util.utcnow()
    ctx.runtime.backups.async_add(
        "schedule_applied", ctx.entry.options, ctx.runtime.schedule.as_dict()
    )
    await ctx.runtime.schedule.async_set_applied(AppliedSchedule(draft, result.program, now))
    ctx.runtime.audit.async_add(
        AuditEvent(
            ts=now,
            type=EventType.CONFIG_CHANGE,
            severity=Severity.INFO,
            key="schedule_marked_applied",
            params={"ranges": len(result.ranges), "source": msg["source"]},
            details={"program": [format_hmm(t) for t in result.program.times]},
        )
    )
    connection.send_result(msg["id"], ctx.view(draft))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/schedule/settings",
        vol.Optional("profiles"): dict,
        vol.Optional("installation"): dict,
    }
)
@websocket_api.require_admin
@_with_context
def ws_schedule_settings(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    ctx: ScheduleContext,
) -> None:
    """Save mode profiles and/or installation settings (``entry.options``)."""
    updates: dict[str, Any] = {}
    try:
        if "profiles" in msg:
            profiles = Profiles.from_dict(msg["profiles"])
            for mode_profile in (profiles.normal, profiles.charge, profiles.sell):
                issues = validate_hours(DaySchedule((mode_profile,) * HOURS_PER_DAY), ctx.limits)
                if issues:
                    connection.send_error(
                        msg["id"],
                        "invalid_profile",
                        f"{mode_profile.mode.value}: {', '.join(i.code for i in issues)}",
                    )
                    return
            updates[OPT_PROFILES] = profiles.to_dict()
        if "installation" in msg:
            updates[OPT_INSTALLATION] = InstallationSettings.from_dict(
                msg["installation"]
            ).to_dict()
    except (KeyError, TypeError, ValueError) as err:
        connection.send_error(msg["id"], "invalid_settings", str(err))
        return
    ctx.runtime.backups.async_add(
        "schedule_settings", ctx.entry.options, ctx.runtime.schedule.as_dict()
    )
    hass.config_entries.async_update_entry(ctx.entry, options={**ctx.entry.options, **updates})
    fresh = ScheduleContext(hass, ctx.entry, ctx.runtime)
    connection.send_result(msg["id"], fresh.view(_current_draft(fresh)))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/auto/get"})
@websocket_api.require_admin
@_with_context
def ws_auto_get(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    ctx: ScheduleContext,
) -> None:
    """AUTO state: adopted plan with reasons and its schedule view (instruction included)."""
    auto = ctx.runtime.auto
    schedule = auto.schedule
    connection.send_result(
        msg["id"],
        {**auto.view(), "schedule": ctx.view(schedule) if schedule is not None else None},
    )


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/auto/mode", vol.Required("mode"): vol.In(["manual", "auto"])}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_auto_mode(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Switch Manual / AUTO (AUTO is the shadow mode while control is off)."""
    loaded = _loaded(hass)
    if loaded is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    await loaded[1].auto.async_set_mode(msg["mode"])
    connection.send_result(msg["id"], loaded[1].auto.view())


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/auto/settings",
        vol.Optional("strategy"): vol.In([s.value for s in Strategy]),
        vol.Optional("arbitrage"): vol.In([m.value for m in ArbitrageMode]),
        vol.Optional("hysteresis_pln"): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
        vol.Optional("reserve_enabled"): bool,
        vol.Optional("reserve_soc"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
        vol.Optional("reserve_ready_hour"): vol.All(vol.Coerce(int), vol.Range(min=0, max=12)),
        vol.Optional("storm_entity"): vol.Any(None, str),
        vol.Optional("storm_reserve_soc"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
        vol.Optional("sell_threshold"): bool,
        vol.Optional("full_enabled"): bool,
        vol.Optional("full_days"): vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_DAYS)),
        vol.Optional("full_hours"): vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_HOURS)),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_auto_settings(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Change strategy, arbitrage (with the user's explicit consent in the panel) or hysteresis."""
    loaded = _loaded(hass)
    if loaded is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    entry, runtime = loaded
    auto = runtime.auto
    current = auto.settings
    updated = AutoSettings(
        strategy=Strategy(msg.get("strategy", current.strategy.value)),
        arbitrage=ArbitrageMode(msg.get("arbitrage", current.arbitrage.value)),
        hysteresis_pln=msg.get("hysteresis_pln", current.hysteresis_pln),
        reserve_enabled=msg.get("reserve_enabled", current.reserve_enabled),
        reserve_soc=msg.get("reserve_soc", current.reserve_soc),
        reserve_ready_hour=msg.get("reserve_ready_hour", current.reserve_ready_hour),
        storm_entity=msg.get("storm_entity", current.storm_entity) or None,
        storm_reserve_soc=msg.get("storm_reserve_soc", current.storm_reserve_soc),
        sell_threshold=msg.get("sell_threshold", current.sell_threshold),
        full_enabled=msg.get("full_enabled", current.full_enabled),
        full_days=msg.get("full_days", current.full_days),
        full_hours=msg.get("full_hours", current.full_hours),
    )
    if updated.storm_entity is not None and (
        updated.storm_entity.split(".", 1)[0] not in STORM_DOMAINS
        or hass.states.get(updated.storm_entity) is None
        or is_own_entity(hass, updated.storm_entity)
    ):
        connection.send_error(msg["id"], "invalid_storm_entity", updated.storm_entity)
        return
    if updated.arbitrage != current.arbitrage:
        runtime.audit.async_add(
            AuditEvent(
                ts=dt_util.utcnow(),
                type=EventType.CONFIG_CHANGE,
                severity=Severity.INFO
                if updated.arbitrage is ArbitrageMode.OFF
                else Severity.WARNING,
                key="arbitrage_changed",
                params={"mode": updated.arbitrage.value},
            )
        )
    runtime.backups.async_add("auto_settings", entry.options, runtime.schedule.as_dict())
    await auto.async_set_settings(updated)
    connection.send_result(msg["id"], auto.view())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/auto/storm_candidates"})
@websocket_api.require_admin
@callback
def ws_auto_storm_candidates(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """On/off entities that can raise the storm reserve, likely alerts first (D-146)."""
    loaded = _loaded(hass)
    if loaded is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    connection.send_result(msg["id"], {"candidates": loaded[1].auto.storm_candidates()})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/auto/history", vol.Optional("date"): cv.date}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_auto_history(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Plan vs reality of a local day of the last week (D-092)."""
    loaded = _loaded(hass)
    if loaded is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    _entry, runtime = loaded
    tz = dt_util.get_default_time_zone()
    now = dt_util.utcnow()
    today = now.astimezone(tz).date()
    day: date = msg.get("date") or today
    back = (today - day).days
    if not 0 <= back <= HISTORY_DAYS:
        connection.send_error(msg["id"], "invalid_date", "Only the last week is kept")
        return
    days = await runtime.stats.async_recent_days(back + 1, now)
    connection.send_result(
        msg["id"], history_payload(day, today, tz, runtime.auto.history.hours, days[0])
    )


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/auto/review"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_auto_review(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Week review of AUTO: stability, planned days, forecast accuracy (D-102, own records only)."""
    loaded = _loaded(hass)
    if loaded is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    _entry, runtime = loaded
    tz = dt_util.get_default_time_zone()
    now = dt_util.utcnow()
    today = now.astimezone(tz).date()
    recent = await runtime.stats.async_recent_days(HISTORY_DAYS, now)
    events = runtime.audit.events([EventType.PLAN, EventType.DATA_ISSUE], 5000)
    connection.send_result(
        msg["id"],
        review_payload(today, tz, history=runtime.auto.history.hours, recent=recent, events=events),
    )


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/auto/preview"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_auto_preview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return what AUTO would plan now, in Manual, with the draft's estimate (D-125).

    Nothing is adopted or controlled: information to compare with the Manual draft.
    """
    loaded = _loaded(hass)
    if loaded is None:
        connection.send_error(msg["id"], "not_configured", "VoltEMS is not configured")
        return
    entry, runtime = loaded
    preview = await runtime.auto.async_preview()
    schedule = runtime.auto.preview_schedule
    if preview.get("status") == "ok" and schedule is not None:
        ctx = ScheduleContext(hass, entry, runtime)
        result, _installation = ctx.compile(schedule)
        preview = {
            **preview,
            "range_count": len(result.ranges),
            "estimate": ctx.estimate(schedule),
        }
    connection.send_result(msg["id"], preview)


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the schedule commands."""
    for command in (
        ws_schedule_get,
        ws_schedule_save,
        ws_schedule_reset,
        ws_schedule_mark_applied,
        ws_schedule_settings,
        ws_auto_get,
        ws_auto_mode,
        ws_auto_settings,
        ws_auto_storm_candidates,
        ws_auto_history,
        ws_auto_review,
        ws_auto_preview,
    ):
        websocket_api.async_register_command(hass, command)
