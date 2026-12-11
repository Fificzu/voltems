"""Plan vs reality of a day (D-092): the AUTO plan in force each hour against Statistics.

Pure, shared with the simulator (D-148). ``plan_history`` records the hours in Home Assistant.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, tzinfo
from typing import Any, Final

from .stats.model import HourRecord, day_hours

PLANNED_FIELDS: Final = (
    "action",
    "level",
    "soc_start",
    "soc_end",
    "grid_import",
    "grid_export",
    "buy",
    "sell",
    "pv",
    "load",
    "reason",
    "fraction",  # share of the hour the entry covers (D-126); absent in older entries = 1
)


def _money(net_kwh: float, buy: float | None, sell: float | None) -> float | None:
    """Cost of a balanced hour (D-041): import at BUY, export at SELL; None when unknown."""
    if net_kwh >= 0:
        return net_kwh * buy if buy is not None else None
    return net_kwh * sell if sell is not None else None


def compare_day(
    starts: Sequence[datetime],
    planned: Mapping[str, Mapping[str, Any]],
    actual: Sequence[HourRecord],
) -> dict[str, Any]:
    """Rows of a local day (``starts`` = its hours in UTC) and the totals of comparable hours.

    ``actual`` lists the day's Statistics hours from midnight (settled and open). Money of the
    plan is its grid balance at the plan's prices (no battery wear), so both sides are the same
    kind of number.
    """
    rows: list[dict[str, Any]] = []
    plan_total = actual_total = 0.0
    compared = 0
    for index, start in enumerate(starts):
        p = planned.get(start.isoformat())
        a = actual[index] if index < len(actual) else None
        plan_row = None
        if p is not None:
            net = float(p.get("grid_import") or 0.0) - float(p.get("grid_export") or 0.0)
            plan_row = {**{f: p.get(f) for f in PLANNED_FIELDS}, "net_kwh": round(net, 3)}
            plan_row["cost"] = _round(_money(net, p.get("buy"), p.get("sell")))
        actual_row = None
        if a is not None and a.imp is not None and a.exp is not None:
            net = a.imp - a.exp
            actual_row = {
                "imp": a.imp,
                "exp": a.exp,
                "pv": a.pv,
                "load": a.load,
                "chg": a.chg,
                "dis": a.dis,
                "net_kwh": round(net, 3),
                "cost": _round(_money(net, a.buy, a.sell)),
            }
        if (
            plan_row is not None
            and actual_row is not None
            and plan_row["cost"] is not None
            and actual_row["cost"] is not None
        ):
            plan_total += plan_row["cost"]
            actual_total += actual_row["cost"]
            compared += 1
        rows.append(
            {
                "start": start.isoformat(),
                "planned": plan_row,
                "actual": actual_row,
                "soc_actual": p.get("soc_actual") if p is not None else None,
            }
        )
    return {
        "hours": rows,
        "totals": {
            "planned_pln": round(plan_total, 2),
            "actual_pln": round(actual_total, 2),
            "difference_pln": round(actual_total - plan_total, 2),
            "hours": compared,
        },
    }


def _round(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


HISTORY_DAYS: Final = 7  # days back the panel can open (the plan history keeps 8)


def history_payload(
    day: date,
    today: date,
    tz: tzinfo,
    planned: Mapping[str, Mapping[str, Any]],
    actual: Sequence[HourRecord],
) -> dict[str, Any]:
    """``voltems/auto/history`` of ``day`` (0..``HISTORY_DAYS`` back from ``today``)."""
    back = (today - day).days
    return {
        "date": day.isoformat(),
        "prev": (day - timedelta(days=1)).isoformat() if back < HISTORY_DAYS else None,
        "next": (day + timedelta(days=1)).isoformat() if back > 0 else None,
        **compare_day(day_hours(day, tz), planned, actual),
    }
