"""RCE cache, schedule and backoff (D-039)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
import pytest

from custom_components.voltems.data import rce_source
from custom_components.voltems.data.rce import RceError, parse_records
from custom_components.voltems.data.rce_source import (
    BACKOFF_MAX,
    STORAGE_KEY,
    DayState,
    RceSource,
    backoff,
    due_days,
)

WARSAW = ZoneInfo("Europe/Warsaw")
TODAY = date(2026, 11, 5)
TOMORROW = date(2026, 11, 6)
MORNING = datetime(2026, 11, 5, 9, 0, tzinfo=UTC)  # 10:00 local
AFTERNOON = datetime(2026, 11, 5, 12, 30, tzinfo=UTC)  # 13:30 local
HISTORY = [TODAY - timedelta(days=n) for n in range(1, 8)]
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "rce"


def _quarters() -> dict[datetime, float]:
    payload: dict[str, Any] = json.loads((FIXTURES / "2026-11-05.json").read_text())
    return parse_records(payload["value"])


def _complete(fetched_at: datetime, attempted_at: datetime | None = None) -> DayState:
    return DayState(
        quarters={MORNING + timedelta(minutes=15 * i): 1.0 for i in range(96)},
        fetched_at=fetched_at,
        attempted_at=attempted_at,
    )


# ── schedule (pure) ─────────────────────────────────────────────────────


def test_empty_cache_fetches_today_then_history_but_not_tomorrow_before_1330() -> None:
    assert due_days(MORNING, WARSAW, {}) == [TODAY, *HISTORY]


def test_tomorrow_is_fetched_from_1330() -> None:
    assert due_days(AFTERNOON, WARSAW, {})[:2] == [TODAY, TOMORROW]


def test_restored_complete_cache_needs_nothing() -> None:
    days = {day: _complete(MORNING - timedelta(hours=1)) for day in [TODAY, *HISTORY]}
    assert due_days(MORNING, WARSAW, days) == []


def test_complete_today_is_refreshed_after_6_hours() -> None:
    days = {day: _complete(MORNING - timedelta(hours=7)) for day in [TODAY, *HISTORY]}
    assert due_days(MORNING, WARSAW, days) == [TODAY]


def test_unpublished_tomorrow_is_retried_every_15_minutes() -> None:
    complete = {day: _complete(AFTERNOON) for day in [TODAY, *HISTORY]}
    waiting = DayState(attempted_at=AFTERNOON)
    days = {**complete, TOMORROW: waiting}
    assert due_days(AFTERNOON + timedelta(minutes=14), WARSAW, days) == []
    assert due_days(AFTERNOON + timedelta(minutes=15), WARSAW, days) == [TOMORROW]


def test_errors_back_off() -> None:
    complete = {day: _complete(MORNING) for day in HISTORY}
    failing = DayState(attempted_at=MORNING, failures=2)
    days = {**complete, TODAY: failing}
    assert due_days(MORNING + timedelta(minutes=9), WARSAW, days) == []
    assert due_days(MORNING + timedelta(minutes=10), WARSAW, days) == [TODAY]


def test_backoff_grows_and_is_capped() -> None:
    assert backoff(0) == timedelta(0)
    assert backoff(1) == timedelta(minutes=5)
    assert backoff(3) == timedelta(minutes=20)
    assert backoff(10) == BACKOFF_MAX


# ── source with HA ──────────────────────────────────────────────────────


class _FakeApi:
    def __init__(self) -> None:
        self.calls: list[date] = []
        self.fail = False

    async def fetch(self, _session: object, day: date) -> dict[datetime, float]:
        self.calls.append(day)
        if self.fail:
            raise RceError("HTTP 503")
        return _quarters() if day == TODAY else {}


@pytest.fixture
async def api(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> _FakeApi:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    fake = _FakeApi()
    monkeypatch.setattr(rce_source, "async_fetch_day", fake.fetch)
    return fake


async def test_tick_fetches_caches_and_notifies(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory, api: _FakeApi
) -> None:
    freezer.move_to(MORNING)
    source = RceSource(hass)
    await source.async_load()
    notified: list[bool] = []
    source.async_add_listener(lambda: notified.append(True))

    await source.async_tick()

    assert api.calls == [TODAY, *HISTORY[:2]]  # at most 3 requests per tick
    assert notified == [True]
    assert source.is_complete(TODAY)
    hours = source.hours(TODAY)
    assert len(hours) == 24
    assert all(h.complete for h in hours)
    assert TODAY.isoformat() in hass_storage[STORAGE_KEY]["data"]["days"]


async def test_restart_reuses_cache_without_refetching_today(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory, api: _FakeApi
) -> None:
    freezer.move_to(MORNING)
    first = RceSource(hass)
    await first.async_load()
    await first.async_tick()
    api.calls.clear()

    freezer.tick(timedelta(minutes=30))
    second = RceSource(hass)
    await second.async_load()
    assert second.is_complete(TODAY)
    await second.async_tick()
    assert TODAY not in api.calls


async def test_partial_answer_keeps_a_complete_day(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    api: _FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 20.12 review: a successful but partial answer (the 6 h refresh) overwrote a complete day.
    freezer.move_to(MORNING)
    source = RceSource(hass)
    await source.async_load()
    await source.async_tick()
    assert source.is_complete(TODAY)
    full = _quarters()
    first = min(full)

    async def partial(_session: object, day: date) -> dict[datetime, float]:
        return {first: full[first] + 10} if day == TODAY else {}

    monkeypatch.setattr(rce_source, "async_fetch_day", partial)
    freezer.tick(timedelta(hours=7))  # the complete day is refreshed after 6 h
    await source.async_tick()
    assert source.is_complete(TODAY)
    assert source.quarters(TODAY)[first] == full[first] + 10  # a resent quarter is replaced


async def test_errors_keep_the_cache_and_do_not_notify(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory, api: _FakeApi
) -> None:
    freezer.move_to(MORNING)
    source = RceSource(hass)
    await source.async_load()
    notified: list[bool] = []
    source.async_add_listener(lambda: notified.append(True))
    api.fail = True

    await source.async_tick()

    assert notified == []
    assert not source.is_complete(TODAY)
    assert all(not h.complete for h in source.hours(TODAY))
    assert STORAGE_KEY not in hass_storage


async def test_broken_cache_is_dropped(
    hass: HomeAssistant, hass_storage: dict[str, Any], api: _FakeApi
) -> None:
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "key": STORAGE_KEY,
        "data": {"days": {"2026-11-05": {"quarters": "nope"}}},
    }
    source = RceSource(hass)
    await source.async_load()
    assert not source.is_complete(TODAY)
