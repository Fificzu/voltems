"""Sign check of the mapped powers: does PV + grid + battery add up to the house? Pure.

Units are validated per field (``WRONG_UNIT``, kW -> W), but a sign is just a number: a grid
power with import negative, or a battery power with charging positive, reads fine and is
silently wrong. In canonical terms (D-026) the inverter's balance is

    pv + grid + battery = load + losses     (grid > 0 import, battery > 0 discharge)

so a reversed sign shows as a residual of twice that power, and flipping it makes the balance
fit. The check says "reversed" only when the mapping as it is does not fit and exactly one flip
does; anything else (small flows at night, a load sensor that misses some consumers, an inner
CT) is "unknown", never an alarm (D-158).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

# Losses and timing between sources are a few hundred watts at most on a home inverter.
BASE_TOLERANCE_W: Final = 250.0
RELATIVE_TOLERANCE: Final = 0.08
# Consecutive conclusive checks before a suspicion is raised or cleared (about 1-15 min).
CONFIRM_AFTER: Final = 20


class SignVerdict(StrEnum):
    """Outcome of one balance check."""

    OK = "ok"
    UNKNOWN = "unknown"
    GRID_REVERSED = "grid_reversed"
    BATTERY_REVERSED = "battery_reversed"


def check_signs(pv_w: float, grid_w: float, battery_w: float, load_w: float) -> SignVerdict:
    """Judge the signs of grid and battery power from one simultaneous reading."""
    scale = max(abs(pv_w), abs(grid_w), abs(battery_w), abs(load_w))
    tolerance = BASE_TOLERANCE_W + RELATIVE_TOLERANCE * scale

    def fits(grid_sign: int, battery_sign: int) -> bool:
        residual = pv_w + grid_sign * grid_w + battery_sign * battery_w - load_w
        return abs(residual) <= tolerance

    if fits(1, 1):
        return SignVerdict.OK
    # A flip can only be told apart when the flipped power is larger than the noise.
    grid = abs(grid_w) > tolerance and fits(-1, 1)
    battery = abs(battery_w) > tolerance and fits(1, -1)
    if grid and not battery:
        return SignVerdict.GRID_REVERSED
    if battery and not grid:
        return SignVerdict.BATTERY_REVERSED
    return SignVerdict.UNKNOWN


@dataclass(slots=True)
class SignWatch:
    """Turns single checks into a confirmed suspicion (raised and cleared with hysteresis)."""

    suspected: SignVerdict | None = None
    _candidate: SignVerdict | None = None
    _count: int = 0

    def observe(self, verdict: SignVerdict) -> bool:
        """Feed one check; returns True when ``suspected`` changed."""
        if verdict is SignVerdict.UNKNOWN:
            return False  # neither confirms nor clears anything
        if verdict is self._candidate:
            self._count += 1
        else:
            self._candidate, self._count = verdict, 1
        if self._count < CONFIRM_AFTER:
            return False
        new = None if verdict is SignVerdict.OK else verdict
        if new is self.suspected:
            return False
        self.suspected = new
        return True
