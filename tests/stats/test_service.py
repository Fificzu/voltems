"""Statistics service (E7, D-079): hourly settlement, backfill, live today (fake sources)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant
import pytest

from custom_components.voltems.data.rce import RceHour
from custom_components.voltems.stats import service as stats_service
from custom_components.voltems.stats.model import Period, day_hours
from custom_components.voltems.stats.service import StatsService

TZ = ZoneInfo("Europe/Warsaw")
NOW = datetime(2026, 11, 6, 9, 20, tzinfo=UTC)  # Friday 10:20 local
TODAY = date(2026, 11, 6)
IDS = ("imp", "exp", "pv", "load", "chg", "dis")


@dataclass
class Row:
    start: datetime
    buy_final_pln_kwh: float | None
    sell_final_pln_kwh: float | None


class FakePrices:
    """RCE cache holds the last 3 days; BUY 0.5858 everywhere, SELL 0.45 when RCE is known."""

    def __init__(self) -> None:
        self.rce = SimpleNamespace(is_complete=lambda day: day >= TODAY - timedelta(days=2))

    def day(self, day: date) -> list[Row]:
        sell = 0.45 if self.rce.is_complete(day) or day == TODAY else None
        return [Row(s, 0.5858, sell) for s in day_hours(day, TZ)]

    def price_rce(self, rce_hours: Sequence[RceHour]) -> list[Row]:
        return [Row(h.start, 0.5858, None if h.pln_mwh is None else 0.30) for h in rce_hours]


@pytest.fixture
async def service(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> StatsService:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    mapping = SimpleNamespace(
        fields={
            name: SimpleNamespace(entity_id=entity_id)
            for name, entity_id in zip(stats_service.COUNTER_FIELDS, IDS, strict=True)
        }
    )
    svc = StatsService(hass, mapping, FakePrices())  # type: ignore[arg-type]
    first = TODAY - timedelta(days=20)
    calls: dict[str, Any] = {"pse": [], "periods": []}

    async def changes(
        _hass: HomeAssistant,
        ids: Sequence[str | None],
        start: datetime,
        end: datetime,
        period: str = "hour",
    ) -> dict[datetime, list[float | None]]:
        assert tuple(ids) == IDS
        calls["periods"].append(period)
        result: dict[datetime, list[float | None]] = {}
        hour = start
        while hour < end:
            if hour.astimezone(TZ).date() >= first:
                result[hour] = [0.5, 1.5, 2.0, 1.0, 0.4, 0.3]  # exports 1 kWh net
            hour += timedelta(hours=1)
        return result

    async def first_day(*_args: Any) -> date:
        return first

    async def fetch(_session: Any, day: date) -> dict[datetime, float]:
        calls["pse"].append(day)
        start = day_hours(day, TZ)[0]
        return {start + timedelta(minutes=15 * i): 300.0 for i in range(100)}

    monkeypatch.setattr(stats_service, "async_counter_changes", changes)
    monkeypatch.setattr(stats_service, "async_first_day", first_day)
    monkeypatch.setattr(stats_service, "async_fetch_day", fetch)
    monkeypatch.setattr(stats_service, "PSE_PAUSE", 0)
    svc.calls = calls  # type: ignore[attr-defined]
    return svc


async def test_settle_closes_hours_and_marks_late_days(service: StatsService) -> None:
    await service.async_settle(NOW)
    today = service.days[TODAY]
    assert len(today.hours) == 10  # 0:00-10:00 local closed at 10:20 (statistics at :15)
    assert today.backfilled is False
    assert today.hours[0].sell == 0.45
    yesterday = service.days[TODAY - timedelta(days=1)]
    assert len(yesterday.hours) == 24
    assert yesterday.backfilled is True  # first settled long after the day ended
    # Out of the RCE cache: SELL unknown, the day stays incomplete (retried, never guessed).
    old = service.days[TODAY - timedelta(days=5)]
    assert old.hours[0].sell is None
    assert service.calls["pse"] == []  # type: ignore[attr-defined]


async def test_backfill_fetches_old_days_once(service: StatsService) -> None:
    await service.async_backfill(NOW)
    assert min(service.days) == TODAY - timedelta(days=20)
    assert TODAY - timedelta(days=20) in service.calls["pse"]  # type: ignore[attr-defined]
    backfilled = service.days[TODAY - timedelta(days=15)]
    assert backfilled.backfilled is True
    assert backfilled.hours[0].sell == 0.30
    assert service.backfill_status()["done"] == service.backfill_status()["total"] > 0
    service.calls["pse"].clear()  # type: ignore[attr-defined]
    await service.async_backfill(NOW + timedelta(hours=1))
    assert service.backfill_status()["total"] == 0
    assert service.calls["pse"] == []  # type: ignore[attr-defined]


async def test_summary_adds_the_running_hour_from_5_minute_data(service: StatsService) -> None:
    await service.async_settle(NOW)
    summary = await service.async_summary(Period.DAY, TODAY, NOW)
    with_data = [b for b in summary.buckets if b.totals.hours]
    assert len(with_data) == 11  # 10 settled + the running 10:00-11:00 hour
    assert "5minute" in service.calls["periods"]  # type: ignore[attr-defined]
    assert summary.totals.sold_kwh == pytest.approx(11)
    assert summary.totals.sold_pln == pytest.approx(11 * 0.45)
    assert len(service.days[TODAY].hours) == 10  # live hours are not stored


async def test_recent_hours_include_the_open_ones(service: StatsService) -> None:
    # The planner's grid-energy estimate sees the running hour too (D-087).
    await service.async_settle(NOW)
    yesterday, today = await service.async_recent_days(2, NOW)
    assert len(yesterday) == 24
    assert len(today) == 11  # 10 settled + the running 10:00-11:00 hour
    assert len(service.days[TODAY].hours) == 10  # live hours are not stored


async def test_nothing_is_settled_without_statistics(
    service: StatsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def empty(*_args: Any, **_kw: Any) -> dict[datetime, list[float | None]]:
        return {}

    monkeypatch.setattr(stats_service, "async_counter_changes", empty)
    await service.async_settle(NOW)
    assert service.days == {}
