"""Tariff catalog: OSD tariffs, zones and seller products (D-009, D-041, D-042, D-043).

The catalog is our own versioned JSON (``catalog/tariffs.json``, later also signed from the VoltEMS
server). All rates are net PLN/kWh. A rate entry applies from its ``from`` date until a later entry
of the same component replaces it. Zone rules are evaluated in order, first match wins, in local
time (D-042); a rule may be limited to a date range (``from``/``until``, inclusive) when an OSD
changes its zones between years (D-166). Fixed monthly fees are informational only and never
reach the optimisation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
from typing import Any, Final, Literal, cast

from .calendar import is_free_day, is_public_holiday

CATALOG_FILE: Final = Path(__file__).parent / "catalog" / "tariffs.json"

# Order in which BUY components are presented (energy first, then distribution).
COMPONENT_ORDER: Final = ("energy", "excise", "network", "quality", "oze", "cogeneration")
ALL_ZONES: Final = "*"
# Zone hours in OSD tariffs are given in winter time (CET). Meters that do not follow DST keep
# them in CET all year, so in summer the zones shift by +1 h in local time (D-042, D-048).
WINTER_TIME: Final = timezone(timedelta(hours=1))

# workday/free: Mon-Fri vs Sat, Sun and holidays (G12w); mon_sat/sunday: G12n (Sunday + holidays).
type DayKind = Literal["all", "workday", "free", "mon_sat", "sunday"]
DAY_KINDS: Final = ("all", "workday", "free", "mon_sat", "sunday")
type MeterClock = Literal["local", "winter"]
METER_CLOCKS: Final[tuple[MeterClock, ...]] = ("local", "winter")


class CatalogError(ValueError):
    """The catalog is malformed; it must not be used (fail-closed)."""


@dataclass(frozen=True, slots=True)
class ZoneRule:
    """One zone rule; ``hours`` are local [start, end) whole hours, end may wrap past midnight."""

    zone: str
    days: DayKind = "all"
    hours: tuple[tuple[int, int], ...] | None = None
    months: frozenset[int] | None = None
    valid_from: date | None = None
    valid_until: date | None = None

    def matches(self, local: datetime) -> bool:
        """Whether the hour starting at ``local`` falls into this rule."""
        day = local.date()
        if self.valid_from is not None and day < self.valid_from:
            return False
        if self.valid_until is not None and day > self.valid_until:
            return False
        if self.months is not None and local.month not in self.months:
            return False
        if not _day_matches(self.days, local.date()):
            return False
        if self.hours is None:
            return True
        return any(_in_range(local.hour, start, end) for start, end in self.hours)


def _day_matches(kind: DayKind, day: date) -> bool:
    if kind == "all":
        return True
    if kind in ("workday", "free"):
        return (kind == "free") == is_free_day(day)
    sunday = day.weekday() == 6 or is_public_holiday(day)
    return (kind == "sunday") == sunday


def _in_range(hour: int, start: int, end: int) -> bool:
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end  # wraps past midnight, e.g. 22 -> 6


@dataclass(frozen=True, slots=True)
class RateEntry:
    """Rates of one component from ``valid_from`` on; key is a zone or ``*`` for all zones."""

    component: str
    valid_from: date
    rates: Mapping[str, float]

    def rate(self, zone: str) -> float | None:
        """Rate for ``zone``; the zone-specific value wins over ``*``."""
        return self.rates.get(zone, self.rates.get(ALL_ZONES))


@dataclass(frozen=True, slots=True)
class FixedFee:
    """Monthly fee, shown for information only."""

    id: str
    variant: str
    pln_month: float


@dataclass(frozen=True, slots=True)
class Tariff:
    """An OSD tariff group (G11, G12w, ...)."""

    code: str
    zones: tuple[str, ...]
    rules: tuple[ZoneRule, ...]
    components: tuple[RateEntry, ...]
    fixed: tuple[FixedFee, ...]
    verified: bool
    note: str | None = None

    def zone_at(self, local: datetime) -> str:
        """Zone of the hour starting at ``local`` (an aware local datetime)."""
        for rule in self.rules:
            if rule.matches(local):
                return rule.zone
        raise CatalogError(f"{self.code}: no zone rule matches {local.isoformat()}")


@dataclass(frozen=True, slots=True)
class Osd:
    """Distribution system operator."""

    id: str
    name: str
    source: str
    components: tuple[RateEntry, ...]
    fixed: tuple[FixedFee, ...]
    tariffs: Mapping[str, Tariff]


@dataclass(frozen=True, slots=True)
class Product:
    """A seller's price list for one tariff group."""

    id: str
    name: str
    tariff: str
    energy: tuple[RateEntry, ...]
    verified: bool


@dataclass(frozen=True, slots=True)
class Seller:
    """Electricity seller (v1: default sellers, "sprzedawcy z urzędu")."""

    id: str
    name: str
    osd: frozenset[str]
    source: str
    products: Mapping[str, Product]


@dataclass(frozen=True, slots=True)
class Catalog:
    """The whole tariff catalog."""

    version: str
    valid_from: date
    vat_rate: float
    excise_pln_kwh: float
    osd: Mapping[str, Osd]
    sellers: Mapping[str, Seller]
    # Last day the rates are known to hold (20.12 review): later, the rates of the last year
    # stay in use, flagged as outdated, until a release brings the new tariffs.
    valid_until: date | None = None

    def outdated(self, day: date) -> bool:
        """Tell whether ``day`` is past the catalog's validity."""
        return self.valid_until is not None and day > self.valid_until


@dataclass(frozen=True, slots=True)
class TariffSelection:
    """What the user picked in the wizard (stored in ``entry.options``)."""

    osd: str
    tariff: str
    seller: str
    product: str
    # "local": the meter follows DST (remote/smart meters), "winter": fixed CET clock.
    meter_clock: MeterClock = "local"

    def to_dict(self) -> dict[str, str]:
        """JSON-friendly representation."""
        return {
            "osd": self.osd,
            "tariff": self.tariff,
            "seller": self.seller,
            "product": self.product,
            "meter_clock": self.meter_clock,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> TariffSelection:
        """Inverse of ``to_dict``; raises KeyError/ValueError on missing or invalid values."""
        clock = raw.get("meter_clock", "local")
        if clock not in METER_CLOCKS:
            raise ValueError(f"invalid meter_clock: {clock!r}")
        return cls(
            osd=str(raw["osd"]),
            tariff=str(raw["tariff"]),
            seller=str(raw["seller"]),
            product=str(raw["product"]),
            meter_clock=cast(MeterClock, clock),
        )


@dataclass(frozen=True, slots=True)
class ResolvedTariff:
    """A validated selection: the objects needed to price an hour."""

    osd: Osd
    tariff: Tariff
    seller: Seller
    product: Product
    meter_clock: MeterClock = "local"


# ── lookups ─────────────────────────────────────────────────────────────


def current_rate(
    entries: Sequence[RateEntry], component: str, day: date, zone: str
) -> float | None:
    """Rate of ``component`` valid on ``day`` for ``zone``; None when not defined."""
    valid = [e for e in entries if e.component == component and e.valid_from <= day]
    if not valid:
        return None
    return max(valid, key=lambda e: e.valid_from).rate(zone)


def resolve(catalog: Catalog, selection: TariffSelection) -> ResolvedTariff | None:
    """Validate a selection against the catalog; None when anything does not fit."""
    osd = catalog.osd.get(selection.osd)
    seller = catalog.sellers.get(selection.seller)
    if osd is None or seller is None or osd.id not in seller.osd:
        return None
    tariff = osd.tariffs.get(selection.tariff)
    product = seller.products.get(selection.product)
    if tariff is None or product is None or product.tariff != tariff.code:
        return None
    return ResolvedTariff(
        osd=osd, tariff=tariff, seller=seller, product=product, meter_clock=selection.meter_clock
    )


def buy_components(
    catalog: Catalog, resolved: ResolvedTariff, local: datetime
) -> tuple[str, list[tuple[str, float]]] | None:
    """Zone and net BUY components (PLN/kWh) of the hour starting at ``local``.

    None when any per-kWh component is missing for that date/zone (fail-closed: no guessed price).
    """
    meter_time = local.astimezone(WINTER_TIME) if resolved.meter_clock == "winter" else local
    zone = resolved.tariff.zone_at(meter_time)
    day = local.date()
    energy = current_rate(resolved.product.energy, "energy", day, zone)
    if energy is None:
        return None
    components: dict[str, float] = {"energy": energy, "excise": catalog.excise_pln_kwh}
    distribution = (*resolved.osd.components, *resolved.tariff.components)
    for component in sorted({e.component for e in distribution}):
        value = current_rate(distribution, component, day, zone)
        if value is None:
            return None
        components[component] = value
    order = {name: i for i, name in enumerate(COMPONENT_ORDER)}
    ordered = sorted(components.items(), key=lambda kv: order.get(kv[0], len(order)))
    return zone, ordered


@dataclass(frozen=True, slots=True)
class ProductChoice:
    """One selectable seller product for an OSD (wizard option)."""

    value: str  # "<seller>/<product>"
    seller: Seller
    product: Product
    tariff: Tariff

    @property
    def verified(self) -> bool:
        """Both the OSD tariff and the seller's prices are verified."""
        return self.tariff.verified and self.product.verified


def product_choices(catalog: Catalog, osd_id: str) -> list[ProductChoice]:
    """Products of sellers serving ``osd_id`` whose tariff the OSD offers, in a stable order."""
    osd = catalog.osd.get(osd_id)
    if osd is None:
        return []
    choices = [
        ProductChoice(
            value=f"{seller.id}/{product.id}",
            seller=seller,
            product=product,
            tariff=osd.tariffs[product.tariff],
        )
        for seller in catalog.sellers.values()
        if osd_id in seller.osd
        for product in seller.products.values()
        if product.tariff in osd.tariffs
    ]
    return sorted(choices, key=lambda c: (c.seller.name, c.tariff.code, c.product.name))


# ── loading ─────────────────────────────────────────────────────────────


def load_catalog(path: Path = CATALOG_FILE) -> Catalog:
    """Read and validate the built-in catalog (blocking I/O: run in the executor)."""
    return parse_catalog(json.loads(path.read_text(encoding="utf-8")))


def parse_catalog(raw: Mapping[str, Any]) -> Catalog:
    """Validate raw JSON into a ``Catalog``; raises ``CatalogError`` on anything unexpected."""
    try:
        osd = {o.id: o for o in (_osd(item) for item in raw["osd"])}
        sellers = {s.id: s for s in (_seller(item) for item in raw["sellers"])}
        catalog = Catalog(
            version=str(raw["catalog_version"]),
            valid_from=date.fromisoformat(raw["valid_from"]),
            vat_rate=_number(raw["vat_rate"]),
            excise_pln_kwh=_number(raw["excise_pln_kwh"]),
            osd=osd,
            sellers=sellers,
            valid_until=(
                date.fromisoformat(raw["valid_until"]) if raw.get("valid_until") else None
            ),
        )
    except (KeyError, TypeError, ValueError) as err:
        raise CatalogError(f"invalid tariff catalog: {err!r}") from err
    _check_references(catalog)
    return catalog


def _check_references(catalog: Catalog) -> None:
    for seller in catalog.sellers.values():
        for osd_id in seller.osd:
            if osd_id not in catalog.osd:
                raise CatalogError(f"seller {seller.id}: unknown OSD {osd_id}")
        for product in seller.products.values():
            if not any(product.tariff in catalog.osd[o].tariffs for o in seller.osd):
                raise CatalogError(f"product {product.id}: unknown tariff {product.tariff}")
            zones = next(
                catalog.osd[o].tariffs[product.tariff].zones
                for o in seller.osd
                if product.tariff in catalog.osd[o].tariffs
            )
            _check_rates(product.energy, zones, product.id)
    for osd in catalog.osd.values():
        for tariff in osd.tariffs.values():
            for rule in tariff.rules:
                if rule.zone not in tariff.zones:
                    raise CatalogError(f"{osd.id}/{tariff.code}: rule uses unknown zone")
            if tariff.rules[-1] != ZoneRule(zone=tariff.rules[-1].zone):
                raise CatalogError(f"{osd.id}/{tariff.code}: last rule must be a catch-all")
            _check_rates((*osd.components, *tariff.components), tariff.zones, tariff.code)


def _check_rates(entries: Sequence[RateEntry], zones: Sequence[str], owner: str) -> None:
    for entry in entries:
        for key in entry.rates:
            if key != ALL_ZONES and key not in zones:
                raise CatalogError(f"{owner}: rate for unknown zone {key}")
        if ALL_ZONES not in entry.rates and set(entry.rates) != set(zones):
            raise CatalogError(f"{owner}: {entry.component} does not cover all zones")


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"not a number: {value!r}")
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise ValueError(f"invalid rate: {value!r}")
    return result


def _rates(default: str | None, items: Sequence[Mapping[str, Any]]) -> tuple[RateEntry, ...]:
    """Parse rate entries; ``default`` names the component when entries carry no ``id``."""
    entries = []
    for item in items:
        component = str(item["id"]) if default is None else default
        rates = {str(k): _number(v) for k, v in item["rates"].items()}
        if not component or not rates:
            raise ValueError("rate entry without component or rates")
        entries.append(
            RateEntry(component=component, valid_from=date.fromisoformat(item["from"]), rates=rates)
        )
    return tuple(entries)


def _fixed(items: Sequence[Mapping[str, Any]]) -> tuple[FixedFee, ...]:
    return tuple(
        FixedFee(id=str(i["id"]), variant=str(i["variant"]), pln_month=_number(i["pln_month"]))
        for i in items
    )


def _rule(item: Mapping[str, Any]) -> ZoneRule:
    days = item.get("days", "all")
    if days not in DAY_KINDS:
        raise ValueError(f"invalid days: {days!r}")
    hours = item.get("hours")
    parsed_hours: tuple[tuple[int, int], ...] | None = None
    if hours is not None:
        parsed_hours = tuple((int(start), int(end)) for start, end in hours)
        if any(not (0 <= s <= 24 and 0 <= e <= 24) or s == e for s, e in parsed_hours):
            raise ValueError(f"invalid hours: {hours!r}")
    months = item.get("months")
    valid_from = date.fromisoformat(item["from"]) if item.get("from") else None
    valid_until = date.fromisoformat(item["until"]) if item.get("until") else None
    if valid_from is not None and valid_until is not None and valid_until < valid_from:
        raise ValueError(f"rule ends before it starts: {item!r}")
    return ZoneRule(
        zone=str(item["zone"]),
        days=cast(DayKind, days),
        hours=parsed_hours,
        months=frozenset(int(m) for m in months) if months is not None else None,
        valid_from=valid_from,
        valid_until=valid_until,
    )


def _tariff(item: Mapping[str, Any]) -> Tariff:
    rules = tuple(_rule(r) for r in item["rules"])
    if not rules:
        raise ValueError("tariff without rules")
    return Tariff(
        code=str(item["code"]),
        zones=tuple(str(z) for z in item["zones"]),
        rules=rules,
        components=_rates(None, item.get("components", [])),
        fixed=_fixed(item.get("fixed", [])),
        verified=bool(item["verified"]),
        note=item.get("note"),
    )


def _osd(item: Mapping[str, Any]) -> Osd:
    return Osd(
        id=str(item["id"]),
        name=str(item["name"]),
        source=str(item["source"]),
        components=_rates(None, item.get("components", [])),
        fixed=_fixed(item.get("fixed", [])),
        tariffs={t.code: t for t in (_tariff(t) for t in item["tariffs"])},
    )


def _seller(item: Mapping[str, Any]) -> Seller:
    products = (
        Product(
            id=str(p["id"]),
            name=str(p["name"]),
            tariff=str(p["tariff"]),
            energy=_rates("energy", p["energy"]),
            verified=bool(p["verified"]),
        )
        for p in item["products"]
    )
    return Seller(
        id=str(item["id"]),
        name=str(item["name"]),
        osd=frozenset(str(o) for o in item["osd"]),
        source=str(item["source"]),
        products={p.id: p for p in products},
    )
