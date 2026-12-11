"""``voltems/stats/get`` on a fake HA (E7, D-079)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems.stats.model import DayRecord, HourRecord

from .conftest import async_setup_voltems


async def call(ws: Any, **data: Any) -> dict[str, Any]:
    await ws.send_json_auto_id({"type": "voltems/stats/get", **data})
    response: dict[str, Any] = await ws.receive_json()
    return response


async def test_stats_periods_and_navigation(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    today = dt_util.now().date()
    earliest = today - timedelta(days=40)
    hours = [HourRecord(0.0, 2.0, 3.0, 1.0, 0.5, 0.4, 0.5858, 0.45)] * 24
    stats = entry.runtime_data.stats
    stats.days[earliest] = DayRecord(hours, backfilled=True)
    ws = await hass_ws_client(hass)

    day = (await call(ws, period="day", date=earliest.isoformat()))["result"]
    assert day["first"] == earliest.isoformat()
    assert len(day["buckets"]) in {23, 24, 25}
    assert day["totals"]["sold_kwh"] == 48
    assert day["totals"]["sold_pln"] == 21.6
    assert day["totals"]["balance_pln"] == 21.6
    assert day["backfilled"] is True
    assert day["totals"]["battery_efficiency"] is None  # SOC change dominates a single day
    assert day["prev"] is None  # nothing earlier
    assert day["next"] == (earliest + timedelta(days=1)).isoformat()
    assert set(day["backfill"]) == {"running", "done", "total", "first"}

    current = (await call(ws, period="month"))["result"]
    assert current["first"] == today.replace(day=1).isoformat()
    assert current["next"] is None  # no future
    assert current["prev"] is not None

    year = (await call(ws, period="year", date=date(2099, 1, 1).isoformat()))["result"]
    assert year["first"] == today.replace(month=1, day=1).isoformat()  # clamped to today
    assert len(year["buckets"]) == 12

    bad = await call(ws, period="decade")
    assert bad["success"] is False
