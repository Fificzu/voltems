"""What a given inverter provider can do."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Capabilities:
    """Provider capabilities declared by a preset."""

    tou_slots: int = 6
    time_step_min: int = 15
    # Each ToU start time may only move between its neighbours (Sunsynk add-on).
    time_window_constrained: bool = False
    soc_min: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Capabilities:
        """Build from preset JSON, rejecting unknown keys and nonsense values."""
        unknown = set(data) - {"tou_slots", "time_step_min", "time_window_constrained", "soc_min"}
        if unknown:
            msg = f"Unknown capability keys: {sorted(unknown)}"
            raise ValueError(msg)
        caps = cls(**data)
        if not 1 <= caps.tou_slots <= 12:
            msg = f"tou_slots out of range: {caps.tou_slots}"
            raise ValueError(msg)
        if caps.time_step_min not in (1, 5, 15, 30, 60):
            msg = f"Unsupported time_step_min: {caps.time_step_min}"
            raise ValueError(msg)
        if not 0 <= caps.soc_min <= 100:
            msg = f"soc_min out of range: {caps.soc_min}"
            raise ValueError(msg)
        return caps
