"""Pure logic behind the setup wizard and options flow (no HA imports).

Form layout: the mapping review form has one section per field group; every catalog field is an
entity selector, signed fields additionally get a ``<field>_polarity`` selector.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from .adapter.codec import domain_of, values_fit
from .adapter.fields import FieldDef, FieldGroup, Polarity, catalog
from .adapter.mapping import FieldMapping, FieldStatus, InverterMapping
from .adapter.preset import Preset
from .const import OPT_BATTERY, OPT_INSTALLATION, OPT_INVERTER, OPT_TARIFF
from .planner.deposit import DEFAULT_DEPOSIT_VALUE, deposit_value

SECTIONS: Final[dict[FieldGroup, str]] = {
    FieldGroup.READ: "read",
    FieldGroup.READ_OPTIONAL: "read_optional",
    FieldGroup.TOU: "tou",
    FieldGroup.CONTROL: "control",
}

DEFAULT_BATTERY_CYCLES: Final = 6000
DEFAULT_RESERVE_SOC: Final = 20
WEAR_DECIMALS: Final = 4
# Least profit per kWh sold from the battery worth the round trip (D-130: 0.30 zl).
DEFAULT_SELL_MARGIN_PLN_KWH: Final = 0.30
MAX_SELL_MARGIN_PLN_KWH: Final = 5.0


def polarity_key(field_name: str) -> str:
    """Form key of the polarity selector for a signed field."""
    return f"{field_name}_polarity"


def read_error(mapping: InverterMapping, statuses: Mapping[str, FieldStatus]) -> str:
    """Form error for a mapping whose required read fields are not all OK.

    Only-unavailable means a correct mapping with data not published yet (e.g. right after an HA
    restart the Sunsynk add-on republishes SOC and counters only every 5 minutes).
    """
    broken = {
        statuses[name]
        for name, d in catalog(mapping.capabilities.tou_slots).items()
        if d.group is FieldGroup.READ and statuses.get(name) is not FieldStatus.OK
    }
    if broken and broken <= {FieldStatus.UNAVAILABLE}:
        return "read_fields_unavailable"
    return "read_fields_invalid"


def lacks_preset_values(
    definition: FieldDef, field: FieldMapping | None, status: FieldStatus
) -> bool:
    """Whether a field fails only for want of a value map, which only a preset gives.

    The custom preset has no value maps (the form cannot edit them), so its choice fields (work
    mode, a slot's grid charge) and bools on a ``select`` never validate. That is by design, not
    a wrong entity: the review says so once instead of listing each field.
    """
    return (
        status is FieldStatus.UNKNOWN_OPTIONS
        and field is not None
        and field.values is None
        and not values_fit(definition, domain_of(field.entity_id), None)
    )


def mapping_to_form(mapping: InverterMapping) -> dict[str, dict[str, Any]]:
    """Review-form data for a mapping (inverse of ``mapping_from_form``)."""
    form: dict[str, dict[str, Any]] = {section: {} for section in SECTIONS.values()}
    for name, definition in catalog(mapping.capabilities.tou_slots).items():
        current = mapping.fields.get(name)
        if current is None:
            continue
        section = form[SECTIONS[definition.group]]
        section[name] = current.entity_id
        if definition.polarities and current.polarity is not None:
            section[polarity_key(name)] = current.polarity.value
    return form


def mapping_from_form(
    preset: Preset, base: InverterMapping, form: Mapping[str, Mapping[str, Any]]
) -> InverterMapping:
    """Apply the submitted review form to the auto-mapped base.

    Empty selectors mean "not mapped". Select value maps come from the preset (they cannot be
    edited in the form); for the custom preset they stay unset, so ToU/control remain disabled.
    """
    fields: dict[str, FieldMapping] = {}
    for name, definition in catalog(base.capabilities.tou_slots).items():
        section = form.get(SECTIONS[definition.group], {})
        entity_id = section.get(name)
        if not entity_id:
            continue
        polarity: Polarity | None = None
        if definition.polarities:
            raw = section.get(polarity_key(name))
            polarity = Polarity(raw) if raw else None
        source = preset.sources.get(name)
        values = source.values if source is not None else None
        fields[name] = FieldMapping(str(entity_id), polarity, values)
    return InverterMapping(
        preset_id=base.preset_id,
        serial=base.serial,
        capabilities=base.capabilities,
        fields=fields,
        device_id=base.device_id,
    )


@dataclass(frozen=True, slots=True)
class BatterySettings:
    """Battery parameters entered in the wizard."""

    capacity_kwh: float
    reserve_soc: int
    wear_cost_pln_kwh: float
    price_pln: float | None = None
    cycles: int = DEFAULT_BATTERY_CYCLES
    sell_margin_pln_kwh: float = DEFAULT_SELL_MARGIN_PLN_KWH
    # What a zloty of prosumer deposit is worth (D-131): by season, or the manual value.
    deposit_auto: bool = True
    deposit_value: float = DEFAULT_DEPOSIT_VALUE

    def deposit_on(self, day: date) -> float:
        """Deposit value on ``day``."""
        return deposit_value(day, auto=self.deposit_auto, manual=self.deposit_value)

    def to_dict(self) -> dict[str, Any]:
        """Serialise for ``entry.options``."""
        return {
            "capacity_kwh": self.capacity_kwh,
            "reserve_soc": self.reserve_soc,
            "wear_cost_pln_kwh": self.wear_cost_pln_kwh,
            "price_pln": self.price_pln,
            "cycles": self.cycles,
            "sell_margin_pln_kwh": self.sell_margin_pln_kwh,
            "deposit_auto": self.deposit_auto,
            "deposit_value": self.deposit_value,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> BatterySettings:
        """Deserialise from ``entry.options``."""
        return cls(
            capacity_kwh=float(data["capacity_kwh"]),
            reserve_soc=int(data["reserve_soc"]),
            wear_cost_pln_kwh=float(data["wear_cost_pln_kwh"]),
            price_pln=data.get("price_pln"),
            cycles=int(data.get("cycles", DEFAULT_BATTERY_CYCLES)),
            sell_margin_pln_kwh=float(data.get("sell_margin_pln_kwh", DEFAULT_SELL_MARGIN_PLN_KWH)),
            deposit_auto=bool(data.get("deposit_auto", True)),
            deposit_value=float(data.get("deposit_value", DEFAULT_DEPOSIT_VALUE)),
        )


def wear_cost(price_pln: float, capacity_kwh: float, cycles: int) -> float:
    """Battery wear cost per kWh: price / (capacity * cycles)."""
    return round(price_pln / (capacity_kwh * cycles), WEAR_DECIMALS)


def _economics(
    form: Mapping[str, Any], current: BatterySettings | None
) -> tuple[float, bool, float]:
    """Sale margin and deposit value from the form; fields it lacks keep ``current``'s."""
    margin_raw = form.get("sell_margin_pln_kwh")
    if margin_raw is None:
        margin = current.sell_margin_pln_kwh if current else DEFAULT_SELL_MARGIN_PLN_KWH
    else:
        margin = float(margin_raw)
    auto_raw = form.get("deposit_auto")
    deposit_auto = bool(auto_raw) if auto_raw is not None else not current or current.deposit_auto
    deposit_raw = form.get("deposit_value")
    if deposit_raw is None:
        deposit = current.deposit_value if current else DEFAULT_DEPOSIT_VALUE
    else:
        deposit = float(deposit_raw)
    return margin, deposit_auto, deposit


def parse_battery(
    form: Mapping[str, Any], soc_min: int, current: BatterySettings | None = None
) -> tuple[BatterySettings | None, dict[str, str]]:
    """Validate the battery form. Returns settings or form errors (field -> i18n error key).

    A form without the sale margin (the HA wizard) keeps ``current``'s.
    """
    errors: dict[str, str] = {}
    capacity = float(form.get("capacity_kwh") or 0)
    reserve = int(form.get("reserve_soc") or 0)
    cycles = int(form.get("cycles") or DEFAULT_BATTERY_CYCLES)
    price = form.get("price_pln")
    override = form.get("wear_cost_pln_kwh")
    margin, deposit_auto, deposit = _economics(form, current)

    if capacity <= 0:
        errors["capacity_kwh"] = "invalid_capacity"
    if not soc_min <= reserve <= 100:
        errors["reserve_soc"] = "reserve_below_min"
    if cycles < 100:
        errors["cycles"] = "invalid_cycles"
    if override is None and not price:
        errors["base"] = "wear_required"
    if not 0 <= margin <= MAX_SELL_MARGIN_PLN_KWH:
        errors["sell_margin_pln_kwh"] = "invalid_sell_margin"
    if not 0 <= deposit <= 1:
        errors["deposit_value"] = "invalid_deposit_value"
    if errors:
        return None, errors

    price_value = float(price) if price else None
    if override is not None:
        wear = round(float(override), WEAR_DECIMALS)
    else:
        assert price_value is not None  # guaranteed by the wear_required check above
        wear = wear_cost(price_value, capacity, cycles)
    return (
        BatterySettings(
            capacity_kwh=capacity,
            reserve_soc=reserve,
            wear_cost_pln_kwh=wear,
            price_pln=price_value,
            cycles=cycles,
            sell_margin_pln_kwh=round(margin, 2),
            deposit_auto=deposit_auto,
            deposit_value=round(deposit, 2),
        ),
        {},
    )


def installation_set(options: Mapping[str, Any]) -> bool:
    """Tell whether the load connection (normal-operation variant) is set (D-084)."""
    raw = options.get(OPT_INSTALLATION)
    return isinstance(raw, Mapping) and raw.get("normal_variant") is not None


def setup_state(options: Mapping[str, Any]) -> dict[str, bool]:
    """Which required sections are filled (the panel blocks itself until all are)."""
    return {
        "inverter": OPT_INVERTER in options,
        "battery": OPT_BATTERY in options,
        "tariff": OPT_TARIFF in options,
        "installation": installation_set(options),
    }
