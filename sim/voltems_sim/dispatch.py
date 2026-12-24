"""Panel commands answered by the simulator: the same payloads as the integration's handlers.

Prices, forecast, schedule, AUTO, settings and the lived week (statistics, plan vs reality,
AUTO review) are computed here with the integration's own pure modules. Commands that only make
sense against a real inverter or Home Assistant (control, ToU snapshots, log, notifications,
backups) raise ``Unhandled``; the page answers those itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import date, timedelta
import time
from typing import Any, Final

from custom_components.voltems.audit.model import EventType
from custom_components.voltems.auto_plan import Computed, plan_snapshot, preview_payload
from custom_components.voltems.data.forecast_model import summarize
from custom_components.voltems.data.money import TodayMoney
from custom_components.voltems.data.rce import local_day_bounds
from custom_components.voltems.data.tariff_form import parse_tariff
from custom_components.voltems.data.tariffs import ResolvedTariff, resolve
from custom_components.voltems.payloads import (
    forecast_payload,
    prices_payload,
    products_payload,
    settings_payload,
    stats_payload,
    tariff_info,
)
from custom_components.voltems.plan_compare import HISTORY_DAYS as PLAN_HISTORY_DAYS
from custom_components.voltems.plan_compare import history_payload
from custom_components.voltems.plan_review import review_payload
from custom_components.voltems.planner.auto_settings import AutoSettings
from custom_components.voltems.planner.compiler import validate_hours
from custom_components.voltems.planner.model import (
    HOURS_PER_DAY,
    NORMAL_VARIANTS,
    DaySchedule,
    WorkMode,
    schedule_from_list,
)
from custom_components.voltems.planner.settings import InstallationSettings, Profiles
from custom_components.voltems.planner.strategies import ArbitrageMode, Strategy
from custom_components.voltems.schedule_view import build_view, safe_estimate
from custom_components.voltems.setup_logic import parse_battery
from custom_components.voltems.stats.model import DayRecord, HourRecord, Period, Totals, aggregate

from .config import options
from .engine import Applied, Engine

PAYLOAD_VERSION: Final = 1
SITE_NAME: Final = "Open-Meteo"
MAX_DAILY_BUDGET: Final = 50
HISTORY_DAYS: Final = 28
TEMPERATURE_DAYS_NEEDED: Final = 14
REVIEW_EVENTS: Final = 5000  # like the integration's handler


class SimError(Exception):
    """A command error with the integration's code (the panel shows its translation)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


class Unhandled(Exception):
    """The simulator does not answer this command; the page's mocks do."""


class Dispatcher:
    """Routes ``voltems/*`` messages to the engine."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._plan: tuple[tuple[Any, ...], Computed | tuple[str, str], int] | None = None
        self.auto_revision = 0

    # ── helpers ────────────────────────────────────────────────────────

    def _day(self, msg: Mapping[str, Any]) -> Any:
        today = self.engine.today
        return today + timedelta(days=1) if msg.get("day") == "tomorrow" else today

    def plan(self) -> tuple[Computed | tuple[str, str], int]:
        """AUTO's plan for now and how long it took (cached until the inputs change)."""
        engine = self.engine
        key = (engine.revision, engine.now, engine.auto, engine.profiles, engine.installation)
        if self._plan is None or self._plan[0] != key:
            started = time.perf_counter()
            result = engine.plan()
            self._plan = (key, result, round((time.perf_counter() - started) * 1000))
            self.auto_revision += 1
        return self._plan[1], self._plan[2]

    def _view(self, schedule: DaySchedule) -> dict[str, Any]:
        engine = self.engine
        return build_view(
            engine.inputs(),
            schedule,
            applied=engine.applied,
            sync_status="no_expected" if engine.applied is None else "in_sync",
            tou_revision=0,
        )

    def _draft(self) -> DaySchedule:
        engine = self.engine
        if engine.draft is None:
            engine.draft = engine.inputs().initial_draft()
        return engine.draft

    def auto_view(self) -> dict[str, Any]:
        """``AutoService.view()`` of the simulated installation."""
        engine = self.engine
        result, duration = self.plan()
        error = result[0] if isinstance(result, tuple) else None
        return {
            "mode": engine.mode,
            "settings": engine.auto.to_dict(),
            "error": error,
            "checked_at": engine.now.isoformat(),
            "revision": self.auto_revision,
            "duration_ms": duration,
            # No statistics here: the whole time is planning and slot fitting (D-103).
            "timing": {"history_ms": 0, "plan_ms": duration, "fit_ms": 0},
            "plan": None if error else plan_snapshot(result, reason="first", gain=None),  # type: ignore[arg-type]
            "reserve_available": engine.inputs().zone_count > 1,
            "storm_active": False,
            "full_charge": None,  # no battery history here
        }

    # ── entry point ────────────────────────────────────────────────────

    def handle(self, msg: Mapping[str, Any]) -> Any:
        """Answer one message; raises ``SimError`` or ``Unhandled``."""
        kind = str(msg.get("type", "")).removeprefix("voltems/")
        handler = getattr(self, "cmd_" + kind.replace("/", "_"), None)
        if handler is None:
            raise Unhandled(kind)
        return handler(msg)

    # ── panel snapshot ─────────────────────────────────────────────────

    def subscribe_payload(self) -> dict[str, Any]:
        """Build what ``voltems/subscribe`` streams (``websocket_api.build_payload``)."""
        engine = self.engine
        live = engine.live()
        derived = engine.derived
        hour = live.hour
        now_iso = engine.now.isoformat()
        state: dict[str, Any] | None = None
        if hour is not None:
            # Power now: the battery may work at full power for part of the hour, then rest.
            pv_kw, load_kw, grid_kw, battery_kw = hour.power_at(engine.now)
            pv_w, load_w, grid_w = pv_kw * 1000, load_kw * 1000, grid_kw * 1000
            state = {
                "read_at": now_iso,
                "heartbeat_at": now_iso,
                "battery_soc": live.soc,
                "battery_power_w": round(battery_kw * 1000, 1),
                "pv_power_w": round(pv_w, 1),
                "grid_power_w": round(grid_w, 1),
                "load_power_w": round(load_w, 1),
                "battery_temperature_c": 24.0,
                "battery_voltage_v": 52.8,
                "inverter_temperature_dc_c": 31.0,
                "inverter_temperature_ac_c": 42.0,
                "pv_strings_w": [round(pv_w / 2, 1), round(pv_w / 2, 1), None, None],
                "grid_phases_w": [round(grid_w / 3, 1)] * 3,
                "load_phases_w": [round(load_w / 3, 1)] * 3,
                "fault": None,
            }
        today = self._today()
        now_price = next(
            (
                r
                for r in engine.price_day(engine.today)
                if r.start <= engine.now < r.start + timedelta(hours=1)
            ),
            None,
        )
        return {
            "v": PAYLOAD_VERSION,
            "configured": True,
            "version": None,
            "status": "ok",
            "issues": [],
            "features": {"read": True, "tou": True, "control": True},
            "mode": engine.mode,
            "control_enabled": False,
            # The simulator never controls anything: AUTO only proposes (shadow mode).
            "execution": {
                "state": "off",
                "held": [],
                "tou": "no_expected",
                "work_mode": None,
                "read_at": engine.now.isoformat(),
                "applied_source": None,
                "applied_at": None,
                "last_send_ok": None,
                "last_send_at": None,
                "auto_pending": False,
                "auto_decision": None,
            },
            "battery": {
                "capacity_kwh": derived.battery.capacity_kwh,
                "reserve_soc": derived.battery.reserve_soc,
                "soc_min": derived.capabilities.soc_min,
            },
            "state": state,
            "today": self._today_payload(today),
            "prices": {
                "revision": engine.revision,
                "tariff_configured": True,
                "now": now_price.to_dict() if now_price is not None else None,
                "today_money": TodayMoney(
                    bought_pln=today.bought_pln,
                    sold_pln=today.sold_pln,
                    bought_kwh=today.bought_kwh,
                    sold_kwh=today.sold_kwh,
                    complete=today.missing == 0,
                ).to_dict(),
            },
            "forecast": {"revision": engine.revision, "configured": True},
            "tou": {"revision": 0, "status": "no_expected"},
            "auto": {
                "mode": engine.mode,
                "revision": self.auto_revision,
                "error": None,
                "vs_baseline_pln": None,
                "horizon_end": None,
            },
            "stats": {"revision": engine.revision},
        }

    def _today(self) -> Totals:
        """Today so far: the same lived hours as the statistics."""
        engine = self.engine
        totals = Totals()
        for record in engine.week().day_records(engine.today, engine.now, engine.tz):
            totals.add(record)
        return totals

    def _today_payload(self, totals: Totals) -> dict[str, Any]:
        engine = self.engine
        start, _end = local_day_bounds(engine.today, engine.tz)
        return {
            "since": start.astimezone(engine.tz).isoformat(),
            "pv_kwh": round(totals.pv_kwh, 1),
            "load_kwh": round(totals.load_kwh, 1),
            "grid_import_kwh": round(totals.import_kwh, 1),
            "grid_export_kwh": round(totals.export_kwh, 1),
            "battery_charge_kwh": round(totals.charge_kwh, 1),
            "battery_discharge_kwh": round(totals.discharge_kwh, 1),
            "source": "inverter",
        }

    # ── the lived week ─────────────────────────────────────────────────

    def _first_day(self) -> date:
        return self.engine.week().start.astimezone(self.engine.tz).date()

    def _records(self, day: date) -> list[HourRecord]:
        engine = self.engine
        return engine.week().day_records(day, engine.now, engine.tz)

    def cmd_stats_get(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/stats/get``: the week's hours, as Statistics would have settled them."""
        engine = self.engine
        try:
            period = Period(str(msg.get("period", Period.DAY.value)))
            asked = date.fromisoformat(str(msg["date"])) if msg.get("date") else None
        except ValueError as err:
            raise SimError("invalid_format", str(err)) from err
        today = engine.today
        anchor = min(asked or today, today)
        first = self._first_day()
        days = {
            first + timedelta(days=n): DayRecord(self._records(first + timedelta(days=n)))
            for n in range((today - first).days + 1)
        }
        summary = aggregate(days, period, anchor, today=today, tz=engine.tz, since=first)
        return stats_payload(
            summary,
            anchor=anchor,
            today=today,
            earliest=first,
            revision=engine.revision,
            backfill={"running": False, "done": 0, "total": 0, "first": first.isoformat()},
        )

    def cmd_auto_history(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/auto/history``: plan vs reality of a day of the lived week."""
        engine = self.engine
        today = engine.today
        try:
            day = date.fromisoformat(str(msg["date"])) if msg.get("date") else today
        except ValueError as err:
            raise SimError("invalid_format", str(err)) from err
        if not 0 <= (today - day).days <= PLAN_HISTORY_DAYS:
            raise SimError("invalid_date", "Only the last week is kept")
        planned = engine.week().plan_history(engine.now)
        return history_payload(day, today, engine.tz, planned, self._records(day))

    def cmd_auto_review(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/auto/review``: the AUTO week review of the lived week."""
        engine = self.engine
        week = engine.week()
        today = engine.today
        wanted = {EventType.PLAN, EventType.DATA_ISSUE}
        events = [e for e in week.log(engine.now) if e.type in wanted][:REVIEW_EVENTS]
        return review_payload(
            today,
            engine.tz,
            history=week.plan_history(engine.now),
            recent=[
                self._records(today - timedelta(days=back))
                for back in range(PLAN_HISTORY_DAYS - 1, -1, -1)
            ],
            events=events,
        )

    # ── prices and forecast ────────────────────────────────────────────

    def cmd_prices_get(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/prices/get``."""
        engine = self.engine
        day = self._day(msg)
        rows = engine.price_day(day)
        return prices_payload(
            day,
            revision=engine.revision,
            rce_complete=bool(rows) and all(r.sell_final_pln_kwh is not None for r in rows),
            vat_rate=engine.catalog.vat_rate,
            tariff=tariff_info(engine_tariff(engine), engine.derived.selection, None),
            sell=engine.sell,
            rows=rows,
        )

    def cmd_forecast_get(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/forecast/get``."""
        engine = self.engine
        day = self._day(msg)
        rows = engine.forecast_day(day)
        is_today = day == engine.today
        heating = "heat_pump" in engine.config.addons
        return forecast_payload(
            day,
            revision=engine.revision,
            solcast={
                "status": "ok",
                "last_fetch": engine.now.isoformat(),
                "next_update": (engine.now + timedelta(hours=3)).isoformat(),
                "used_today": 0,
                "daily_budget": 0,
                "sites": [SITE_NAME],
            },
            consumption={
                "history_days": HISTORY_DAYS,
                "learning": False,
                "full_days": HISTORY_DAYS,
                "model": "v3" if heating else "v2",
                "heating": heating,
                "temperature_source": None,
                "temperature_days": HISTORY_DAYS if heating else 0,
                "temperature_needed": TEMPERATURE_DAYS_NEEDED,
                "open_meteo": heating,
                "accuracy": None,
                "rhythm": {
                    "enabled": False,
                    "ready": False,
                    "morning_days": 0,
                    "evening_days": 0,
                    "needed": 7,
                    "today": None,
                },
            },
            accuracy=None,
            summary=summarize(rows, engine.now if is_today else None, None),
            rows=rows,
        )

    # ── schedule ───────────────────────────────────────────────────────

    def cmd_schedule_get(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/schedule/get``."""
        return self._view(self._draft())

    def cmd_schedule_save(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/schedule/save``: replace the draft."""
        hours = msg.get("hours")
        if not isinstance(hours, list) or len(hours) != HOURS_PER_DAY:
            raise SimError("invalid_format", "hours: 24 items")  # the handler's schema
        try:
            draft = schedule_from_list(hours)
        except (KeyError, TypeError, ValueError) as err:
            raise SimError("invalid_schedule", str(err)) from err
        self.engine.draft = draft
        return self._view(draft)

    def cmd_schedule_reset(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/schedule/reset``: back to the applied or a fresh draft."""
        engine = self.engine
        if msg.get("source") == "applied" and engine.applied is not None:
            draft = engine.applied.hours
        elif msg.get("source") == "inverter":
            raise SimError("tou_unreadable", "The simulator has no inverter program")
        else:
            draft = engine.inputs().initial_draft()
        engine.draft = draft
        return self._view(draft)

    def cmd_schedule_mark_applied(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/schedule/mark_applied``."""
        engine = self.engine
        if msg.get("source") == "auto":
            result, _ = self.plan()
            if isinstance(result, tuple):
                raise SimError("no_plan", "There is no AUTO plan yet")
            draft = result.schedule
        else:
            draft = self._draft()
        compiled, _ = engine.inputs().compile(draft)
        if compiled.program is None:
            raise SimError("schedule_invalid", "Fix the schedule first")
        engine.applied = Applied(draft, compiled.program, engine.now)
        if engine.mode == "manual":
            engine.timeline.append((engine.now, draft))  # the inverter runs it from now on
        return self._view(draft)

    def cmd_schedule_settings(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/schedule/settings``: mode profiles and installation."""
        engine = self.engine
        try:
            if "profiles" in msg:
                profiles = Profiles.from_dict(msg["profiles"])
                limits = engine.derived.limits
                for profile in (profiles.normal, profiles.charge, profiles.sell):
                    issues = validate_hours(DaySchedule((profile,) * HOURS_PER_DAY), limits)
                    if issues:
                        codes = ", ".join(i.code for i in issues)
                        raise SimError("invalid_profile", f"{profile.mode.value}: {codes}")
                engine.profiles = profiles
            if "installation" in msg:
                engine.installation = InstallationSettings.from_dict(msg["installation"])
        except (KeyError, TypeError, ValueError) as err:
            raise SimError("invalid_settings", str(err)) from err
        return self._view(self._draft())

    # ── AUTO ───────────────────────────────────────────────────────────

    def cmd_auto_get(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/auto/get``."""
        result, _ = self.plan()
        schedule = None if isinstance(result, tuple) else result.schedule
        return {**self.auto_view(), "schedule": self._view(schedule) if schedule else None}

    def cmd_auto_mode(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/auto/mode``."""
        mode = msg.get("mode")
        if mode not in ("manual", "auto"):
            raise SimError("invalid_format", "mode")
        engine = self.engine
        if engine.mode == "manual" and mode == "auto":
            engine.timeline.append((engine.now, None))  # AUTO's plan runs the inverter again
        engine.mode = str(mode)
        return self.auto_view()

    def cmd_auto_settings(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/auto/settings``."""
        current = self.engine.auto
        try:
            updated = AutoSettings(
                strategy=Strategy(msg.get("strategy", current.strategy.value)),
                arbitrage=ArbitrageMode(msg.get("arbitrage", current.arbitrage.value)),
                hysteresis_pln=float(msg.get("hysteresis_pln", current.hysteresis_pln)),
                reserve_enabled=bool(msg.get("reserve_enabled", current.reserve_enabled)),
                reserve_soc=int(msg.get("reserve_soc", current.reserve_soc)),
                reserve_ready_hour=int(msg.get("reserve_ready_hour", current.reserve_ready_hour)),
                storm_entity=None,
                storm_reserve_soc=int(msg.get("storm_reserve_soc", current.storm_reserve_soc)),
                sell_threshold=bool(msg.get("sell_threshold", current.sell_threshold)),
                full_enabled=bool(msg.get("full_enabled", current.full_enabled)),
                full_days=int(msg.get("full_days", current.full_days)),
                full_hours=int(msg.get("full_hours", current.full_hours)),
            )
            AutoSettings.from_dict(updated.to_dict())  # the integration's range checks
        except (TypeError, ValueError) as err:
            raise SimError("invalid_format", str(err)) from err
        if msg.get("storm_entity"):
            raise SimError("invalid_storm_entity", str(msg["storm_entity"]))
        self.engine.with_settings(updated)
        return self.auto_view()

    def cmd_auto_storm_candidates(self, msg: Mapping[str, Any]) -> list[dict[str, str]]:
        """``voltems/auto/storm_candidates``: none here."""
        return []

    def cmd_auto_preview(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/auto/preview`` (Manual only)."""
        engine = self.engine
        if engine.mode == "auto":
            return {"status": "auto"}
        result, _ = self.plan()
        if isinstance(result, tuple):
            return {"status": "error", "error": result[0], "computed_at": engine.now.isoformat()}
        inputs = engine.inputs()
        compiled, _ = inputs.compile(result.schedule)
        return {
            **preview_payload(result, engine.auto, engine.now),
            "range_count": len(compiled.ranges),
            "estimate": safe_estimate(inputs, result.schedule),
        }

    # ── settings ───────────────────────────────────────────────────────

    def cmd_settings_get(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/settings/get``."""
        engine = self.engine
        return settings_payload(
            {
                **options(engine.derived, engine.auto, engine.mode),
                "battery": engine.battery_settings().to_dict(),
                "installation": (engine.installation or engine.derived.installation).to_dict(),
                "sell": engine.sell.to_dict(),
            },
            inverter={"preset": "simulator", "fields": 0, "soc_min": engine.derived.limits.soc_min},
            catalog=engine.catalog,
            selection=engine.derived.selection,
            solcast={"configured": True, "sites": [SITE_NAME], "daily_budget": None},
            max_daily_budget=MAX_DAILY_BUDGET,
        )

    def cmd_settings_battery(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/settings/battery``: the panel's battery form changes the simulation."""
        engine = self.engine
        try:
            settings, errors = parse_battery(
                msg["battery"], engine.derived.limits.soc_min, engine.battery_settings()
            )
        except KeyError, TypeError, ValueError:
            settings, errors = None, {"base": "invalid_number"}
        if settings is None:
            return {"saved": False, "errors": errors}
        engine.configure(
            replace(
                engine.config,
                battery_kwh=settings.capacity_kwh,
                reserve_soc=max(settings.reserve_soc, engine.derived.limits.soc_min),
            )
        )
        engine.battery = settings
        return {"saved": True, "errors": {}}

    def cmd_settings_tariff(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/settings/tariff``: validated like Home Assistant; no dynamic prices here."""
        engine = self.engine
        dynamic = msg.get("dynamic") or {}
        if dynamic.get("entity_id"):
            return {"saved": False, "errors": {"dynamic": "dynamic_invalid"}}
        choice, error = parse_tariff(
            engine.catalog,
            osd=str(msg.get("osd", "")),
            product=str(msg.get("product", "")),
            meter_clock=str(msg.get("meter_clock", "")),
            sell=msg.get("sell") or {},
            dynamic=dynamic,
        )
        if choice is None:
            return {"saved": False, "errors": {"base": error or "tariff_invalid"}}
        selection = choice.selection
        engine.configure(
            replace(
                engine.config,
                osd=selection.osd,
                product=f"{selection.seller}/{selection.product}",
                meter_clock=selection.meter_clock,
            )
        )
        engine.sell = choice.sell
        engine.configure()  # prices again with the sell rule
        return {"saved": True, "errors": {}}

    def cmd_settings_installation(self, msg: Mapping[str, Any]) -> dict[str, Any]:
        """``voltems/settings/installation``: how the house loads are connected."""
        engine = self.engine
        try:
            variant = WorkMode(str(msg.get("normal_variant")))
        except ValueError as err:
            raise SimError("invalid_format", "normal_variant") from err
        if variant not in NORMAL_VARIANTS:
            raise SimError("invalid_format", "normal_variant")
        current = engine.installation or engine.derived.installation
        engine.installation = replace(current, normal_variant=variant)
        return {"saved": True, "errors": {}}

    def cmd_settings_products(self, msg: Mapping[str, Any]) -> list[dict[str, Any]]:
        """``voltems/settings/products``."""
        return products_payload(self.engine.catalog, str(msg.get("osd", "")))


def engine_tariff(engine: Engine) -> ResolvedTariff | None:
    """Resolve the tariff of the simulated installation."""
    return resolve(engine.catalog, engine.derived.selection)
