"""Day rhythm in the panel API and in the consumption forecast (D-134)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems.data.consumption_rhythm import DAY_FROM, DAY_TO
from custom_components.voltems.websocket_rhythm import editable_days

from .conftest import async_setup_voltems

TZ = ZoneInfo("Europe/Warsaw")
TODAY = date(2026, 11, 25)  # Wednesday
NOW = datetime(2026, 11, 25, 11, 20, tzinfo=TZ)  # hours 7-10 of today compiled


def _profile(morning: bool) -> dict[int, float]:
    """Night 0.5 kWh/h; 7-21 h 1.0, tripled in the half of the day the house is at home."""
    return {
        h: 0.5 if not DAY_FROM <= h < DAY_TO else 3.0 if (h < 15) == morning else 1.0
        for h in range(24)
    }


def _history(today_morning: bool) -> dict[datetime, float]:
    """35 days alternating morning / evening, plus today until 11:00."""
    out: dict[datetime, float] = {}
    for k in range(0, 36):
        day = TODAY - timedelta(days=k)
        start = datetime(day.year, day.month, day.day, tzinfo=TZ)
        profile = _profile(today_morning if k == 0 else k % 2 == 1)
        for h, kwh in profile.items():
            if k == 0 and h >= 11:
                break
            out[(start + timedelta(hours=h)).astimezone(UTC)] = kwh
    return out


@pytest.fixture
def history(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> dict[str, bool]:
    """Recorder statistics replaced by a synthetic house; ``today_morning`` picks today."""
    freezer.move_to(NOW)
    state = {"today_morning": True}

    async def _changes(
        _hass: object, _statistic_id: str, _start: datetime, _end: datetime
    ) -> dict[datetime, float]:
        return _history(state["today_morning"])

    monkeypatch.setattr(
        "custom_components.voltems.data.forecast_service.async_hourly_changes", _changes
    )
    return state


async def _send(client: Any, **msg: Any) -> dict[str, Any]:
    await client.send_json_auto_id(msg)
    reply = await client.receive_json()
    assert reply["success"], reply
    result: dict[str, Any] = reply["result"]
    return result


def _day_block(rows: list[dict[str, Any]]) -> tuple[float, float]:
    """Forecast kWh of 7-14 h and 15-21 h from the panel rows."""
    by_hour = {
        datetime.fromisoformat(r["start"]).astimezone(TZ).hour: r["load"] or 0.0 for r in rows
    }
    return sum(by_hour[h] for h in range(DAY_FROM, 15)), sum(by_hour[h] for h in range(15, DAY_TO))


def test_editable_days_cover_three_weeks() -> None:
    days = editable_days(TODAY)
    assert days[0] == date(2026, 11, 16)  # Monday of the previous week
    assert days[-1] == date(2026, 12, 6)  # Sunday of the next week
    assert len(days) == 21


async def test_labels_reshape_the_forecast_and_are_logged(
    history: dict[str, bool],
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    entry = await async_setup_voltems(hass, sunsynk_device)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)

    view = await _send(client, type="voltems/rhythm/get")
    assert view["enabled"] is False
    assert view["ready"] is True
    assert view["today_date"] == "2026-11-25"
    assert len(view["days"]) == 21
    off = await _send(client, type="voltems/forecast/get", day="tomorrow")
    assert off["consumption"]["rhythm"]["today"] is None

    await _send(client, type="voltems/rhythm/set", enabled=True)
    await _send(client, type="voltems/rhythm/set", day="2026-11-26", rhythm="morning")
    morning = _day_block((await _send(client, type="voltems/forecast/get", day="tomorrow"))["rows"])
    view = await _send(client, type="voltems/rhythm/set", day="2026-11-26", rhythm="evening")
    assert {"day": "2026-11-26", "rhythm": "evening"} in view["days"]
    evening = _day_block((await _send(client, type="voltems/forecast/get", day="tomorrow"))["rows"])
    plain = _day_block(off["rows"])
    assert morning[0] > plain[0] > evening[0]
    assert morning[1] < plain[1] < evening[1]
    assert sum(morning) == pytest.approx(sum(plain))  # the block keeps its total

    # A past label is training data, not logged; today and tomorrow are.
    await _send(client, type="voltems/rhythm/set", day="2026-11-17", rhythm="morning")
    events = [e.key for e in entry.runtime_data.audit.events()]
    assert events.count("rhythm_day_morning") == 1
    assert events.count("rhythm_day_evening") == 1
    assert "rhythm_enabled" in events


async def test_today_is_recognized_from_the_morning(
    history: dict[str, bool],
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    history["today_morning"] = False
    await async_setup_voltems(hass, sunsynk_device)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)
    await _send(client, type="voltems/rhythm/set", enabled=True)

    today = (await _send(client, type="voltems/forecast/get"))["consumption"]["rhythm"]["today"]
    assert today["source"] == "recognized"
    assert today["rhythm"] == "evening"
    assert today["morning"] < 0.2

    view = await _send(client, type="voltems/rhythm/set", day="2026-11-25", rhythm="morning")
    assert view["today"] == {"source": "manual", "rhythm": "morning", "morning": 1.0}


async def test_invalid_day_is_refused(
    history: dict[str, bool],
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    await async_setup_voltems(hass, sunsynk_device)
    client = await hass_ws_client(hass)
    for day in ("2026-10-01", "nonsense"):
        await client.send_json_auto_id(
            {"type": "voltems/rhythm/set", "day": day, "rhythm": "morning"}
        )
        reply = await client.receive_json()
        assert reply["success"] is False
        assert reply["error"]["code"] == "invalid_day"
