"""The tariff form: validation shared by the options flow, the panel and the simulator (D-148).

Pure, so the simulator validates a tariff exactly like Home Assistant does.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .dynamic_price import ROLES, DynamicSettings
from .prices import SellSettings
from .tariffs import METER_CLOCKS, Catalog, TariffSelection, product_choices, resolve


@dataclass(frozen=True, slots=True)
class TariffChoice:
    """A validated tariff form."""

    selection: TariffSelection
    sell: SellSettings
    dynamic: DynamicSettings | None


def parse_tariff(  # noqa: PLR0913
    catalog: Catalog,
    *,
    osd: str,
    product: str,
    meter_clock: str,
    sell: Mapping[str, Any],
    dynamic: Mapping[str, Any],
) -> tuple[TariffChoice | None, str | None]:
    """Validate a tariff form; returns the choice or an i18n error key."""
    choices = product_choices(catalog, osd)
    if not choices:
        return None, "no_products"
    choice = next((c for c in choices if c.value == product), None)
    if choice is None or meter_clock not in METER_CLOCKS:
        return None, "tariff_invalid"
    selection = TariffSelection(
        osd=osd,
        tariff=choice.tariff.code,
        seller=choice.seller.id,
        product=choice.product.id,
        meter_clock=meter_clock,  # checked above
    )
    if resolve(catalog, selection) is None:
        return None, "tariff_invalid"
    try:
        multiplier = float(sell["multiplier"])
    except KeyError, TypeError, ValueError:
        return None, "tariff_invalid"
    if not 0 <= multiplier <= 2:
        return None, "tariff_invalid"
    entity = dynamic.get("entity_id")
    role = dynamic.get("role", ROLES[0])
    if entity and role not in ROLES:
        return None, "tariff_invalid"
    return (
        TariffChoice(
            selection,
            SellSettings(multiplier=multiplier, negative_as_zero=bool(sell["negative_as_zero"])),
            DynamicSettings(entity_id=str(entity), role=role) if entity else None,
        ),
        None,
    )
