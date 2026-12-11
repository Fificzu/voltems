"""Plan vs reality (D-092): one plan per hour, a week kept, money on both sides."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from homeassistant.core import HomeAssistant
import pytest

from custom_components.voltems.plan_compare import compare_day
from custom_components.voltems.plan_history import PlanHistory
from custom_components.voltems.stats.model import HourRecord

H = datetime(2026, 11, 9, 13, tzinfo=UTC)


def planned(**kw: object) -> dict[str, object]:
    base = {
        "start": H.isoformat(),
        "action": "battery_sell",
        "level": 1.0,
        "soc_start": 68.0,
        "soc_end": 44.0,
        "grid_import": 0.0,
        "grid_export": 7.5,
        "buy": 1.19,
        "sell": 3.76,
        "pv": 0.35,
        "load": 0.8,
        "reason": "battery_sell",
        "cost": -27.0,  # with battery wear: not copied
    }
    return base | kw


async def test_history_keeps_the_first_plan_of_an_hour_for_a_week(hass: HomeAssistant) -> None:
    history = PlanHistory(hass)
    assert history.record(H, planned(), 67.5, H + timedelta(minutes=1)) is True
    assert history.record(H, planned(action="hold"), 70.0, H + timedelta(minutes=16)) is False
    assert history.hours[H.isoformat()]["action"] == "battery_sell"
    assert history.hours[H.isoformat()]["soc_actual"] == 67.5
    assert "cost" not in history.hours[H.isoformat()]
    later = H + timedelta(days=9)
    history.record(later, planned(start=later.isoformat()), None, later)
    assert list(history.hours) == [later.isoformat()]  # older than 8 days dropped


def test_compare_day_balances_both_sides_at_their_prices() -> None:
    starts = [H - timedelta(hours=1), H, H + timedelta(hours=1)]
    history = {
        H.isoformat(): {**planned(), "soc_actual": 67.5},
        (H + timedelta(hours=1)).isoformat(): {**planned(grid_export=0.0, grid_import=1.0)},
    }
    actual = [
        HourRecord(1.0, 0.0, buy=1.19, sell=1.0),  # no plan recorded for this hour
        HourRecord(0.0, 4.4, buy=1.19, sell=3.76),  # sold less than planned
    ]
    result = compare_day(starts, history, actual)
    first, second, third = result["hours"]
    assert first["planned"] is None
    assert first["actual"]["cost"] == pytest.approx(1.19)
    assert second["planned"]["cost"] == pytest.approx(-28.2)
    assert second["actual"]["cost"] == pytest.approx(-16.54)
    assert second["soc_actual"] == 67.5
    assert third["actual"] is None  # hour not in Statistics yet
    totals = result["totals"]
    assert totals["hours"] == 1
    assert totals["difference_pln"] == pytest.approx(11.66)  # reality cost 11.66 zl more
