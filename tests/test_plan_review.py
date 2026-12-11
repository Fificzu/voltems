"""Week review of AUTO (D-102): adoptions, planned day, forecast accuracy; own records only."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.audit.model import AuditEvent, EventType, Severity
from custom_components.voltems.plan_review import review_day, review_totals
from custom_components.voltems.stats.model import HourRecord, day_hours

TZ = ZoneInfo("Europe/Warsaw")
DAY = date(2026, 11, 10)
STARTS = day_hours(DAY, TZ)


def plan_event(ts: datetime, reason: str, ms: int) -> AuditEvent:
    return AuditEvent(
        ts, EventType.PLAN, Severity.INFO, "auto_plan_adopted", {"reason": reason},
        {"duration_ms": ms},
    )  # fmt: skip


def planned(action: str, **kw: float) -> dict[str, object]:
    base: dict[str, object] = {
        "action": action, "grid_import": 0.0, "grid_export": 0.0, "buy": 0.59, "sell": 1.0,
        "pv": 0.0, "load": 0.5,
    }  # fmt: skip
    return base | kw


def test_day_counts_changes_plans_and_forecast() -> None:
    noon = STARTS[12]
    events = [
        plan_event(noon, "first", 900),
        plan_event(noon + timedelta(hours=1), "better", 3500),
        plan_event(noon + timedelta(hours=2), "soc_drift", 600),
        plan_event(noon - timedelta(days=1), "better", 100),  # other day
        AuditEvent(noon, EventType.DATA_ISSUE, Severity.WARNING, "auto_plan_failed", {}),
    ]
    history = {
        STARTS[2].isoformat(): planned("grid_charge", grid_import=4.5, load=0.5),
        STARTS[11].isoformat(): planned("self_use", pv=3.0, load=1.0),
        STARTS[15].isoformat(): planned("battery_sell", grid_export=7.5, sell=3.76),
        STARTS[22].isoformat(): planned("hold", grid_import=0.5),
    }
    actual = [HourRecord(0.0, 0.0, pv=0.0, load=0.4) for _ in STARTS]
    actual[11] = HourRecord(0.0, 0.0, pv=2.5, load=1.2)
    day = review_day(DAY, STARTS, history=history, actual=actual, events=events, tz=TZ)
    assert day["plans"] == {"first": 1, "better": 1, "soc_drift": 1}
    assert day["plan_changes"] == 2  # first is not a change
    assert day["failures"] == 1
    assert day["duration_ms"] == {"avg": 1667, "max": 3500}
    p = day["planned"]
    assert p["hours"] == 4
    assert p["sell_kwh"] == pytest.approx(7.5)
    assert p["sell_pln"] == pytest.approx(28.2)
    assert p["grid_charge_kwh"] == pytest.approx(4.0)  # import minus the house
    assert p["hold_hours"] == 1
    f = day["forecast"]
    assert f["hours"] == 4
    assert f["pv_planned_kwh"] == pytest.approx(3.0)
    assert f["pv_actual_kwh"] == pytest.approx(2.5)
    assert f["pv_accuracy"] == pytest.approx(0.8)  # 1 - 0.5 / 2.5


def test_totals_weight_accuracy_by_energy() -> None:
    def day(pv_plan: float, pv_real: float) -> dict[str, object]:
        return {
            "plan_changes": 1, "failures": 0,
            "planned": {"hours": 24, "sell_kwh": 1.0, "sell_pln": 2.0, "grid_charge_kwh": 3.0},
            "forecast": {
                "pv_planned_kwh": pv_plan, "pv_actual_kwh": pv_real,
                "load_planned_kwh": 10.0, "load_actual_kwh": 0.0,
            },
        }  # fmt: skip

    totals = review_totals([day(9.0, 10.0), day(0.0, 0.0)])
    assert totals["plan_changes"] == 2
    assert totals["sell_pln"] == pytest.approx(4.0)
    assert totals["pv_accuracy"] == pytest.approx(0.9)
    assert totals["load_accuracy"] is None  # nothing measured: no accuracy, not 0 %


def test_empty_day_has_no_accuracy() -> None:
    day = review_day(DAY, STARTS, history={}, actual=[], events=[], tz=TZ)
    assert day["planned"]["hours"] == 0
    assert day["forecast"]["pv_accuracy"] is None
    assert day["duration_ms"] == {"avg": None, "max": None}
