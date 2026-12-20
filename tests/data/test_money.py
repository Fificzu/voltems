"""Today's money: hourly balancing x hour prices (D-041, D-045)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
import pytest

from custom_components.voltems.const import OPT_SELL, OPT_TARIFF
from custom_components.voltems.data import price_service
from custom_components.voltems.data.money import settle
from custom_components.voltems.data.price_service import (
    MoneySources,
    PriceService,
    async_get_catalog,
)
from custom_components.voltems.data.prices import PriceHour
from custom_components.voltems.data.rce_source import RceSource

H0 = datetime(2026, 11, 5, 9, tzinfo=UTC)


def _price(start: datetime, buy: float | None, sell: float | None) -> PriceHour:
    return PriceHour(
        start=start,
        zone="peak",
        buy_source="catalog" if buy is not None else None,
        buy_components=(),
        buy_net_pln_kwh=None,
        buy_final_pln_kwh=buy,
        sell_source="rce" if sell is not None else None,
        rce_pln_kwh=None,
        sell_final_pln_kwh=sell,
    )


def test_import_and_export_are_netted_within_the_hour() -> None:
    h1 = H0 + timedelta(hours=1)
    flows = {H0: (2.0, 0.5), h1: (0.2, 3.2)}
    prices = {H0: _price(H0, 1.2, 0.5), h1: _price(h1, 1.2, 0.6)}
    money = settle(flows, prices)
    assert money.bought_kwh == pytest.approx(1.5)
    assert money.bought_pln == pytest.approx(1.5 * 1.2)
    assert money.sold_kwh == pytest.approx(3.0)
    assert money.sold_pln == pytest.approx(3.0 * 0.6)
    assert money.balance_pln == pytest.approx(1.8 - 1.8)
    assert money.complete


def test_hour_without_price_is_skipped_and_marked() -> None:
    money = settle({H0: (1.0, 0.0)}, {H0: _price(H0, None, 0.5)})
    assert money.bought_pln == 0
    assert not money.complete
    assert money.to_dict()["complete"] is False


async def test_service_refreshes_money_from_statistics(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    freezer.move_to(datetime(2026, 11, 5, 9, 30, tzinfo=UTC))
    calls: list[Any] = []

    async def _flows(
        _hass: HomeAssistant, imp: str, exp: str, since: datetime
    ) -> dict[datetime, tuple[float, float]]:
        calls.append((imp, exp, since))
        return {datetime(2026, 11, 5, 9, tzinfo=UTC): (2.0, 0.0)}  # 10:00 local, peak

    monkeypatch.setattr(price_service, "async_hourly_flows", _flows)
    options = {
        OPT_TARIFF: {
            "osd": "enea",
            "tariff": "G12w",
            "seller": "enea",
            "product": "enea_g12w_2026",
        },
        OPT_SELL: {},
    }
    service = PriceService(
        hass,
        RceSource(hass),
        await async_get_catalog(hass),
        options,
        money=MoneySources(("imp", "exp")),
    )
    await service.async_refresh_money()
    assert calls[0][:2] == ("imp", "exp")
    assert calls[0][2] == datetime(2026, 11, 4, 23, tzinfo=UTC)  # local midnight
    assert service.today_money is not None
    assert service.today_money.bought_pln == pytest.approx(2.0 * 1.193715)


def test_hour_with_one_side_unknown_is_skipped_and_marked() -> None:
    # 17.12 review: missing export statistics read as 0 kWh exported and billed the import.
    money = settle({H0: (1.0, None)}, {H0: _price(H0, 0.6, 0.5)})
    assert money.bought_pln == 0
    assert not money.complete


def test_reconcile_trims_the_midnight_excess_from_the_first_hours() -> None:
    from custom_components.voltems.data.money import reconcile  # noqa: PLC0415

    h1, h2 = H0 + timedelta(hours=1), H0 + timedelta(hours=2)
    flows = {h1: (1.0, 0.0), H0: (2.0, 0.0), h2: (1.0, 0.5)}
    trimmed = reconcile(flows, (2.7, None))  # statistics 4.0 vs inverter 2.7
    assert trimmed[H0][0] == pytest.approx(0.7)
    assert trimmed[H0][1] == 0.0
    assert trimmed[h1] == (1.0, 0.0)
    assert trimmed[h2] == (1.0, 0.5)
    # Shortfall (statistics lag) is left untouched.
    assert reconcile(flows, (5.0, 1.0)) == flows
