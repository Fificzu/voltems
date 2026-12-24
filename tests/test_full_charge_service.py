"""Periodic full charge on a fake HA: history, reminder in Manual, plan in AUTO (D-168)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems import auto_plan
from custom_components.voltems.audit.model import EventType
from custom_components.voltems.full_charge_service import STORAGE_KEY

from .conftest import async_setup_voltems
from .test_auto_api import EARLY_IN_THE_HOUR, call, fake_collect

SOC = "sensor.deye_battery_soc"
NOW = datetime(2026, 11, 9, 10, 1, tzinfo=UTC)

pytestmark = pytest.mark.freeze_time(EARLY_IN_THE_HOUR)


@pytest.fixture
def collect(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auto_plan, "collect_hours", fake_collect)


def stored(last_full: datetime, **extra: Any) -> dict[str, Any]:
    """Storage file with one 4 h hold ending at ``last_full``."""
    runs = [[(last_full - timedelta(hours=4)).isoformat(), last_full.isoformat()]]
    return {"version": 1, "key": STORAGE_KEY, "data": {"runs": runs, "reported": None, **extra}}


def options(**auto: Any) -> dict[str, Any]:
    return {"auto": {"full_enabled": True, "full_days": 10, "full_hours": 3, **auto}}


async def advance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int, soc: float | None = None
) -> None:
    """Let the minutes pass one by one with a live SOC sensor."""
    for _ in range(minutes):
        freezer.tick(timedelta(minutes=1))
        # Every reading of the device stays fresh; the SOC takes the value asked for.
        for state in hass.states.async_all("sensor"):
            if state.entity_id.startswith("sensor.deye_"):
                value = str(soc) if soc is not None and state.entity_id == SOC else state.state
                hass.states.async_set(state.entity_id, value, state.attributes, force_update=True)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


def keys(entry: MockConfigEntry) -> list[str]:
    events = entry.runtime_data.audit.events([EventType.PLAN])
    return [e.key for e in events if e.key.startswith("full_charge")]


async def test_a_long_hold_counts_whatever_the_settings(
    hass: HomeAssistant, sunsynk_device: str, freezer: FrozenDateTimeFactory
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)  # feature off (default)
    service = entry.runtime_data.full_charge
    assert service.ready
    assert service.demand(NOW, None) is None
    await advance(hass, freezer, 185, soc=100)
    view = service.view(NOW + timedelta(minutes=185))
    assert view is not None
    assert view["last_full"] is not None
    assert view["overdue"] is False
    assert view["progress_h"] >= 3
    assert keys(entry) == []  # off: nothing to report


async def test_history_survives_a_restart(
    hass: HomeAssistant, sunsynk_device: str, hass_storage: dict[str, Any]
) -> None:
    last = NOW - timedelta(days=4)
    hass_storage[STORAGE_KEY] = stored(last)
    entry = await async_setup_voltems(hass, sunsynk_device, extra_options=options())
    service = entry.runtime_data.full_charge
    view = service.view(NOW)
    assert view == {
        "last_full": last.isoformat(),
        "due": (last + timedelta(days=10)).isoformat(),
        "overdue": False,
        "progress_h": 0,
    }
    demand = service.demand(NOW, None)
    assert demand is not None
    assert demand.due == last + timedelta(days=10)
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass_storage[STORAGE_KEY]["data"]["runs"] == stored(last)["data"]["runs"]
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert STORAGE_KEY not in hass_storage  # another battery starts anew


async def test_damaged_history_starts_again(
    hass: HomeAssistant, sunsynk_device: str, hass_storage: dict[str, Any]
) -> None:
    hass_storage[STORAGE_KEY] = {"version": 1, "key": STORAGE_KEY, "data": {"runs": ["x", None]}}
    entry = await async_setup_voltems(hass, sunsynk_device, extra_options=options())
    view = entry.runtime_data.full_charge.view(NOW)
    assert view is not None
    assert view["last_full"] is None
    assert view["due"] is None
    assert view["overdue"] is True


async def test_past_comes_from_the_recorder_statistics(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    start = NOW.replace(minute=0) - timedelta(days=20)
    asked: list[tuple[str, set[str]]] = []

    def fake_rows(
        _hass: Any, begin: datetime, end: datetime, ids: set[str], period: str, *_: Any
    ) -> dict[str, list[dict[str, Any]]]:
        asked.append((period, ids))
        if period != "hour":
            return {}
        rows = [(start + timedelta(hours=i), 99.0 if 2 <= i < 6 else 80.0) for i in range(10)]
        assert begin <= start < end
        return {
            SOC: [
                {"start": t.timestamp(), "end": (t + timedelta(hours=1)).timestamp(), "min": low}
                for t, low in rows
            ]
        }

    class _Recorder:
        async def async_add_executor_job(self, func: Any) -> Any:
            return func()

    entry = await async_setup_voltems(hass, sunsynk_device, extra_options=options())
    service = entry.runtime_data.full_charge
    heard: list[bool] = []
    service.async_add_listener(lambda: heard.append(True))
    hass.config.components.add("recorder")
    with (
        patch("homeassistant.components.recorder.get_instance", return_value=_Recorder()),
        patch("homeassistant.components.recorder.statistics.statistics_during_period", fake_rows),
    ):
        await service.async_backfill()
    assert asked == [("hour", {SOC}), ("5minute", {SOC})]
    assert heard == [True]
    assert service.status(NOW).last_full == start + timedelta(hours=6)

    # A failing recorder leaves what is already known.
    with patch("homeassistant.components.recorder.get_instance", side_effect=RuntimeError):
        await service.async_backfill()
    assert service.status(NOW).last_full == start + timedelta(hours=6)


async def test_manual_reminds_once_per_deadline(
    hass: HomeAssistant,
    sunsynk_device: str,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    hass_storage[STORAGE_KEY] = stored(NOW - timedelta(days=10) + timedelta(minutes=5))
    entry = await async_setup_voltems(hass, sunsynk_device, extra_options=options())
    await advance(hass, freezer, 3)
    assert keys(entry) == []
    await advance(hass, freezer, 6)
    assert keys(entry) == ["full_charge_overdue"]
    (event,) = [
        e
        for e in entry.runtime_data.audit.events([EventType.PLAN])
        if e.key == "full_charge_overdue"
    ]
    assert event.params == {"days": 10}
    # Charging to full in the end is logged and starts the count again.
    await advance(hass, freezer, 185, soc=100)
    assert keys(entry) == ["full_charge_done", "full_charge_overdue"]
    assert entry.runtime_data.full_charge.demand(NOW + timedelta(minutes=194), None) is None


async def test_a_reported_deadline_is_not_repeated_after_a_restart(
    hass: HomeAssistant,
    sunsynk_device: str,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    last = NOW - timedelta(days=12)
    due = (last + timedelta(days=10)).isoformat()
    hass_storage[STORAGE_KEY] = stored(last, reported=due)
    entry = await async_setup_voltems(hass, sunsynk_device, extra_options=options())
    await advance(hass, freezer, 3)
    assert keys(entry) == []


@pytest.mark.usefixtures("collect")
async def test_auto_plans_the_full_charge_when_it_is_due(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    hass_storage[STORAGE_KEY] = stored(NOW - timedelta(days=9, hours=2))  # due in 22 h
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    view = (await call(ws, "auto/get"))["result"]
    assert view["plan"]["full_window"] is None
    assert view["full_charge"]["overdue"] is False
    for bad in ({"full_days": 0}, {"full_days": 91}, {"full_hours": 0}, {"full_hours": 13}):
        assert (await call(ws, "auto/settings", **bad))["success"] is False

    saved = await call(ws, "auto/settings", full_enabled=True, full_days=10, full_hours=3)
    assert saved["success"] is True
    freezer.tick(timedelta(seconds=11))  # replans are debounced (10 s)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    view = (await call(ws, "auto/get"))["result"]
    assert view["error"] is None
    plan = view["plan"]
    begin, end = (datetime.fromisoformat(t) for t in plan["full_window"])
    assert end - begin == timedelta(hours=3)
    assert end <= NOW + timedelta(hours=22)
    held = [h for h in plan["hours"] if begin <= datetime.fromisoformat(h["start"]) < end]
    assert len(held) == 3
    assert all(h["soc_end"] >= 99 for h in held)
    assert "full_charge" in plan["notes"]
    assert view["schedule"]["validation"]["ok"] is True
    # Overdue is not reported while AUTO is about to do it.
    assert keys(entry) == []


@pytest.mark.usefixtures("collect")
async def test_auto_reports_a_deadline_missed_by_a_day(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    hass_storage[STORAGE_KEY] = stored(NOW - timedelta(days=11) + timedelta(minutes=5))
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await call(ws, "auto/settings", full_enabled=True)
    await advance(hass, freezer, 3)
    assert keys(entry) == []  # AUTO has a day after the deadline
    await advance(hass, freezer, 4)
    assert keys(entry) == ["full_charge_overdue"]
