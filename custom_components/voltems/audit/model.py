"""Audit events (pure; shared with the simulator, D-148).

Events are language-neutral: ``key`` is an i18n slug and ``params`` its parameters; the panel
translates. ``details`` hold machine-readable data (diffs, values).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final

RETENTION: Final = timedelta(days=30)
MAX_EVENTS: Final = 5000


class EventType(StrEnum):
    """Event categories from 07 (subset used so far)."""

    WRITE = "write"
    TXN = "txn"
    TOU_CHANGE = "tou_change"
    CONFIG_CHANGE = "config_change"
    PLAN = "plan"
    SHADOW_WRITE = "shadow_write"
    CONTROL_CHANGE = "control_change"
    DATA_ISSUE = "data_issue"
    ERROR = "error"


class Severity(StrEnum):
    """How much attention an event deserves."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """One log entry."""

    ts: datetime
    type: EventType
    severity: Severity
    key: str
    params: dict[str, Any] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the Store and the panel."""
        return {
            "ts": self.ts.isoformat(),
            "type": self.type.value,
            "severity": self.severity.value,
            "key": self.key,
            "params": self.params,
            "details": self.details,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AuditEvent:
        """Deserialise; raises on malformed data."""
        ts = datetime.fromisoformat(str(data["ts"]))
        if ts.tzinfo is None:
            msg = "naive timestamp"
            raise ValueError(msg)
        return cls(
            ts=ts,
            type=EventType(data["type"]),
            severity=Severity(data["severity"]),
            key=str(data["key"]),
            params=dict(data.get("params", {})),
            details=dict(data.get("details", {})),
        )


def prune(
    events: list[AuditEvent], now: datetime, retention: timedelta = RETENTION
) -> list[AuditEvent]:
    """Drop events older than ``retention`` and keep at most ``MAX_EVENTS`` newest."""
    cutoff = now - retention
    kept = [e for e in events if e.ts >= cutoff]
    return kept[-MAX_EVENTS:]
