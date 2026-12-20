"""Dynamic BUY price from an entity (Pstryk, generic), D-056."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.data.dynamic_price import DynamicSettings, hourly_prices
from custom_components.voltems.data.prices import PricingContext, SellSettings, price_hour
from custom_components.voltems.data.tariffs import TariffSelection, load_catalog, resolve

WARSAW = ZoneInfo("Europe/Warsaw")
H10 = datetime(2026, 11, 5, 9, tzinfo=UTC)  # 10:00 local, G12w peak


def _pstryk(start: datetime, prices: list[float], step: timedelta) -> list[dict[str, Any]]:
    return [
        {
            "start": (start + step * i).isoformat(),
            "end": (start + step * (i + 1)).isoformat(),
            "price": p,
        }
        for i, p in enumerate(prices)
    ]


def test_pstryk_hourly_lists_today_and_tomorrow() -> None:
    attrs = {
        "today_prices": _pstryk(H10, [0.9, 1.1], timedelta(hours=1)),
        "tomorrow_prices": _pstryk(H10 + timedelta(days=1), [0.5], timedelta(hours=1)),
    }
    prices = hourly_prices(attrs)
    assert prices == {
        H10: 0.9,
        H10 + timedelta(hours=1): 1.1,
        H10 + timedelta(days=1): 0.5,
    }


def test_ha_pstryk_json_sensor_shape() -> None:
    """ha_Pstryk 2.1.4 (balgerion/ha_Pstryk, checked 17.11): the optional JSON sensors.

    ``sensor.pstryk_json_buy`` has ``prices_today`` / ``prices_tomorrow`` / ``prices`` with
    ``{"time": aware datetime, "price": PLN/kWh}``, hourly (``resolution=hour``).
    """
    warsaw = ZoneInfo("Europe/Warsaw")
    midnight = datetime(2026, 11, 17, tzinfo=warsaw)

    def day(offset: int, base: float) -> list[dict[str, Any]]:
        return [
            {"time": midnight + timedelta(days=offset, hours=h), "price": base + h / 100}
            for h in range(24)
        ]

    today, tomorrow = day(0, 0.5), day(1, 0.6)
    prices = hourly_prices(
        {
            "prices_today": today,
            "prices_tomorrow": tomorrow,
            "prices": today + tomorrow,
            "unit_of_measurement": "PLN/kWh",
        }
    )
    assert len(prices) == 48
    assert prices[datetime(2026, 11, 16, 23, tzinfo=UTC)] == pytest.approx(0.5)  # 00:00 local
    assert prices[datetime(2026, 11, 18, 22, tzinfo=UTC)] == pytest.approx(0.83)  # 23:00 tomorrow
    # The same with the times serialized to ISO strings.
    serialized = [{"time": e["time"].isoformat(), "price": e["price"]} for e in today]
    assert len(hourly_prices({"prices_today": serialized})) == 24


def test_ha_pstryk_json_sensor_autumn_dst_day_has_25_hours() -> None:
    warsaw = ZoneInfo("Europe/Warsaw")
    first = datetime(2026, 10, 25, tzinfo=warsaw).astimezone(UTC)
    today = [
        {"time": (first + timedelta(hours=h)).astimezone(warsaw), "price": 0.5} for h in range(25)
    ]
    assert len(hourly_prices({"prices_today": today, "unit_of_measurement": "PLN/kWh"})) == 25


def test_ha_pstryk_default_sensor_is_not_a_source() -> None:
    """``sensor.pstryk_current_buy_price``: today only, local times without a zone: rejected."""
    entries = [{"start": f"2026-11-17T{h:02d}:00:00", "price": 0.5} for h in range(24)]
    assert hourly_prices({"All prices": entries, "unit_of_measurement": "PLN/kWh"}) == {}


def test_quarters_are_averaged_and_incomplete_hours_dropped() -> None:
    attrs = {"raw_today": _pstryk(H10, [0.8, 1.0, 1.2, 1.0, 0.5], timedelta(minutes=15))}
    prices = hourly_prices(attrs)
    assert prices == {H10: pytest.approx(1.0)}  # the 11:00 hour has a single quarter


def test_an_hour_needs_each_quarter_exactly_once() -> None:
    # 17.12 review: 00, 15, 30, 30 counted as four quarters, priced 0.45 without the 45th minute.
    q = timedelta(minutes=15)
    entries = _pstryk(H10, [0.2, 0.4, 0.6], q)
    entries.append(entries[2])  # 30 again, no 45
    assert hourly_prices({"raw_today": entries}) == {}
    # The same quarter twice with the same price: counted once.
    full = _pstryk(H10, [0.2, 0.4, 0.6, 0.8], q)
    assert hourly_prices({"raw_today": [*full, full[1]]}) == {H10: pytest.approx(0.5)}
    # ... with another price: which one holds cannot be told, the hour is unknown.
    other = {**full[1], "price": 9.9}
    assert hourly_prices({"raw_today": [*full, other]}) == {}


def test_mwh_unit_and_value_key() -> None:
    attrs = {
        "unit_of_measurement": "PLN/MWh",
        "prices": [{"start_time": H10.isoformat(), "value": 650.0}],
    }
    assert hourly_prices(attrs) == {H10: pytest.approx(0.65)}


@pytest.mark.parametrize(
    "items",
    [
        [{"start": "2026-11-05T10:00:00", "price": 1.0}],  # naive time: ambiguous
        [{"start": "nope", "price": 1.0}],
        [{"start": H10.isoformat(), "price": "abc"}],
        [{"start": H10.isoformat()}],
    ],
)
def test_bad_entries_are_dropped(items: list[dict[str, Any]]) -> None:
    assert hourly_prices({"today_prices": items}) == {}


def _ctx(role: str, dynamic: dict[datetime, float]) -> PricingContext:
    catalog = load_catalog()
    tariff = resolve(
        catalog, TariffSelection(osd="enea", tariff="G12w", seller="enea", product="enea_g12w_2026")
    )
    return PricingContext(
        tz=WARSAW,
        catalog=catalog,
        tariff=tariff,
        sell=SellSettings(),
        dynamic=dynamic,
        dynamic_role=role,
    )


def test_all_in_price_is_final() -> None:
    row = price_hour(_ctx("all_in", {H10: 0.95}), H10, None)
    assert row.buy_final_pln_kwh == 0.95
    assert row.buy_source == "dynamic"
    assert row.zone == "peak"
    assert [c.id for c in row.buy_components] == ["dynamic_all_in"]


def test_energy_only_adds_distribution_once_and_vat() -> None:
    row = price_hour(_ctx("energy_only", {H10: 0.40}), H10, None)
    # 0.40 energy + network 0.2702 + quality 0.0332 + OZE 0.0073 + cogeneration 0.0030
    assert row.buy_net_pln_kwh == pytest.approx(0.7137)
    assert row.buy_final_pln_kwh == pytest.approx(0.7137 * 1.23)
    ids = [c.id for c in row.buy_components]
    assert ids == ["dynamic_energy", "network", "quality", "oze", "cogeneration"]


def test_missing_hour_is_unknown_not_catalog() -> None:
    row = price_hour(_ctx("all_in", {}), H10, None)
    assert row.buy_final_pln_kwh is None


def test_settings_validation() -> None:
    assert DynamicSettings.from_dict({"entity_id": "sensor.x"}).role == "all_in"
    with pytest.raises(ValueError, match="role"):
        DynamicSettings.from_dict({"entity_id": "sensor.x", "role": "magic"})
