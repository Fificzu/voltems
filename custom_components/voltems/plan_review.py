"""Week review of AUTO (E6, D-102): plan stability, what was planned, forecast accuracy.

Built only from VoltEMS's own records, never compared with another controller (its settings
may be changed by hand, so such a comparison means nothing): the plan history (D-092), the audit
log (plan adoptions with reasons, failures, computation time) and Statistics for the forecast
check (PV and consumption the plan assumed vs what was measured).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .audit.model import AuditEvent, EventType
from .stats.model import HourRecord, day_hours


def _planned_money(hour: Mapping[str, Any]) -> float | None:
    net = float(hour.get("grid_import") or 0.0) - float(hour.get("grid_export") or 0.0)
    price = hour.get("buy") if net >= 0 else hour.get("sell")
    return net * float(price) if price is not None else None


def _accuracy(planned: float, actual: float) -> float | None:
    """Share of the measured value the forecast got right (100 % = exact), None without data."""
    if actual <= 0:
        return None
    return max(0.0, 1 - abs(planned - actual) / actual)


def review_day(  # noqa: PLR0913 - explicit inputs of a pure function
    day: date,
    starts: Sequence[datetime],
    *,
    history: Mapping[str, Mapping[str, Any]],
    actual: Sequence[HourRecord],
    events: Iterable[AuditEvent],
    tz: tzinfo,
) -> dict[str, Any]:
    """One local day: plan adoptions and failures, the planned day and the forecast check."""
    reasons: Counter[str] = Counter()
    failures = 0
    durations: list[int] = []
    for event in events:
        if event.ts.astimezone(tz).date() != day:
            continue
        if event.type is EventType.PLAN and event.key == "auto_plan_adopted":
            reasons[str(event.params.get("reason"))] += 1
            ms = event.details.get("duration_ms")
            if isinstance(ms, int):
                durations.append(ms)
        elif event.type is EventType.DATA_ISSUE and event.key == "auto_plan_failed":
            failures += 1
    hours = 0
    cost = sell_kwh = sell_pln = charge_kwh = 0.0
    holds = 0
    pv_plan = pv_real = load_plan = load_real = 0.0
    compared = 0
    for index, start in enumerate(starts):
        planned = history.get(start.isoformat())
        if planned is None:
            continue
        hours += 1
        cost += _planned_money(planned) or 0.0
        action = planned.get("action")
        if action == "battery_sell":
            exported = float(planned.get("grid_export") or 0.0)
            sell_kwh += exported
            sell_pln += exported * float(planned.get("sell") or 0.0)
        elif action == "grid_charge":
            charge_kwh += max(
                0.0, float(planned.get("grid_import") or 0.0) - float(planned.get("load") or 0.0)
            )
        elif action == "hold":
            holds += 1
        record = actual[index] if index < len(actual) else None
        if record is not None and record.pv is not None and record.load is not None:
            compared += 1
            # An entry made mid-hour covers only the rest of it (D-126): scale to the full hour.
            share = float(planned.get("fraction") or 1.0)
            share = share if share > 0.05 else 1.0
            pv_plan += float(planned.get("pv") or 0.0) / share
            load_plan += float(planned.get("load") or 0.0) / share
            pv_real += record.pv
            load_real += record.load
    return {
        "date": day.isoformat(),
        "plans": dict(reasons),
        "plan_changes": sum(
            n
            for r, n in reasons.items()
            if r
            in {"better", "soc_drift", "grid_sale", "reserve_short", "storm_reserve", "full_charge"}
        ),
        "failures": failures,
        "duration_ms": {
            "avg": round(sum(durations) / len(durations)) if durations else None,
            "max": max(durations) if durations else None,
        },
        "planned": {
            "hours": hours,
            "cost_pln": round(cost, 2),
            "sell_kwh": round(sell_kwh, 2),
            "sell_pln": round(sell_pln, 2),
            "grid_charge_kwh": round(charge_kwh, 2),
            "hold_hours": holds,
        },
        "forecast": {
            "hours": compared,
            "pv_planned_kwh": round(pv_plan, 2),
            "pv_actual_kwh": round(pv_real, 2),
            "pv_accuracy": _round(_accuracy(pv_plan, pv_real)),
            "load_planned_kwh": round(load_plan, 2),
            "load_actual_kwh": round(load_real, 2),
            "load_accuracy": _round(_accuracy(load_plan, load_real)),
        },
    }


def review_totals(days: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Week totals; accuracy weighted by energy (hours without a plan do not count)."""

    def total(group: str, key: str) -> float:
        return sum(float(d[group][key]) for d in days)

    return {
        "plan_changes": sum(int(d["plan_changes"]) for d in days),
        "failures": sum(int(d["failures"]) for d in days),
        "planned_hours": int(total("planned", "hours")),
        "sell_kwh": round(total("planned", "sell_kwh"), 2),
        "sell_pln": round(total("planned", "sell_pln"), 2),
        "grid_charge_kwh": round(total("planned", "grid_charge_kwh"), 2),
        "pv_accuracy": _round(
            _accuracy(total("forecast", "pv_planned_kwh"), total("forecast", "pv_actual_kwh"))
        ),
        "load_accuracy": _round(
            _accuracy(total("forecast", "load_planned_kwh"), total("forecast", "load_actual_kwh"))
        ),
    }


def _round(value: float | None) -> float | None:
    return round(value, 3) if value is not None else None


def review_payload(
    today: date,
    tz: tzinfo,
    *,
    history: Mapping[str, Mapping[str, Any]],
    recent: Sequence[Sequence[HourRecord]],
    events: Sequence[AuditEvent],
) -> dict[str, Any]:
    """``voltems/auto/review``: the last ``len(recent)`` days, today first.

    ``recent`` lists the days' Statistics hours oldest first, today last.
    """
    days = [
        review_day(
            today - timedelta(days=back),
            day_hours(today - timedelta(days=back), tz),
            history=history,
            actual=recent[len(recent) - 1 - back],
            events=events,
            tz=tz,
        )
        for back in range(len(recent))
    ]
    return {"days": days, "totals": review_totals(days)}
