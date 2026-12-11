"""Runtime price service: catalog + RCE cache + options -> rows, hourly notifications."""

from __future__ import annotations

from datetime import UTC, date, datetime
import json
from pathlib import Path
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.voltems.const import OPT_SELL, OPT_TARIFF
from custom_components.voltems.data import rce_source
from custom_components.voltems.data.price_service import PriceService, async_get_catalog
from custom_components.voltems.data.rce import parse_records
from custom_components.voltems.data.rce_source import RceSource

TODAY = date(2026, 11, 5)
MORNING = datetime(2026, 11, 5, 9, 30, tzinfo=UTC)  # 10:30 local, weekday peak
FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "rce" / "2026-11-05.json"
OPTIONS: dict[str, Any] = {
    OPT_TARIFF: {
        "osd": "enea",
        "tariff": "G12w",
        "seller": "enea",
        "product": "enea_g12w_2026",
        "meter_clock": "local",
    },
    OPT_SELL: {"multiplier": 1.23, "negative_as_zero": True},
}


@pytest.fixture
async def rce(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> RceSource:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    freezer.move_to(MORNING)
    quarters = parse_records(json.loads(FIXTURE.read_text())["value"])

    async def _fetch(_session: object, day: date) -> dict[datetime, float]:
        return quarters if day == TODAY else {}

    monkeypatch.setattr(rce_source, "async_fetch_day", _fetch)
    source = RceSource(hass)
    await source.async_load()
    await source.async_tick()
    return source


async def test_rows_and_current_hour(hass: HomeAssistant, rce: RceSource) -> None:
    service = PriceService(hass, rce, await async_get_catalog(hass), OPTIONS)
    assert service.configured

    rows = service.day(TODAY)
    assert len(rows) == 24
    assert all(r.complete for r in rows)

    now = service.now()
    assert now is not None
    assert now.start == datetime(2026, 11, 5, 9, 0, tzinfo=UTC)
    assert now.zone == "peak"
    assert now.buy_final_pln_kwh is not None
    assert round(now.buy_final_pln_kwh, 4) == 1.1937

    info = service.tariff_info()
    assert info is not None
    assert info.to_dict()["product"] == "Mój weekend"
    assert info.verified


async def test_without_tariff_only_sell_is_known(hass: HomeAssistant, rce: RceSource) -> None:
    service = PriceService(hass, rce, await async_get_catalog(hass), {})
    assert not service.configured
    now = service.now()
    assert now is not None
    assert now.buy_final_pln_kwh is None
    assert now.sell_final_pln_kwh is not None
    assert service.tariff_info() is None


async def test_unknown_tariff_disables_buy(hass: HomeAssistant, rce: RceSource) -> None:
    options = {OPT_TARIFF: {**OPTIONS[OPT_TARIFF], "product": "gone"}}
    service = PriceService(hass, rce, await async_get_catalog(hass), options)
    assert not service.configured


async def test_listeners_fire_on_full_hour_and_new_prices(
    hass: HomeAssistant, rce: RceSource, freezer: FrozenDateTimeFactory
) -> None:
    service = PriceService(hass, rce, await async_get_catalog(hass), OPTIONS)
    calls: list[int] = []
    unsub = service.async_start()
    service.async_add_listener(lambda: calls.append(service.revision))
    await hass.async_block_till_done()

    next_hour = datetime(2026, 11, 5, 10, 0, tzinfo=UTC)
    freezer.move_to(next_hour)
    async_fire_time_changed(hass, next_hour)
    await hass.async_block_till_done()
    assert calls  # hourly tick
    assert calls[-1] == 0  # same prices, same revision

    rce._listeners[0]()  # simulate new RCE data
    assert calls[-1] == 1
    unsub()
