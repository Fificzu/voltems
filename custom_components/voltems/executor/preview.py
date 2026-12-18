"""Write preview (D-098): exactly what would be sent to the inverter, in order, before sending.

The same plans the writers execute (``plan_field_writes`` for the ToU program, then
``plan_runtime_writes`` for the global fields of the current hour), turned into the HA service
calls ``HaServiceSink`` would make: domain service, entity and data. A start time is shown as the
add-on's ``H:MM`` option (the writer still waits until the add-on offers it, its window) or as
``HH:MM:SS`` on a ``time`` entity (D-158).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..adapter.codec import domain_of, source_text, time_state
from ..planner.model import format_hmm
from .runtime import RuntimeWrite
from .tou_writer import FieldWrite


@dataclass(frozen=True, slots=True)
class PlannedCall:
    """One service call of a preview, in execution order."""

    order: int
    group: str  # "tou" | "runtime"
    field: str
    entity_id: str
    before: str
    after: str
    service: str
    data: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the panel."""
        return {
            "order": self.order,
            "group": self.group,
            "field": self.field,
            "entity_id": self.entity_id,
            "before": self.before,
            "after": self.after,
            "service": self.service,
            "data": self.data,
        }


def service_call(entity_id: str, value: float | str | bool) -> tuple[str, dict[str, Any]]:
    """Return the service and data ``HaServiceSink`` uses for ``value`` (mirrors the sink)."""
    domain = entity_id.split(".", 1)[0]
    if domain == "switch":
        return f"switch.turn_{'on' if value else 'off'}", {"entity_id": entity_id}
    if domain == "select":
        return "select.select_option", {"entity_id": entity_id, "option": value}
    if domain == "time":
        return "time.set_value", {"entity_id": entity_id, "time": value}
    return "number.set_value", {"entity_id": entity_id, "value": value}


def tou_calls(writes: Sequence[FieldWrite], start: int = 1) -> list[PlannedCall]:
    """List the calls of a ToU transaction (start times first, as the writer orders them)."""
    calls: list[PlannedCall] = []
    for offset, write in enumerate(writes):
        if write.kind == "time":
            before, after = format_hmm(int(write.before)), format_hmm(int(write.after))
            value: float | str | bool = (
                time_state(int(write.after)) if domain_of(write.entity_id) == "time" else after
            )
        elif write.kind == "number":
            before, after = str(write.before), str(write.after)
            value = float(write.after)
        else:
            before, after = source_text(write.before), source_text(write.after)
            value = write.after
        service, data = service_call(write.entity_id, value)
        calls.append(
            PlannedCall(
                start + offset, "tou", write.field, write.entity_id, before, after, service, data
            )
        )
    return calls


def runtime_calls(writes: Sequence[RuntimeWrite], start: int = 1) -> list[PlannedCall]:
    """List the calls of a runtime run (leave selling-first first, enter it last)."""
    calls: list[PlannedCall] = []
    for offset, write in enumerate(writes):
        service, data = service_call(write.entity_id, write.source_after)
        calls.append(
            PlannedCall(
                start + offset,
                "runtime",
                write.field,
                write.entity_id,
                source_text(write.source_before),
                source_text(write.source_after),
                service,
                data,
            )
        )
    return calls
