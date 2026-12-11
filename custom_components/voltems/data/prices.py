"""Final hourly BUY/SELL prices with their components (05-data-sources.md, D-040, D-041).

Panel, planner and statistics read the same rows; the frontend never recalculates prices.

- BUY (catalog): (energy + excise + sum of variable distribution of the zone) * (1 + VAT).
- SELL (prosumer net-billing): hourly RCE (mean of quarters) in PLN/kWh, negative as zero when
  configured, * ``sell_price_multiplier`` (1.23 by law, no VAT).

Both apply to the hourly-balanced energy (import and export netted within the hour).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Any, Final

from .rce import RceHour
from .tariffs import Catalog, ResolvedTariff, buy_components

DEFAULT_SELL_MULTIPLIER: Final = 1.23
DEFAULT_NEGATIVE_AS_ZERO: Final = True

BUY_SOURCE_CATALOG: Final = "catalog"
BUY_SOURCE_DYNAMIC: Final = "dynamic"
DISTRIBUTION: Final = ("network", "quality", "oze", "cogeneration")
SELL_SOURCE_RCE: Final = "rce"


@dataclass(frozen=True, slots=True)
class SellSettings:
    """Prosumer sell rule (D-040)."""

    multiplier: float = DEFAULT_SELL_MULTIPLIER
    negative_as_zero: bool = DEFAULT_NEGATIVE_AS_ZERO

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly representation."""
        return {"multiplier": self.multiplier, "negative_as_zero": self.negative_as_zero}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> SellSettings:
        """Defaults for anything missing."""
        raw = raw or {}
        return cls(
            multiplier=float(raw.get("multiplier", DEFAULT_SELL_MULTIPLIER)),
            negative_as_zero=bool(raw.get("negative_as_zero", DEFAULT_NEGATIVE_AS_ZERO)),
        )


@dataclass(frozen=True, slots=True)
class PriceComponent:
    """One net component of the BUY price (PLN/kWh); ``id`` is an i18n key suffix."""

    id: str
    pln_kwh: float


@dataclass(frozen=True, slots=True)
class PriceHour:
    """One priced hour; ``None`` prices are unknown (shown as "—", never as 0)."""

    start: datetime  # UTC
    zone: str | None
    buy_source: str | None
    buy_components: tuple[PriceComponent, ...]
    buy_net_pln_kwh: float | None
    buy_final_pln_kwh: float | None
    sell_source: str | None
    rce_pln_kwh: float | None
    sell_final_pln_kwh: float | None
    estimated: bool = False
    # Gross distribution part of BUY (paid in cash; the deposit pays only energy, D-131).
    buy_distribution_pln_kwh: float | None = None

    @property
    def complete(self) -> bool:
        """Both prices known: the planner may use this hour."""
        return self.buy_final_pln_kwh is not None and self.sell_final_pln_kwh is not None

    def to_dict(self) -> dict[str, Any]:
        """Row for the websocket API."""
        return {
            "start": self.start.isoformat(),
            "zone": self.zone,
            "buy_source": self.buy_source,
            "buy_components": [{"id": c.id, "pln_kwh": c.pln_kwh} for c in self.buy_components],
            "buy_net_pln_kwh": self.buy_net_pln_kwh,
            "buy_final_pln_kwh": self.buy_final_pln_kwh,
            "sell_source": self.sell_source,
            "rce_pln_kwh": self.rce_pln_kwh,
            "sell_final_pln_kwh": self.sell_final_pln_kwh,
            "buy_distribution_pln_kwh": self.buy_distribution_pln_kwh,
            "estimated": self.estimated,
            "complete": self.complete,
        }


def sell_price(rce_pln_kwh: float, settings: SellSettings) -> float:
    """Prosumer value of 1 kWh exported in an hour with the given RCE."""
    base = max(rce_pln_kwh, 0.0) if settings.negative_as_zero else rce_pln_kwh
    return base * settings.multiplier


@dataclass(frozen=True, slots=True)
class PricingContext:
    """Everything needed to price an hour except the RCE itself."""

    tz: tzinfo
    catalog: Catalog | None
    tariff: ResolvedTariff | None
    sell: SellSettings
    # Dynamic BUY price per hour start (UTC), PLN/kWh, and its role (D-056); None = catalog.
    dynamic: Mapping[datetime, float] | None = None
    dynamic_role: str = "all_in"


def price_hour(ctx: PricingContext, start: datetime, rce: RceHour | None) -> PriceHour:
    """Price one hour starting at ``start`` (UTC); missing inputs leave that side unknown."""
    zone, components, buy_net, buy_final, buy_source = _buy(ctx, start)
    distribution = _distribution(ctx, start, components) if buy_final is not None else None

    rce_kwh: float | None = None
    sell_final: float | None = None
    if rce is not None and rce.complete and rce.pln_mwh is not None:
        rce_kwh = rce.pln_mwh / 1000
        sell_final = sell_price(rce_kwh, ctx.sell)

    return PriceHour(
        start=start.astimezone(UTC),
        zone=zone,
        buy_source=buy_source if buy_final is not None else None,
        buy_components=components,
        buy_net_pln_kwh=buy_net,
        buy_final_pln_kwh=buy_final,
        sell_source=SELL_SOURCE_RCE if sell_final is not None else None,
        rce_pln_kwh=rce_kwh,
        sell_final_pln_kwh=sell_final,
        buy_distribution_pln_kwh=distribution,
    )


def _distribution(
    ctx: PricingContext, start: datetime, components: Sequence[PriceComponent]
) -> float | None:
    """Gross distribution part of the hour's BUY; from the catalog for an all-in price."""
    vat = ctx.catalog.vat_rate if ctx.catalog is not None else None
    if vat is None:
        return None
    parts = [c.pln_kwh for c in components if c.id in DISTRIBUTION]
    if not parts and ctx.catalog is not None and ctx.tariff is not None:
        resolved = buy_components(ctx.catalog, ctx.tariff, start.astimezone(ctx.tz))
        parts = [v for c, v in resolved[1] if c in DISTRIBUTION] if resolved else []
    return sum(parts) * (1 + vat) if parts else None


def _buy(
    ctx: PricingContext, start: datetime
) -> tuple[str | None, tuple[PriceComponent, ...], float | None, float | None, str]:
    """Zone, components, net and gross BUY of the hour; Nones where unknown (fail-closed)."""
    resolved = (
        buy_components(ctx.catalog, ctx.tariff, start.astimezone(ctx.tz))
        if ctx.catalog is not None and ctx.tariff is not None
        else None
    )
    zone = resolved[0] if resolved is not None else None
    vat = ctx.catalog.vat_rate if ctx.catalog is not None else None
    if ctx.dynamic is None:
        if resolved is None or vat is None:
            return None, (), None, None, BUY_SOURCE_CATALOG
        parts = tuple(PriceComponent(id=c, pln_kwh=v) for c, v in resolved[1])
        net = sum(c.pln_kwh for c in parts)
        return zone, parts, net, net * (1 + vat), BUY_SOURCE_CATALOG

    value = ctx.dynamic.get(start.astimezone(UTC))
    if value is None:
        return zone, (), None, None, BUY_SOURCE_DYNAMIC
    if ctx.dynamic_role == "all_in":
        all_in_net = value / (1 + vat) if vat is not None else None
        return (
            zone,
            (PriceComponent("dynamic_all_in", value),),
            all_in_net,
            value,
            BUY_SOURCE_DYNAMIC,
        )
    # energy_only: dynamic energy (net, incl. excise) + distribution of the zone, then VAT.
    if resolved is None or vat is None:
        return zone, (), None, None, BUY_SOURCE_DYNAMIC
    distribution = [PriceComponent(c, v) for c, v in resolved[1] if c in DISTRIBUTION]
    dyn_parts = (PriceComponent("dynamic_energy", value), *distribution)
    dyn_net = sum(c.pln_kwh for c in dyn_parts)
    return zone, dyn_parts, dyn_net, dyn_net * (1 + vat), BUY_SOURCE_DYNAMIC


def price_hours(ctx: PricingContext, rce_hours: Sequence[RceHour]) -> list[PriceHour]:
    """Price every hour of a day given its RCE hours (from ``RceSource.hours``)."""
    return [price_hour(ctx, h.start, h) for h in rce_hours]
