"""Least SELL price of a Manual Sell hour (D-130, D-131, D-132).

A kWh sold from the battery costs one of two things:

- refilling it at the cheapest BUY price, through both losses, plus the wear of taking it out,
  when the battery still covers the house until that cheap hour;
- buying it back for the house at the dear price, when the sale leaves too little for the house
  before the battery is refilled (23.11: sold at 1.47 at 7:00, then the house bought at 1.19).

Which one depends on what the Sell hours leave: the stop SOC of the last hour of a run of Sell
hours against the house's deficit (consumption minus PV, forecast) until the next cheap hour.
The share of the run's sale that the house buys back is priced at the dear price, the rest at
the refill. Costs and the margin are weighed with the deposit's value ``d``; a sale earns
SELL x ``d``, so the floor on the published SELL price is the weighed floor / ``d``.

Pure, no HA imports.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Final

from .deposit import effective_buy
from .model import HourSetting, Mode
from .simulate import Battery

EPS: Final = 1e-9


@dataclass(frozen=True, slots=True)
class FloorHour:
    """One hour of the day the draft meets (kWh, PLN/kWh; None = unknown)."""

    setting: HourSetting
    buy: float | None
    buy_distribution: float | None
    deposit: float
    load: float | None
    pv: float | None


def _next(i: int, n: int, *, cyclic: bool) -> int | None:
    j = i + 1
    if j < n:
        return j
    return 0 if cyclic else None


def _run_end(hours: Sequence[FloorHour], i: int, *, cyclic: bool) -> int:
    """Last hour of the run of Sell hours that contains ``i``."""
    end = i
    for _ in range(len(hours) - 1):
        j = _next(end, len(hours), cyclic=cyclic)
        if j is None or j == i or hours[j].setting.mode is not Mode.SELL:
            break
        end = j
    return end


def _run_hours(hours: Sequence[FloorHour], end: int, *, cyclic: bool) -> list[int]:
    """Hours of the run ending at ``end``, latest first."""
    run = [end]
    n = len(hours)
    j = end
    for _ in range(n - 1):
        j = j - 1 if j > 0 else (n - 1 if cyclic else -1)
        if j < 0 or j == end or hours[j].setting.mode is not Mode.SELL:
            break
        run.append(j)
    return run


def manual_sell_floors(
    hours: Sequence[FloorHour],
    *,
    capacity_kwh: float,
    battery: Battery,
    margin_pln_kwh: float,
    cyclic: bool,
) -> list[float | None]:
    """Least published SELL price per hour; ``None`` without any BUY price (fail closed).

    ``cyclic`` treats ``hours`` as a daily template (hour 23 is followed by hour 0). An unknown
    BUY price ends the look-ahead; an unknown consumption counts as bought back in full.
    """
    n = len(hours)
    weighed = [
        effective_buy(h.buy, h.buy_distribution, h.deposit) if h.buy is not None else None
        for h in hours
    ]
    known = [b for b in weighed if b is not None]
    if not known:
        return [None] * n
    cheapest = min(known)
    refill = (
        cheapest / (battery.eff_charge * battery.eff_discharge)
        + battery.wear_pln_kwh / battery.eff_discharge
    )
    floors: list[float | None] = []
    for i, hour in enumerate(hours):
        share, rebuy = 0.0, 0.0
        if hour.setting.mode is Mode.SELL:
            share, rebuy = _rebuy(
                hours,
                weighed,
                i,
                cheapest=cheapest,
                capacity_kwh=capacity_kwh,
                battery=battery,
                cyclic=cyclic,
            )
        weighed_floor = refill + share * max(0.0, rebuy - refill) + margin_pln_kwh
        d = hour.deposit
        floors.append(weighed_floor / d if d > 0 else math.inf)
    return floors


def _rebuy(  # noqa: PLR0913 - pure helper of manual_sell_floors
    hours: Sequence[FloorHour],
    weighed: Sequence[float | None],
    i: int,
    *,
    cheapest: float,
    capacity_kwh: float,
    battery: Battery,
    cyclic: bool,
) -> tuple[float, float]:
    """Share of the run's sale bought back by the house, and the dearest BUY it pays."""
    n = len(hours)
    end = _run_end(hours, i, cyclic=cyclic)
    stop = max(hours[end].setting.tou_soc, hours[end].setting.sell_stop_soc or 0)
    rebuy, deficit, unknown = 0.0, 0.0, False
    after = _next(end, n, cyclic=cyclic)
    floor_soc = hours[after].setting.tou_soc if after is not None else stop
    j = after
    for _ in range(n):
        if j is None or j == i:
            break
        price = weighed[j]
        if price is None or price <= cheapest + EPS:
            break
        rebuy = max(rebuy, price)
        load, pv = hours[j].load, hours[j].pv
        if load is None:
            unknown = True
        else:
            deficit += max(0.0, load - (pv or 0.0))
        j = _next(j, n, cyclic=cyclic)
    if rebuy <= 0:
        return 0.0, 0.0  # the cheap hour comes right after the sale
    if unknown:
        return 1.0, rebuy
    left = capacity_kwh * max(0, stop - floor_soc) / 100 * battery.eff_discharge
    shortfall = max(0.0, deficit - left)
    run = _run_hours(hours, end, cyclic=cyclic)
    sold = min(
        sum(hours[k].setting.export_limit_w for k in run) / 1000,
        capacity_kwh * max(0, 100 - stop) / 100 * battery.eff_discharge,
    )
    if sold <= EPS:
        return 0.0, rebuy
    return min(1.0, shortfall / sold), rebuy
