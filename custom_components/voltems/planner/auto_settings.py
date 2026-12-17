"""AUTO settings and the planner limits derived from them (pure; also runs in the simulator, D-148).

``AutoSettings`` is ``entry.options[OPT_AUTO]``. ``planner_settings`` turns the mode profiles (what
the inverter will be told) and the battery into the planner's power and price limits.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Protocol

from .auto import PlannerSettings
from .model import Installation
from .power import NOMINAL_VOLTAGE, discharge_kw
from .settings import Profiles
from .strategies import ArbitrageMode, Strategy

DEFAULT_HYSTERESIS: Final = 0.20
DEFAULT_RESERVE_SOC: Final = 50
DEFAULT_STORM_RESERVE_SOC: Final = 50
# Entities that can raise the storm reserve (D-146): an on/off alert or the user's own toggle.
STORM_DOMAINS: Final = ("binary_sensor", "input_boolean")
MAX_READY_HOUR: Final = 12


class BatteryParams(Protocol):
    """The battery fields the planner needs (``setup_logic.BatterySettings`` satisfies it)."""

    @property
    def capacity_kwh(self) -> float:
        """Usable capacity."""
        ...

    @property
    def reserve_soc(self) -> int:
        """Reserve the plan never goes below."""
        ...

    @property
    def wear_cost_pln_kwh(self) -> float:
        """Wear cost per kWh through the battery."""
        ...

    @property
    def sell_margin_pln_kwh(self) -> float:
        """Minimum gain for a battery sale."""
        ...


@dataclass(frozen=True, slots=True)
class AutoSettings:
    """``entry.options[OPT_AUTO]``."""

    strategy: Strategy = Strategy.MAX_PROFIT
    arbitrage: ArbitrageMode = ArbitrageMode.OFF
    hysteresis_pln: float = DEFAULT_HYSTERESIS
    # Cheap-day reserve (D-086): SOC kept on days wholly in the cheapest zone (G12w weekends,
    # holidays), ready from ``reserve_ready_hour`` (0 = midnight; later = PV may fill it).
    reserve_enabled: bool = False
    reserve_soc: int = DEFAULT_RESERVE_SOC
    reserve_ready_hour: int = 0
    # Storm / blackout reserve (D-146): while ``storm_entity`` is on, every hour keeps this SOC.
    storm_entity: str | None = None
    storm_reserve_soc: int = DEFAULT_STORM_RESERVE_SOC

    def to_dict(self) -> dict[str, Any]:
        """Serialise."""
        return {
            "strategy": self.strategy.value,
            "arbitrage": self.arbitrage.value,
            "hysteresis_pln": self.hysteresis_pln,
            "reserve_enabled": self.reserve_enabled,
            "reserve_soc": self.reserve_soc,
            "reserve_ready_hour": self.reserve_ready_hour,
            "storm_entity": self.storm_entity,
            "storm_reserve_soc": self.storm_reserve_soc,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> AutoSettings:
        """Deserialise; missing section = defaults, malformed raises."""
        if not raw:
            return cls()
        hysteresis = float(raw.get("hysteresis_pln", DEFAULT_HYSTERESIS))
        if not 0 <= hysteresis <= 100:
            msg = f"invalid hysteresis: {hysteresis}"
            raise ValueError(msg)
        reserve_enabled = raw.get("reserve_enabled", False)
        if not isinstance(reserve_enabled, bool):
            msg = "reserve_enabled must be a boolean"
            raise TypeError(msg)
        reserve_soc = int(raw.get("reserve_soc", DEFAULT_RESERVE_SOC))
        ready = int(raw.get("reserve_ready_hour", 0))
        if not 0 <= reserve_soc <= 100 or not 0 <= ready <= MAX_READY_HOUR:
            msg = f"invalid reserve: {reserve_soc} % from {ready}:00"
            raise ValueError(msg)
        storm_entity = raw.get("storm_entity")
        if storm_entity is not None and (
            not isinstance(storm_entity, str) or storm_entity.split(".", 1)[0] not in STORM_DOMAINS
        ):
            msg = f"invalid storm entity: {storm_entity!r}"
            raise ValueError(msg)
        storm_soc = int(raw.get("storm_reserve_soc", DEFAULT_STORM_RESERVE_SOC))
        if not 0 <= storm_soc <= 100:
            msg = f"invalid storm reserve: {storm_soc} %"
            raise ValueError(msg)
        return cls(
            Strategy(raw.get("strategy", Strategy.MAX_PROFIT.value)),
            _arbitrage_mode(raw.get("arbitrage", ArbitrageMode.OFF.value)),
            hysteresis,
            reserve_enabled,
            reserve_soc,
            ready,
            storm_entity or None,
            storm_soc,
        )


def _arbitrage_mode(raw: Any) -> ArbitrageMode:
    """Arbitrage mode; the former on/off switch (before D-088) maps on to the single window."""
    if isinstance(raw, bool):
        return ArbitrageMode.SINGLE if raw else ArbitrageMode.OFF
    return ArbitrageMode(raw)


def planner_settings(  # noqa: PLR0913 - explicit inputs of a pure function
    auto: AutoSettings,
    *,
    battery: BatteryParams,
    profiles: Profiles,
    installation: Installation | None,
    soc_min: int,
    voltage: float | None,
) -> PlannerSettings:
    """Planner limits from the mode profiles (what the inverter will be told) and the battery."""
    v = voltage if voltage and voltage > 0 else NOMINAL_VOLTAGE
    slot_power_w = installation.slot_power_w if installation else None
    normal, charge, sell = profiles.normal, profiles.charge, profiles.sell
    return PlannerSettings(
        strategy=auto.strategy,
        arbitrage=auto.arbitrage,
        capacity_kwh=battery.capacity_kwh,
        reserve_soc=battery.reserve_soc,
        wear_pln_kwh=battery.wear_cost_pln_kwh,
        sell_margin_pln_kwh=battery.sell_margin_pln_kwh,
        min_export_price=normal.min_sell_price or 0.0,
        min_sell_price=sell.min_sell_price or 0.0,
        max_charge_kw=normal.charge_current_a * v / 1000,
        max_discharge_kw=discharge_kw(normal.discharge_current_a, v, slot_power_w),
        max_grid_charge_kw=(charge.grid_charge_current_a or 0.0) * v / 1000,
        max_export_kw=max(sell.export_limit_w, normal.export_limit_w) / 1000,
        voltage_v=v,
        slot_power_w=slot_power_w,
        soc_min=soc_min,
    )
