"""Websocket payloads built from plain data (pure; shared with the simulator, D-148).

The handlers in ``websocket_api.py`` gather the data from the runtime services and call these, so
the simulator, which has no services, produces the same shape from its own inputs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from .const import OPT_BATTERY, OPT_DYNAMIC, OPT_HEATING, OPT_INSTALLATION, OPT_SELL
from .data.dynamic_price import ROLES, DynamicSettings
from .data.forecast_model import ForecastHour, ForecastSummary
from .data.heating import HeatingSettings
from .data.prices import PriceHour, SellSettings
from .data.tariffs import (
    METER_CLOCKS,
    Catalog,
    ResolvedTariff,
    TariffSelection,
    product_choices,
)
from .setup_logic import BatterySettings, setup_state
from .stats.model import Period, Summary, Totals, shift


@dataclass(frozen=True, slots=True)
class TariffInfo:
    """Human-facing description of the active tariff (names come from the catalog)."""

    osd: str
    tariff: str
    seller: str
    product: str
    zones: tuple[str, ...]
    verified: bool
    meter_clock: str
    dynamic_entity: str | None = None
    dynamic_role: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "osd": self.osd,
            "tariff": self.tariff,
            "seller": self.seller,
            "product": self.product,
            "zones": list(self.zones),
            "verified": self.verified,
            "meter_clock": self.meter_clock,
            "dynamic_entity": self.dynamic_entity,
            "dynamic_role": self.dynamic_role,
        }


def tariff_info(
    tariff: ResolvedTariff | None,
    selection: TariffSelection | None,
    dynamic: DynamicSettings | None,
) -> TariffInfo | None:
    """Names and flags of the active tariff; None without a resolved selection."""
    if tariff is None or selection is None:
        return None
    return TariffInfo(
        osd=tariff.osd.name,
        tariff=tariff.tariff.code,
        seller=tariff.seller.name,
        product=tariff.product.name,
        zones=tariff.tariff.zones,
        verified=tariff.tariff.verified and tariff.product.verified,
        meter_clock=selection.meter_clock,
        dynamic_entity=dynamic.entity_id if dynamic is not None else None,
        dynamic_role=dynamic.role if dynamic is not None else None,
    )


def prices_payload(  # noqa: PLR0913 - explicit inputs of a pure function
    day: date,
    *,
    revision: int,
    rce_complete: bool,
    vat_rate: float | None,
    tariff: TariffInfo | None,
    sell: SellSettings,
    rows: Sequence[PriceHour],
) -> dict[str, Any]:
    """``voltems/prices/get``: hourly BUY/SELL rows of a day with components and tariff info."""
    return {
        "day": day.isoformat(),
        "revision": revision,
        "rce_complete": rce_complete,
        "vat_rate": vat_rate,
        "tariff": tariff.to_dict() if tariff is not None else None,
        "sell": sell.to_dict(),
        "rows": [row.to_dict() for row in rows],
    }


def forecast_payload(  # noqa: PLR0913 - explicit inputs of a pure function
    day: date,
    *,
    revision: int,
    solcast: Mapping[str, Any] | None,
    consumption: Mapping[str, Any],
    accuracy: float | None,
    summary: ForecastSummary,
    rows: Sequence[ForecastHour],
) -> dict[str, Any]:
    """``voltems/forecast/get``: hourly PV and consumption forecast of a day."""
    return {
        "day": day.isoformat(),
        "revision": revision,
        "solcast": dict(solcast) if solcast is not None else None,
        "consumption": dict(consumption),
        "accuracy": accuracy,
        "summary": summary.to_dict(),
        "rows": [row.to_dict() for row in rows],
    }


def tariff_view(catalog: Catalog | None, selection: TariffSelection) -> dict[str, Any]:
    """Describe the stored tariff with catalog names (None when not found)."""
    seller = catalog.sellers.get(selection.seller) if catalog else None
    product = seller.products.get(selection.product) if seller else None
    osd = catalog.osd.get(selection.osd) if catalog else None
    return {
        "osd": selection.osd,
        "product": f"{selection.seller}/{selection.product}",
        "meter_clock": selection.meter_clock,
        "tariff": selection.tariff,
        "osd_name": osd.name if osd else None,
        "seller_name": seller.name if seller else None,
        "product_name": product.name if product else None,
    }


def settings_payload(  # noqa: PLR0913 - explicit inputs of a pure function
    options: Mapping[str, Any],
    *,
    inverter: Mapping[str, Any] | None,
    catalog: Catalog | None,
    selection: TariffSelection | None,
    solcast: Mapping[str, Any],
    max_daily_budget: int,
) -> dict[str, Any]:
    """``voltems/settings/get``: battery, tariff and forecast settings (never the Solcast key)."""
    dynamic_raw = options.get(OPT_DYNAMIC)
    return {
        "ready": setup_state(options),
        "inverter": dict(inverter) if inverter is not None else None,
        "battery": (
            BatterySettings.from_dict(options[OPT_BATTERY]).to_dict()
            if options.get(OPT_BATTERY)
            else None
        ),
        "installation": options.get(OPT_INSTALLATION),
        "tariff": tariff_view(catalog, selection) if selection is not None else None,
        "sell": SellSettings.from_dict(options.get(OPT_SELL)).to_dict(),
        "heating": HeatingSettings.from_dict(options.get(OPT_HEATING)).to_dict(),
        "dynamic": DynamicSettings.from_dict(dynamic_raw).to_dict() if dynamic_raw else None,
        "solcast": dict(solcast),
        "osds": sorted(
            ({"id": o.id, "name": o.name} for o in (catalog.osd.values() if catalog else [])),
            key=lambda o: o["name"],
        ),
        "meter_clocks": list(METER_CLOCKS),
        "roles": list(ROLES),
        "max_daily_budget": max_daily_budget,
    }


def products_payload(catalog: Catalog, osd: str) -> list[dict[str, Any]]:
    """``voltems/settings/products``: seller products of an OSD with tariff and verification."""
    return [
        {
            "value": c.value,
            "seller": c.seller.name,
            "tariff": c.tariff.code,
            "product": c.product.name,
            "verified": c.verified,
        }
        for c in product_choices(catalog, osd)
    ]


def stats_payload(  # noqa: PLR0913 - every input explicit
    summary: Summary,
    *,
    anchor: date,
    today: date,
    earliest: date,
    revision: int,
    backfill: Mapping[str, Any],
) -> dict[str, Any]:
    """``voltems/stats/get``: money and energy of a period (E7, D-079).

    ``earliest`` is the first settled day (``prev`` stops there), ``today`` the last one.
    """
    period = summary.period
    following = shift(period, anchor, 1)
    # Discharged/charged only means efficiency over a long range; over a day or a week the
    # change of SOC between its ends dominates (D-079).
    efficiency = period in (Period.MONTH, Period.YEAR)

    def totals(t: Totals, *, bucket: bool = False) -> dict[str, Any]:
        raw = t.to_dict()
        if not efficiency or (bucket and period is Period.MONTH):
            raw["battery_efficiency"] = None
        return raw

    return {
        "period": period.value,
        "first": summary.first.isoformat(),
        "end": summary.end.isoformat(),
        "prev": shift(period, anchor, -1).isoformat() if summary.first > earliest else None,
        "next": following.isoformat() if following <= today else None,
        "revision": revision,
        "totals": totals(summary.totals),
        "buckets": [{"start": b.start, **totals(b.totals, bucket=True)} for b in summary.buckets],
        "backfilled": summary.backfilled,
        "backfill": dict(backfill),
    }
