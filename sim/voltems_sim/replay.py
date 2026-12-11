"""The simulated week: AUTO plans on forecasts, the house lives through reality (D-148).

From local midnight a week before the real today, hour after hour up to "now":

- AUTO plans at the start, every local midnight and when the battery drifts from the plan by
  more than ``SOC_DRIFT_FORCE_PP``; the integration's own ``adopt_reason`` decides whether the
  new plan replaces the adopted one, like Home Assistant (the reason goes to the log).
- The inverter follows the adopted schedule's hours against the measured PV and consumption
  (``draft_estimate``: the same hour model as the Manual estimate), so the SOC carries on from
  hour to hour and from day to day.
- Each hour leaves what Home Assistant would have: a Statistics hour (``HourRecord`` at the
  final prices), the plan entry in force with the SOC at its start (plan history) and the log
  events of the adoptions.

Hours are lived a segment at a time, up to the next reason to plan, so some lie after "now";
readers take only the hours started before it. The week is a function of the inputs only,
never of "now": moving the clock reads a longer or shorter part of it, a later "now" continues
it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
import time
from typing import Any, Final

from custom_components.voltems.audit.model import AuditEvent, EventType, Severity
from custom_components.voltems.auto_plan import (
    SOC_DRIFT_FORCE_PP,
    Adopted,
    adopt_reason,
    compute,
    plan_snapshot,
    prepare,
)
from custom_components.voltems.data.prices import PriceHour
from custom_components.voltems.plan_compare import PLANNED_FIELDS
from custom_components.voltems.planner.auto_settings import AutoSettings
from custom_components.voltems.planner.model import DaySchedule, HourSetting, Mode
from custom_components.voltems.planner.power import NOMINAL_VOLTAGE, charge_kw, discharge_kw
from custom_components.voltems.planner.settings import flat_schedule
from custom_components.voltems.schedule_view import ScheduleInputs, draft_estimate
from custom_components.voltems.stats.model import HourRecord

HOUR: Final = timedelta(hours=1)
WEEK_DAYS: Final = 7  # days played before the real today
# SOC the week starts with. Fixed: AUTO settles the battery into its rhythm within two or three
# days, so a choice here only changed the first days of the history (removed from the bar, 12.12).
WEEK_START_SOC: Final = 50.0


@dataclass(frozen=True, slots=True)
class Segment:
    """A stretch of an hour with steady power."""

    end: datetime
    soc: float  # SOC at its end (the SOC moves linearly within it)
    grid_kw: float  # > 0 imports
    battery_kw: float  # > 0 discharges (AC side)


@dataclass(frozen=True, slots=True)
class LivedHour:
    """One hour as it happened.

    The hour model gives only the hour's totals. ``segments`` say how the hour went inside: the
    battery works at the power its settings allow and rests once it reaches a limit (a real
    inverter charges at 10 kW for 20 minutes, not at 3.4 kW for an hour), and a Manual send
    changes control at the click. Without segments the hour is steady.
    """

    start: datetime
    soc_start: float
    soc_end: float
    record: HourRecord
    segments: tuple[Segment, ...] = ()

    @property
    def parts(self) -> tuple[Segment, ...]:
        """The hour's stretches of steady power (one when nothing changes inside it)."""
        if self.segments:
            return self.segments
        r = self.record
        battery = (r.dis or 0.0) - (r.chg or 0.0)
        house = (r.load or 0.0) - (r.pv or 0.0)
        return (Segment(self.start + HOUR, self.soc_end, house - battery, battery),)

    def _walk(self, moment: datetime) -> list[tuple[Segment, float, float]]:
        """Return (segment, hours of it before ``moment``, its length in hours) in order."""
        out: list[tuple[Segment, float, float]] = []
        t0 = self.start
        for seg in self.parts:
            length = (seg.end - t0) / HOUR
            gone = max(timedelta(0), min(seg.end, moment) - t0) / HOUR
            out.append((seg, min(gone, length), length))
            t0 = seg.end
        return out

    def at(self, moment: datetime) -> HourRecord:
        """Return the hour's record up to ``moment`` (the running hour so far)."""
        share = min(1.0, max(0.0, (moment - self.start) / HOUR))
        if share >= 1.0:
            return self.record
        r = self.record
        net = chg = dis = 0.0
        for seg, gone, _length in self._walk(moment):
            net += seg.grid_kw * gone
            chg += max(0.0, -seg.battery_kw) * gone
            dis += max(0.0, seg.battery_kw) * gone
        return HourRecord(
            round(max(0.0, net), 3), round(max(0.0, -net), 3),
            round((r.pv or 0.0) * share, 3), round((r.load or 0.0) * share, 3),
            round(chg, 3), round(dis, 3), r.buy, r.sell,
        )  # fmt: skip

    def power_at(self, moment: datetime) -> tuple[float, float, float, float]:
        """Return (PV, house, grid, battery) in kW at ``moment``.

        Grid > 0 imports, battery > 0 discharges.
        """
        r = self.record
        seg = next((s for s in self.parts if moment < s.end), self.parts[-1])
        return r.pv or 0.0, r.load or 0.0, seg.grid_kw, seg.battery_kw

    def soc_at(self, moment: datetime) -> float:
        """SOC at ``moment`` within the hour."""
        soc = self.soc_start
        for seg, gone, length in self._walk(moment):
            if gone < length:
                return round(soc + (seg.soc - soc) * (gone / length if length else 1.0), 1)
            soc = seg.soc
        return round(self.soc_end, 1)


@dataclass(slots=True)
class Week:
    """The lived hours so far and what AUTO kept about them."""

    start: datetime  # local midnight the week starts at (UTC)
    soc: float  # SOC at ``end``
    hours: list[LivedHour] = field(default_factory=list)
    planned: dict[str, dict[str, Any]] = field(default_factory=dict)  # plan history (D-092)
    events: list[AuditEvent] = field(default_factory=list)
    adopted: Adopted | None = None
    snapshot: dict[str, Any] | None = None

    @property
    def end(self) -> datetime:
        """Start of the first hour not lived yet."""
        return self.hours[-1].start + HOUR if self.hours else self.start

    def lived(self, moment: datetime) -> list[LivedHour]:
        """Hours started before ``moment``."""
        return [h for h in self.hours if h.start < moment]

    def running(self, moment: datetime) -> LivedHour | None:
        """Return the hour ``moment`` falls in, once lived."""
        return next((h for h in self.hours if h.start <= moment < h.start + HOUR), None)

    def day_records(self, day: date, moment: datetime, tz: tzinfo) -> list[HourRecord]:
        """Statistics hours of a local day up to ``moment`` (the running one so far)."""
        return [h.at(moment) for h in self.lived(moment) if h.start.astimezone(tz).date() == day]

    def plan_history(self, moment: datetime) -> dict[str, dict[str, Any]]:
        """Plan entries recorded by ``moment`` (each at its hour's start)."""
        return {k: v for k, v in self.planned.items() if datetime.fromisoformat(k) <= moment}

    def log(self, moment: datetime) -> list[AuditEvent]:
        """Log events up to ``moment``, newest first (like ``AuditLog.events``)."""
        return [e for e in reversed(self.events) if e.ts <= moment]


@dataclass(frozen=True, slots=True)
class World:
    """What the week is played with: inputs at a moment, AUTO settings, final prices."""

    inputs: Callable[[datetime, float], ScheduleInputs]  # forecast view (what AUTO sees)
    actual: Callable[[ScheduleInputs], ScheduleInputs]  # the same with measured PV and load
    auto: AutoSettings
    price_day: Callable[[date], list[PriceHour]]
    tz: tzinfo
    # Who runs the inverter from when, in time order: a Manual schedule the visitor sent (or
    # marked as set), or None when AUTO's plan takes over again. Before the first entry, AUTO.
    # Past hours never change: each entry only changes what follows it.
    timeline: tuple[tuple[datetime, DaySchedule | None], ...] = ()

    def control_at(self, moment: datetime) -> DaySchedule | None:
        """Return the Manual schedule running at ``moment``; None while AUTO's plan runs."""
        current: DaySchedule | None = None
        for since, control in self.timeline:
            if since > moment:
                break
            current = control
        return current

    def switch_in(self, hour: datetime) -> tuple[datetime, DaySchedule | None] | None:
        """Return the last change of control strictly inside ``hour``, if any."""
        inside = [(since, c) for since, c in self.timeline if hour < since < hour + HOUR]
        return inside[-1] if inside else None

    def resumes_at(self, hour: datetime) -> bool:
        """Tell whether AUTO takes over again exactly at the start of ``hour``."""
        return any(since == hour and c is None for since, c in self.timeline)


def extend(week: Week, world: World, until: datetime) -> None:
    """Live the hours up to the one containing ``until``."""
    while week.end <= until:
        start = week.end
        control = world.control_at(start)
        if control is None and (
            week.adopted is None
            or start.astimezone(world.tz).hour == 0
            or world.resumes_at(start)
            or _drift(week, start) > SOC_DRIFT_FORCE_PP
        ):
            _replan(week, world, start)
        if (switch := world.switch_in(start)) is not None:
            _switch(week, world, start, control, switch)
            continue
        _live(week, world, start, control)


def _drift(week: Week, start: datetime) -> float:
    expected = week.adopted.expected_soc.get(start.isoformat()) if week.adopted else None
    return abs(week.soc - expected) if expected is not None else 0.0


def _replan(week: Week, world: World, start: datetime, soc: float | None = None) -> None:
    """Plan at ``start`` (from ``soc``, default the hour's); adopt it when the integration would."""
    soc = week.soc if soc is None else soc
    inputs = world.inputs(start, soc)
    started = time.perf_counter()
    prepared = prepare(inputs, world.auto, storm=False)
    computed = compute(inputs, prepared)
    duration = round((time.perf_counter() - started) * 1000)
    if isinstance(computed, tuple):
        week.events.append(
            AuditEvent(
                start,
                EventType.DATA_ISSUE,
                Severity.WARNING,
                "auto_plan_failed",
                {"code": computed[0]},
            )
        )
        return
    plan = computed.plan
    reason, gain = adopt_reason(
        week.adopted,
        plan,
        computed.schedule,
        settings=prepared.settings,
        signature=prepared.signature,
        soc=soc,
        tz=world.tz,
        v_term=computed.v_term,
        hysteresis_pln=world.auto.hysteresis_pln,
    )
    if reason is None:
        return
    week.adopted = Adopted(
        computed.schedule,
        prepared.signature,
        computed.expected_soc(),
    )
    week.snapshot = plan_snapshot(computed, reason=reason, gain=gain)
    week.events.append(
        AuditEvent(
            start,
            EventType.PLAN,
            Severity.INFO,
            "auto_plan_adopted",
            {"reason": reason, "cost": round(plan.cost, 2), "gain": week.snapshot["gain_pln"]},
            {"notes": list(plan.notes), "duration_ms": duration},
        )
    )


def _schedule(week: Week, inputs: ScheduleInputs, manual: DaySchedule | None) -> DaySchedule:
    """Return the schedule the inverter runs: the sent Manual one, else AUTO's plan."""
    if manual is not None:
        return manual
    return week.adopted.schedule if week.adopted is not None else flat_schedule(inputs.profiles)


def _live(week: Week, world: World, start: datetime, manual: DaySchedule | None = None) -> None:
    """Follow the running schedule from ``start`` up to the next reason to plan or switch."""
    inputs = world.inputs(start, week.soc)
    actual = world.actual(inputs)
    schedule = _schedule(week, inputs, manual)
    estimate = draft_estimate(actual, schedule)
    rows = estimate["hours"] if estimate is not None else []
    measured = _measured(actual, start)
    if not rows:
        rows = [_idle(start, week.soc, *measured.get(start, (0.0, 0.0)))]
    for index, row in enumerate(rows):
        hour = datetime.fromisoformat(row["start"])
        if index > 0 and (
            hour.astimezone(world.tz).hour == 0
            or (manual is None and _drift(week, hour) > SOC_DRIFT_FORCE_PP)
            or world.switch_in(hour) is not None
            or world.control_at(hour) is not manual
        ):
            break
        work = _work(inputs, schedule, hour, world.tz)
        pv_kwh, load_kwh = measured.get(hour, (0.0, 0.0))
        net = float(row["grid_import"]) - float(row["grid_export"])
        segments = _steady(
            (hour, hour + HOUR), (week.soc, float(row["soc_end"])), net, load_kwh - pv_kwh, work
        )
        _record(week, world, hour, row, (pv_kwh, load_kwh), plan=manual is None, segments=segments)


def _switch(
    week: Week,
    world: World,
    start: datetime,
    current: DaySchedule | None,
    switch: tuple[datetime, DaySchedule | None],
) -> None:
    """Live an hour in which control changes: the running schedule up to then, the next after.

    A sent Manual schedule takes over at once; AUTO taking over again plans first, from the SOC
    of that moment, like the integration when its mode is switched. Up to the switch the hour
    goes exactly as it would have (the SOC the visitor saw is where the new control starts).
    """
    since, following = switch
    end = start + HOUR
    inputs = world.inputs(start, week.soc)
    actual = world.actual(inputs)
    pv_kwh, load_kwh = _measured(actual, start).get(start, (0.0, 0.0))
    house = load_kwh - pv_kwh  # kW: the hour's means
    schedule = _schedule(week, inputs, current)
    first = ((draft_estimate(actual, schedule) or {}).get("hours") or [None])[0] or _idle(
        start, week.soc, pv_kwh, load_kwh
    )
    whole = _steady(
        (start, end),
        (week.soc, float(first["soc_end"])),
        float(first["grid_import"]) - float(first["grid_export"]),
        house,
        _work(inputs, schedule, start, world.tz),
    )
    head = LivedHour(start, week.soc, float(first["soc_end"]), _NO_RECORD, tuple(whole))
    soc_pivot = head.soc_at(since)
    upto: list[Segment] = []
    for seg in whole:  # the hour as it went up to the switch
        if seg.end <= since:
            upto.append(seg)
            continue
        upto.append(Segment(since, soc_pivot, seg.grid_kw, seg.battery_kw))
        break
    if following is None:
        _replan(week, world, since, soc_pivot)
    later = world.inputs(since, soc_pivot)
    next_schedule = _schedule(week, later, following)
    rest = (1 - (since - start) / HOUR) or 1e-6
    then = ((draft_estimate(world.actual(later), next_schedule) or {}).get("hours") or [None])[
        0
    ] or _idle(start, soc_pivot, pv_kwh * rest, load_kwh * rest)
    tail = _steady(
        (since, end),
        (soc_pivot, float(then["soc_end"])),
        float(then["grid_import"]) - float(then["grid_export"]),
        house,
        _work(later, next_schedule, start, world.tz),
    )
    segments = (*upto, *tail)
    net = sum(seg.grid_kw * (seg.end - t0) / HOUR for seg, t0 in _starts(start, segments))
    row = {
        "start": start.isoformat(),
        "soc_end": then["soc_end"],
        "grid_import": max(0.0, net),
        "grid_export": max(0.0, -net),
    }
    _record(week, world, start, row, (pv_kwh, load_kwh), plan=current is None, segments=segments)


def _starts(start: datetime, segments: tuple[Segment, ...]) -> list[tuple[Segment, datetime]]:
    """Each segment with the moment it starts."""
    out: list[tuple[Segment, datetime]] = []
    t0 = start
    for seg in segments:
        out.append((seg, t0))
        t0 = seg.end
    return out


_NO_RECORD: Final = HourRecord(None, None)


def _work(
    inputs: ScheduleInputs, schedule: DaySchedule, hour: datetime, tz: tzinfo
) -> tuple[HourSetting, float, float]:
    """Return the hour's setting with the battery's voltage and reserve (full power)."""
    return (
        schedule.hours[hour.astimezone(tz).hour],
        inputs.battery_voltage or NOMINAL_VOLTAGE,
        float(inputs.battery.reserve_soc),
    )


def _steady(
    span: tuple[datetime, datetime],
    soc: tuple[float, float],
    grid_kwh: float,
    house_kw: float,
    work: tuple[HourSetting, float, float],
) -> tuple[Segment, ...]:
    """Segments of a stretch with one setting: full power up to a limit, then rest.

    ``grid_kwh`` is the stretch's net grid energy, ``house_kw`` the house's mean need beyond PV.
    """
    t0, t1 = span
    hours = (t1 - t0) / HOUR
    if hours <= 0:
        return ()
    battery_kwh = house_kw * hours - grid_kwh  # > 0 out of the battery
    active = _active(work, soc, house_kw, -battery_kwh / hours)
    if active >= 1.0:
        return (Segment(t1, soc[1], grid_kwh / hours, battery_kwh / hours),)
    battery_kw = battery_kwh / (hours * active)
    turn = t0 + (t1 - t0) * active
    return (
        Segment(turn, soc[1], house_kw - battery_kw, battery_kw),
        Segment(t1, soc[1], house_kw, 0.0),
    )


def _measured(inputs: ScheduleInputs, start: datetime) -> dict[datetime, tuple[float, float]]:
    """Measured (PV, load) of today and tomorrow from ``start``'s point of view."""
    day = start.astimezone(inputs.tz).date()
    out: dict[datetime, tuple[float, float]] = {}
    for d in (day, day + timedelta(days=1)):
        for row in inputs.forecast_day(d):
            out[row.start] = (row.pv.p50 if row.pv else 0.0, row.load or 0.0)
    return out


def _idle(start: datetime, soc: float, pv_kwh: float, load_kwh: float) -> dict[str, Any]:
    """Return an hour without an estimate (no data): the battery rests, the grid balances."""
    net = load_kwh - pv_kwh
    return {
        "start": start.isoformat(),
        "soc_start": soc,
        "soc_end": soc,
        "grid_import": max(0.0, net),
        "grid_export": max(0.0, -net),
    }


def _record(  # noqa: PLR0913 - one hour's pieces
    week: Week,
    world: World,
    start: datetime,
    row: Mapping[str, Any],
    measured: tuple[float, float],
    *,
    plan: bool = True,
    segments: tuple[Segment, ...] = (),
) -> None:
    """Keep the hour: its plan entry (AUTO only), the Statistics hour and the SOC it ends with."""
    pv_kwh, load_kwh = measured
    key = start.isoformat()
    if plan and week.snapshot is not None:
        planned = next((h for h in week.snapshot["hours"] if h.get("start") == key), None)
        if planned is not None:
            week.planned[key] = {
                **{f: planned.get(f) for f in PLANNED_FIELDS},
                "soc_actual": week.soc,
            }
    imp, exp = float(row["grid_import"]), float(row["grid_export"])
    battery = pv_kwh + imp - load_kwh - exp  # AC side: into the battery when positive
    price = _price(world, start)
    week.hours.append(
        LivedHour(
            start=start,
            soc_start=week.soc,
            soc_end=float(row["soc_end"]),
            segments=segments,
            record=HourRecord(
                imp=round(imp, 3),
                exp=round(exp, 3),
                pv=round(pv_kwh, 3),
                load=round(load_kwh, 3),
                chg=round(max(0.0, battery), 3),
                dis=round(max(0.0, -battery), 3),
                buy=price.buy_final_pln_kwh if price else None,
                sell=price.sell_final_pln_kwh if price else None,
            ),
        )
    )
    week.soc = float(row["soc_end"])


def _active(
    work: tuple[HourSetting, float, float],
    soc: tuple[float, float],
    house_kw: float,
    battery_kw: float,
) -> float:
    """Share of a stretch the battery works at full power (1 when it never stops early).

    Only a stretch that ends at a limit (the slot's SOC, 100 %, the reserve, the sale's stop) is
    shortened: the battery got there at the power the setting allows, then rested.
    ``battery_kw`` is the stretch's mean AC flow into the battery (negative: out of it).
    """
    if abs(battery_kw) < 0.05:
        return 1.0
    setting, voltage, reserve = work
    soc_start, soc_end = soc
    limits = {100.0, float(setting.tou_soc), float(reserve)}
    if setting.sell_stop_soc is not None:
        limits.add(float(setting.sell_stop_soc))
    if soc_end == soc_start or min(abs(soc_end - lim) for lim in limits) > 0.15:
        return 1.0
    if battery_kw > 0:  # charging: PV surplus, plus the grid in a charging slot
        grid = charge_kw(setting.grid_charge_current_a, voltage)
        grid = grid if setting.mode is Mode.CHARGE and setting.grid_charge else 0.0
        rate = min(charge_kw(setting.charge_current_a, voltage), max(0.0, -house_kw) + grid)
    else:  # discharging: the house, plus the export limit in a sale slot
        sale = setting.export_limit_w / 1000 if setting.mode is Mode.SELL else 0.0
        rate = min(
            discharge_kw(setting.discharge_current_a, voltage, None), max(0.0, house_kw) + sale
        )
    if rate <= 0:
        return 1.0
    share = abs(battery_kw) / rate
    return 1.0 if share >= 0.97 else max(share, 1 / 60)


def _price(world: World, start: datetime) -> PriceHour | None:
    day = start.astimezone(world.tz).date()
    return next((r for r in world.price_day(day) if r.start == start), None)
