"""What the visitor set in the bar, and the integration settings that follow from it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final, Literal

from custom_components.voltems.adapter.capabilities import Capabilities
from custom_components.voltems.const import (
    OPT_AUTO,
    OPT_BATTERY,
    OPT_INSTALLATION,
    OPT_INVERTER,
    OPT_MODE,
    OPT_TARIFF,
)
from custom_components.voltems.data.tariffs import (
    METER_CLOCKS,
    Catalog,
    TariffSelection,
    product_choices,
)
from custom_components.voltems.planner.auto_settings import AutoSettings
from custom_components.voltems.planner.model import Limits, WorkMode
from custom_components.voltems.planner.settings import (
    InstallationSettings,
    Profiles,
    default_profiles,
)
from custom_components.voltems.setup_logic import BatterySettings

from .presets import ADDONS, CITIES, PROFILES, House, house, inverter

Weather = Literal["live", "sunny", "variable", "cloudy"]
WEATHERS: Final[tuple[Weather, ...]] = ("live", "sunny", "variable", "cloudy")
SOC_MIN: Final = 10
GRID_CHARGE_A: Final = 100  # default grid charging current, capped by the inverter
BATTERY_PRICE_PLN_KWH: Final = 1500.0  # for the wear cost: ~1500 zł per kWh of LFP storage
CYCLES: Final = 6000


class ConfigError(ValueError):
    """A bar value is out of range; the page shows it next to the field."""

    def __init__(self, field_name: str) -> None:
        super().__init__(field_name)
        self.field = field_name


@dataclass(frozen=True, slots=True)
class SimConfig:
    """The simulated installation and household."""

    house: str = "heat_pump_evening"
    latitude: float = 52.4
    longitude: float = 16.9
    pv_kwp: float = 10.0
    tilt: int = 35
    azimuth: int = 0
    inverter: str = "sun-10k-sg04lp3"
    export_limit_w: int = 10000
    battery_kwh: float = 15.0
    reserve_soc: int = 20
    annual_kwh: float = 3500.0
    profile: str = "evening"
    addons: frozenset[str] = field(default_factory=lambda: frozenset({"heat_pump"}))
    osd: str = "enea"
    product: str = "enea/enea_g12w_2026"
    weather: Weather = "live"
    meter_clock: str = "local"  # "local" (DST) or "winter" (fixed CET), as in the tariff form

    @classmethod
    def from_house(cls, preset: House) -> SimConfig:
        """Every field from a house preset."""
        lat, lon = CITIES.get(preset.city, (52.2, 21.0))
        inv = inverter(preset.inverter)
        return cls(
            house=preset.id,
            latitude=lat,
            longitude=lon,
            pv_kwp=preset.pv_kwp,
            tilt=preset.tilt,
            azimuth=preset.azimuth,
            inverter=inv.id,
            export_limit_w=inv.rated_w,
            battery_kwh=preset.battery_kwh,
            annual_kwh=preset.annual_kwh,
            profile=preset.profile,
            addons=preset.addons,
            osd=preset.osd,
            product=preset.product,
        )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> SimConfig:
        """Validate the bar (missing keys come from the house preset); raises ``ConfigError``."""
        base = cls.from_house(house(str(raw.get("house", "heat_pump_evening"))))
        values = {**{k: getattr(base, k) for k in base.__dataclass_fields__}, **raw}

        def number(name: str, low: float, high: float) -> float:
            try:
                value = float(values[name])
            except (KeyError, TypeError, ValueError) as err:
                raise ConfigError(name) from err
            if not low <= value <= high:
                raise ConfigError(name)
            return value

        addons = frozenset(str(a) for a in values.get("addons", ()))
        weather = str(values.get("weather", "live"))
        if not addons <= set(ADDONS):
            raise ConfigError("addons")
        if weather not in WEATHERS:
            raise ConfigError("weather")
        if str(values["profile"]) not in PROFILES:
            raise ConfigError("profile")
        if "/" not in str(values["product"]):
            raise ConfigError("product")
        if str(values.get("meter_clock", "local")) not in METER_CLOCKS:
            raise ConfigError("meter_clock")
        return replace(
            base,
            house=str(values["house"]),
            latitude=round(number("latitude", 49.0, 55.0), 1),
            longitude=round(number("longitude", 14.0, 24.5), 1),
            pv_kwp=number("pv_kwp", 0.0, 50.0),
            tilt=round(number("tilt", 0, 90)),
            azimuth=round(number("azimuth", -180, 180)),
            inverter=inverter(str(values["inverter"])).id,
            export_limit_w=round(number("export_limit_w", 0, 30000)),
            battery_kwh=number("battery_kwh", 1.0, 100.0),
            reserve_soc=round(number("reserve_soc", SOC_MIN, 90)),
            annual_kwh=number("annual_kwh", 500, 30000),
            profile=str(values["profile"]),
            addons=addons,
            osd=str(values["osd"]),
            product=str(values["product"]),
            weather=weather,  # checked against WEATHERS above
            meter_clock=str(values.get("meter_clock", "local")),
        )

    def to_dict(self) -> dict[str, Any]:
        """For the page (the bar's fields) and the share link."""
        return {
            **{k: getattr(self, k) for k in self.__dataclass_fields__},
            "addons": sorted(self.addons),
        }


@dataclass(frozen=True, slots=True)
class Derived:
    """Integration settings of the simulated installation."""

    battery: BatterySettings
    limits: Limits
    capabilities: Capabilities
    profiles: Profiles
    installation: InstallationSettings
    selection: TariffSelection


def derive(config: SimConfig, catalog: Catalog) -> Derived:
    """Battery, entity limits, mode profiles and installation as the wizard would set them."""
    inv = inverter(config.inverter)
    battery = BatterySettings(
        capacity_kwh=config.battery_kwh,
        reserve_soc=config.reserve_soc,
        wear_cost_pln_kwh=round(BATTERY_PRICE_PLN_KWH / CYCLES, 3),
        price_pln=BATTERY_PRICE_PLN_KWH * config.battery_kwh,
        cycles=CYCLES,
    )
    limits = Limits(
        soc_min=SOC_MIN,
        charge_current_max_a=inv.battery_current_a,
        discharge_current_max_a=inv.battery_current_a,
        grid_charge_current_max_a=inv.battery_current_a,
        export_limit_max_w=max(inv.rated_w, config.export_limit_w),
    )
    controls = {
        "battery_max_charge_current": float(inv.battery_current_a),
        "battery_max_discharge_current": float(inv.battery_current_a),
        "grid_charge_battery_current": float(min(GRID_CHARGE_A, inv.battery_current_a)),
        "export_limit_power": float(config.export_limit_w),
    }
    choice = next(
        (c for c in product_choices(catalog, config.osd) if c.value == config.product), None
    )
    if choice is None:
        raise ConfigError("product")
    seller, product = config.product.split("/", 1)
    return Derived(
        battery=battery,
        limits=limits,
        capabilities=Capabilities(
            tou_slots=6, time_step_min=15, time_window_constrained=True, soc_min=SOC_MIN
        ),
        profiles=default_profiles(controls, config.reserve_soc, limits),
        installation=InstallationSettings(WorkMode.ZERO_EXPORT_CT, inv.rated_w),
        selection=TariffSelection(
            osd=config.osd,
            tariff=choice.tariff.code,
            seller=seller,
            product=product,
            meter_clock=config.meter_clock,  # type: ignore[arg-type]  # validated in from_dict
        ),
    )


def options(derived: Derived, auto: AutoSettings, mode: str) -> dict[str, Any]:
    """``entry.options`` of the simulated installation (settings view, export)."""
    return {
        OPT_INVERTER: {"preset": "simulator"},
        OPT_BATTERY: derived.battery.to_dict(),
        OPT_TARIFF: derived.selection.to_dict(),
        OPT_INSTALLATION: derived.installation.to_dict(),
        OPT_AUTO: auto.to_dict(),
        OPT_MODE: mode,
    }
