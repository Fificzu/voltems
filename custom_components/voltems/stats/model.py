"""Statistics model (E7, D-079): settled hours, periods and aggregation (pure functions).

A day is stored compactly as its local hours from midnight (23, 24 or 25 of them). Each hour
holds the kWh of the six energy counters and the BUY/SELL prices frozen when it was settled.
Import and export are netted within the hour before pricing (D-041), like today's money.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import StrEnum
from typing import Any, Final

KWH_DIGITS: Final = 3
PRICE_DIGITS: Final = 6
MIN_CHARGE_FOR_EFFICIENCY: Final = 0.5  # kWh: below that the ratio is noise


class Period(StrEnum):
    """Range of the statistics screen."""

    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


@dataclass(frozen=True, slots=True)
class HourRecord:
    """One settled hour: kWh per counter (None = no statistics) and frozen prices."""

    imp: float | None
    exp: float | None
    pv: float | None = None
    load: float | None = None
    chg: float | None = None
    dis: float | None = None
    buy: float | None = None
    sell: float | None = None

    def to_list(self) -> list[float | None]:
        """Compact form for the Store."""
        kwh = (self.imp, self.exp, self.pv, self.load, self.chg, self.dis)
        return [
            *(None if v is None else round(v, KWH_DIGITS) for v in kwh),
            None if self.buy is None else round(self.buy, PRICE_DIGITS),
            None if self.sell is None else round(self.sell, PRICE_DIGITS),
        ]

    @classmethod
    def from_list(cls, raw: Sequence[Any]) -> HourRecord:
        """Inverse of ``to_list``; raises on malformed data."""
        if len(raw) != 8:
            msg = f"hour record needs 8 values, got {len(raw)}"
            raise ValueError(msg)
        values = [None if v is None else float(v) for v in raw]
        return cls(*values)


@dataclass(slots=True)
class DayRecord:
    """Settled hours of one local day, from midnight; ``backfilled`` = BUY by today's tariff."""

    hours: list[HourRecord] = field(default_factory=list)
    backfilled: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Compact form for the Store."""
        raw: dict[str, Any] = {"h": [h.to_list() for h in self.hours]}
        if self.backfilled:
            raw["b"] = True
        return raw

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> DayRecord:
        """Inverse of ``to_dict``; raises on malformed data."""
        return cls([HourRecord.from_list(h) for h in raw["h"]], bool(raw.get("b", False)))


@dataclass(slots=True)
class Totals:
    """Money and energy of a range (hourly netted grid, D-041)."""

    sold_kwh: float = 0.0
    sold_pln: float = 0.0
    bought_kwh: float = 0.0
    bought_pln: float = 0.0
    pv_kwh: float = 0.0
    load_kwh: float = 0.0
    export_kwh: float = 0.0
    import_kwh: float = 0.0
    charge_kwh: float = 0.0
    discharge_kwh: float = 0.0
    hours: int = 0  # hours with grid data
    missing: int = 0  # past hours without data or without the price they need
    # Hour-by-hour shares (D-122): the sums of the hours where the counters needed are known.
    pv_basis_kwh: float = 0.0  # PV of the hours with PV, load and charge known
    pv_used_kwh: float = 0.0  # sum of min(PV, load + charge)
    load_basis_kwh: float = 0.0  # load of the hours with load, PV and discharge known
    load_own_kwh: float = 0.0  # sum of min(load, PV + discharge)

    @property
    def balance_pln(self) -> float:
        """Sold minus bought (energy only, no fixed fees)."""
        return self.sold_pln - self.bought_pln

    @property
    def export_exceeds_pv(self) -> bool:
        """More was exported than PV produced (a battery sale of grid energy)."""
        return self.export_kwh > self.pv_kwh

    @property
    def self_consumption(self) -> float | None:
        """Share of PV used on site (home or battery), 0..1, settled hour by hour (D-122).

        Each hour counts min(PV, load + charge). Daily sums (HA's (PV - export) / PV) break with
        a battery: a sale exports grid energy charged at night, so the share fell to "—".
        None without PV.
        """
        if self.pv_basis_kwh <= 0:
            return None
        return min(1.0, self.pv_used_kwh / self.pv_basis_kwh)

    @property
    def self_sufficiency(self) -> float | None:
        """Share of the consumption covered by PV and the battery, 0..1, hour by hour (D-122).

        Each hour counts min(load, PV + discharge); battery energy counts as own even when it
        was charged from the grid. Daily sums ((load - import) / load) fell to 0 % with night
        charging. None without consumption.
        """
        if self.load_basis_kwh <= 0:
            return None
        return min(1.0, self.load_own_kwh / self.load_basis_kwh)

    @property
    def battery_efficiency(self) -> float | None:
        """Discharged / charged (None when too little was charged to tell)."""
        if self.charge_kwh < MIN_CHARGE_FOR_EFFICIENCY:
            return None
        return self.discharge_kwh / self.charge_kwh

    def add(self, hour: HourRecord) -> None:
        """Settle one hour into the totals."""
        for name, value in (
            ("pv_kwh", hour.pv),
            ("load_kwh", hour.load),
            ("charge_kwh", hour.chg),
            ("discharge_kwh", hour.dis),
        ):
            if value is not None:
                setattr(self, name, getattr(self, name) + value)
        if hour.pv is not None and hour.load is not None and hour.chg is not None:
            self.pv_basis_kwh += hour.pv
            self.pv_used_kwh += min(hour.pv, hour.load + hour.chg)
        if hour.load is not None and hour.pv is not None and hour.dis is not None:
            self.load_basis_kwh += hour.load
            self.load_own_kwh += min(hour.load, hour.pv + hour.dis)
        if hour.imp is None or hour.exp is None:
            self.missing += 1
            return
        self.hours += 1
        self.export_kwh += hour.exp
        self.import_kwh += hour.imp
        balance = hour.imp - hour.exp
        if balance > 0:
            if hour.buy is None:
                self.missing += 1
                return
            self.bought_kwh += balance
            self.bought_pln += balance * hour.buy
        elif balance < 0:
            if hour.sell is None:
                self.missing += 1
                return
            self.sold_kwh -= balance
            self.sold_pln -= balance * hour.sell

    def merge(self, other: Totals) -> None:
        """Add another range's totals."""
        for name in Totals.__dataclass_fields__:
            setattr(self, name, getattr(self, name) + getattr(other, name))

    def to_dict(self) -> dict[str, Any]:
        """Payload for the panel."""
        efficiency = self.battery_efficiency
        consumption = self.self_consumption
        sufficiency = self.self_sufficiency
        return {
            "sold_kwh": round(self.sold_kwh, 3),
            "sold_pln": round(self.sold_pln, 2),
            "bought_kwh": round(self.bought_kwh, 3),
            "bought_pln": round(self.bought_pln, 2),
            "balance_pln": round(self.balance_pln, 2),
            "pv_kwh": round(self.pv_kwh, 3),
            "load_kwh": round(self.load_kwh, 3),
            "export_kwh": round(self.export_kwh, 3),
            "import_kwh": round(self.import_kwh, 3),
            "charge_kwh": round(self.charge_kwh, 3),
            "discharge_kwh": round(self.discharge_kwh, 3),
            "self_consumption": None if consumption is None else round(consumption, 3),
            "export_exceeds_pv": self.export_exceeds_pv,
            "self_sufficiency": None if sufficiency is None else round(sufficiency, 3),
            "battery_efficiency": None if efficiency is None else round(efficiency, 3),
            "hours": self.hours,
            "missing": self.missing,
        }


# ── periods ────────────────────────────────────────────────────────────


def period_range(period: Period, anchor: date) -> tuple[date, date]:
    """First day and the day after the last of the period containing ``anchor``."""
    match period:
        case Period.DAY:
            return anchor, anchor + timedelta(days=1)
        case Period.WEEK:
            first = anchor - timedelta(days=anchor.weekday())  # Monday
            return first, first + timedelta(days=7)
        case Period.MONTH:
            first = anchor.replace(day=1)
            return first, _add_months(first, 1)
        case Period.YEAR:
            first = anchor.replace(month=1, day=1)
            return first, first.replace(year=first.year + 1)


def shift(period: Period, anchor: date, steps: int) -> date:
    """First day of the period ``steps`` away (negative = back)."""
    first, end = period_range(period, anchor)
    match period:
        case Period.DAY | Period.WEEK:
            return first + (end - first) * steps
        case Period.MONTH:
            return _add_months(first, steps)
        case Period.YEAR:
            return first.replace(year=first.year + steps)


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def day_hours(day: date, tz: tzinfo) -> list[datetime]:
    """UTC starts of the local hours of a day (23, 24 or 25)."""
    start = datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)
    return [start + timedelta(hours=i) for i in range(int((end - start) / timedelta(hours=1)))]


# ── aggregation ────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Bucket:
    """One bar / list row: an hour (day view), a day (week, month) or a month (year)."""

    start: str  # ISO: UTC datetime of the hour, else the local date
    totals: Totals


@dataclass(frozen=True, slots=True)
class Summary:
    """Statistics of one period."""

    period: Period
    first: date
    end: date  # exclusive
    totals: Totals
    buckets: list[Bucket]
    backfilled: bool  # some day priced by today's tariff (prices back then may differ)


def _day_totals(
    record: DayRecord | None, day: date, today: date, tz: tzinfo, since: date | None
) -> Totals:
    totals = Totals()
    if day > today or (since is not None and day < since):
        return totals  # the future and days before the history are empty, not missing
    hours = record.hours if record is not None else []
    for hour in hours:
        totals.add(hour)
    if day < today:
        totals.missing += max(0, len(day_hours(day, tz)) - len(hours))
    return totals


def aggregate(  # noqa: PLR0913
    days: Mapping[date, DayRecord],
    period: Period,
    anchor: date,
    *,
    today: date,
    tz: tzinfo,
    since: date | None = None,
) -> Summary:
    """Totals and buckets of the period with ``anchor``.

    Days after ``today`` and before ``since`` (the first settled day) are empty, not missing.
    """
    first, end = period_range(period, anchor)
    totals = Totals()
    buckets: list[Bucket] = []
    in_range = list(_dates(first, end))
    if period is Period.DAY:
        record = days.get(first)
        starts = day_hours(first, tz)
        hours = record.hours if record is not None else []
        for index, start in enumerate(starts):
            bucket = Totals()
            if index < len(hours):
                bucket.add(hours[index])
            elif first < today and (since is None or first >= since):
                bucket.missing += 1  # today's hours not settled yet are simply empty
            buckets.append(Bucket(start.isoformat(), bucket))
        totals = _day_totals(record, first, today, tz, since)
    elif period is Period.YEAR:
        month = first
        while month < end:
            bucket = Totals()
            for day in _dates(month, _add_months(month, 1)):
                bucket.merge(_day_totals(days.get(day), day, today, tz, since))
            buckets.append(Bucket(month.isoformat(), bucket))
            totals.merge(bucket)
            month = _add_months(month, 1)
    else:
        for day in in_range:
            bucket = _day_totals(days.get(day), day, today, tz, since)
            buckets.append(Bucket(day.isoformat(), bucket))
            totals.merge(bucket)
    backfilled = any((r := days.get(d)) is not None and r.backfilled for d in in_range)
    return Summary(period, first, end, totals, buckets, backfilled)


def _dates(first: date, end: date) -> Iterable[date]:
    day = first
    while day < end:
        yield day
        day += timedelta(days=1)


# ── settlement ─────────────────────────────────────────────────────────

HOUR: Final = timedelta(hours=1)
COUNTERS: Final = 6  # imp, exp, pv, load, chg, dis


def closed_before(now: datetime, delay: timedelta) -> datetime:
    """Hours ending at or before this moment have their long-term statistics compiled."""
    return (now - delay).replace(minute=0, second=0, microsecond=0)


def build_day(  # noqa: PLR0913
    starts: Sequence[datetime],
    cutoff: datetime,
    changes: Mapping[datetime, Sequence[float | None]],
    prices: Mapping[datetime, tuple[float | None, float | None]],
    previous: DayRecord | None,
    *,
    backfilled: bool,
) -> DayRecord:
    """Settle the closed hours of a day (``starts`` = its local hours in UTC).

    kWh come from the latest statistics (a missing counter keeps the previous value). Prices are
    frozen: once an hour has a BUY or SELL price it is never replaced, so a later tariff change
    does not rewrite history; a missing price is filled when it becomes known.
    """
    old_hours = previous.hours if previous is not None else []
    hours: list[HourRecord] = []
    for index, start in enumerate(starts):
        if start + HOUR > cutoff:
            break
        old = old_hours[index] if index < len(old_hours) else None
        new = changes.get(start, (None,) * COUNTERS)
        before = old.to_list()[:COUNTERS] if old is not None else [None] * COUNTERS
        kwh = [n if n is not None else b for n, b in zip(new, before, strict=True)]
        buy, sell = prices.get(start, (None, None))
        if old is not None:
            buy = old.buy if old.buy is not None else buy
            sell = old.sell if old.sell is not None else sell
        imp, exp, pv, load, chg, dis = kwh
        hours.append(HourRecord(imp, exp, pv, load, chg, dis, buy, sell))
    return DayRecord(hours, previous.backfilled if previous is not None else backfilled)


def day_complete(record: DayRecord, expected_hours: int) -> bool:
    """All hours settled, with grid data and the price their balance needs."""
    if len(record.hours) < expected_hours:
        return False
    for hour in record.hours:
        if hour.imp is None or hour.exp is None:
            return False
        balance = hour.imp - hour.exp
        if (balance > 0 and hour.buy is None) or (balance < 0 and hour.sell is None):
            return False
    return True


# ── grid energy in the battery ─────────────────────────────────────────


BATTERY_SALE_KWH: Final = 0.5  # less is PV export or noise, not a sale


def _flows(hour: HourRecord) -> tuple[float, float, float, float, float] | None:
    values = (hour.pv, hour.load, hour.chg, hour.dis, hour.exp)
    if any(v is None for v in values):
        return None
    pv, load, chg, dis, exp = (float(v) for v in values)  # type: ignore[arg-type]
    return pv, load, chg, dis, exp


def _battery_export(surplus: float, chg: float, exp: float) -> float:
    """Export that did not come from the PV surplus left after charging: a battery sale."""
    return max(0.0, exp - max(0.0, surplus - chg))


def grid_energy(hours: Iterable[HourRecord]) -> float:
    """Estimate the grid-origin energy left in the battery after ``hours`` (kWh, D-085).

    Same bookkeeping as the planner: battery charging beyond the PV surplus came from the grid,
    and the house draws grid energy from the battery first (what left the battery and was not
    exported). Hours without the counters keep the estimate; callers cap it at the energy
    actually stored. Starting a few days back from zero is enough: the house uses it up.
    """
    g = 0.0
    for hour in hours:
        flows = _flows(hour)
        if flows is None:
            continue
        pv, load, chg, dis, exp = flows
        surplus = max(0.0, pv - load)
        g += max(0.0, chg - surplus)
        g = max(0.0, g - max(0.0, dis - _battery_export(surplus, chg, exp)))
    return g


def sold_from_battery(hour: HourRecord) -> bool:
    """Tell whether the battery sold at least ``BATTERY_SALE_KWH`` in the hour (D-088)."""
    flows = _flows(hour)
    if flows is None:
        return False
    pv, load, chg, _dis, exp = flows
    return _battery_export(max(0.0, pv - load), chg, exp) >= BATTERY_SALE_KWH
