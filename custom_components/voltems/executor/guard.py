"""The ONLY path for physical writes to the inverter (07, D-021, D-058).

Every write is checked here, in order: master switch, grid connection (no writes off-grid or
when the connection is unknown, D-144), active transaction, write domain, entity
mapped to the inverter (never another integration's entity, D-107), availability,
value range (min/max/step/options from the entity's own attributes) and the daily write limit.
Every attempt, accepted or rejected, is reported to ``on_event`` (the audit log).

A write that passes the checks goes to a *sink*. ``HaServiceSink`` holds the only HA service
calls of the integration (``number.set_value``, ``select.select_option``, ``switch.turn_on/off``
and ``time.set_value`` for ToU start times on ha-solarman and ESPHome, D-158).
Writes are unlocked since 15.11.2026 (D-094,
D-112): ``production_sink`` returns ``HaServiceSink``. Setting ``WRITES_UNLOCKED`` back to False
returns to ``DryRunSink``, which refuses everything (D-058). Tests use the inverter simulator
or mocked HA services.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
import math
from typing import Final, Protocol
from uuid import uuid4

from homeassistant.core import HomeAssistant

from ..adapter.mapping import UNAVAILABLE_STATES, EntitySnapshot
from ..adapter.reader import GridState
from ..planner.model import parse_hmm

WRITE_DOMAINS: Final = frozenset({"number", "select", "switch", "time"})
DEFAULT_DAILY_LIMIT: Final = 200
# A blocking service call that hangs (e.g. a stuck integration) would hold the transaction lock
# and the 60 s check forever, with no sale stop: give up after this long (20.12 review). The
# value may still land, so callers treat it like a readback timeout (rolled back).
SERVICE_TIMEOUT: Final = 30.0
# Writes unlocked since 15.11.2026 (D-094, D-112).
# False makes every physical write impossible again (dry-run sink).
WRITES_UNLOCKED: Final = True

WriteValue = float | str | bool


class Rejection(StrEnum):
    """Why the guard refused a write (i18n slug)."""

    CONTROL_OFF = "control_off"
    OFF_GRID = "off_grid"
    GRID_UNKNOWN = "grid_unknown"
    NO_TRANSACTION = "no_transaction"
    ENTITY_UNAVAILABLE = "entity_unavailable"
    WRONG_DOMAIN = "wrong_domain"
    NOT_MAPPED = "not_mapped"
    WRONG_TYPE = "wrong_type"
    RANGE_UNKNOWN = "range_unknown"
    OUT_OF_RANGE = "out_of_range"
    NOT_AN_OPTION = "not_an_option"
    DAILY_LIMIT = "daily_limit"
    DRY_RUN = "dry_run"
    SINK_ERROR = "sink_error"


@dataclass(frozen=True, slots=True)
class WriteRequest:
    """One physical write: ``value`` is already in the source's terms (option, number, bool)."""

    field: str
    entity_id: str
    value: WriteValue


class GuardRejected(Exception):
    """The guard (or the sink behind it) refused a write."""

    def __init__(self, reason: Rejection, request: WriteRequest, detail: str = "") -> None:
        super().__init__(f"{reason.value}: {request.entity_id} <- {request.value!r} {detail}")
        self.reason = reason
        self.request = request
        self.detail = detail

    @property
    def maybe_written(self) -> bool:
        """The service was called: the value may have reached the inverter (roll it back too).

        Every other rejection happens before the call, so nothing was written.
        """
        return self.reason is Rejection.SINK_ERROR


@dataclass(frozen=True, slots=True)
class Transaction:
    """A group of writes that succeed or roll back together."""

    id: str
    kind: str


class TransactionBusy(Exception):
    """Another transaction holds the lock."""


class TransactionLock:
    """At most one transaction at a time (07: the guard checks the active one)."""

    def __init__(self) -> None:
        self._active: Transaction | None = None
        self._idle = asyncio.Event()
        self._idle.set()

    @property
    def active(self) -> Transaction | None:
        """The running transaction, if any."""
        return self._active

    def begin(self, kind: str) -> Transaction:
        """Start a transaction or raise ``TransactionBusy``."""
        if self._active is not None:
            raise TransactionBusy(self._active.kind)
        self._active = Transaction(uuid4().hex, kind)
        self._idle.clear()
        return self._active

    def end(self, txn: Transaction) -> None:
        """Release the lock held by ``txn``."""
        if self._active is txn:
            self._active = None
            self._idle.set()

    async def async_wait_idle(self, wait_s: float) -> bool:
        """Wait until no transaction runs; False when one still runs after ``wait_s``."""
        try:
            async with asyncio.timeout(wait_s):
                await self._idle.wait()
        except TimeoutError:
            return False
        return True


@dataclass(frozen=True, slots=True)
class GuardEvent:
    """Audit record of one write attempt; ``outcome`` is ``"sent"`` or a rejection."""

    ts: datetime
    txn_id: str | None
    request: WriteRequest
    outcome: str
    detail: str = ""


class WriteSink(Protocol):
    """Where accepted writes go."""

    async def async_write(self, request: WriteRequest) -> None:
        """Perform the write or raise ``GuardRejected``."""


class DryRunSink:
    """E4a production sink: refuses every write (D-058)."""

    async def async_write(self, request: WriteRequest) -> None:
        """Refuse."""
        raise GuardRejected(Rejection.DRY_RUN, request)


class HaServiceSink:
    """E4b sink: the only HA service calls of the integration (07, D-094).

    The value is already checked by the guard against the entity's own attributes; the call is
    blocking, so a failing service raises here and the guard records ``sink_error``. A call
    that does not return within ``timeout`` raises too (``sink_error``, detail ``timeout``).
    """

    def __init__(self, hass: HomeAssistant, timeout: float = SERVICE_TIMEOUT) -> None:
        self._hass = hass
        self._timeout = timeout

    async def async_write(self, request: WriteRequest) -> None:
        """Call the write service of the entity's domain, at most ``timeout`` seconds."""
        try:
            async with asyncio.timeout(self._timeout):
                await self._call(request)
        except TimeoutError as err:
            raise GuardRejected(Rejection.SINK_ERROR, request, "timeout") from err

    async def _call(self, request: WriteRequest) -> None:
        target = {"entity_id": request.entity_id}
        domain = request.entity_id.split(".", 1)[0]
        value = request.value
        if domain == "number" and not isinstance(value, bool | str):
            await self._hass.services.async_call(
                "number", "set_value", {**target, "value": value}, blocking=True
            )
        elif domain == "select" and isinstance(value, str):
            await self._hass.services.async_call(
                "select", "select_option", {**target, "option": value}, blocking=True
            )
        elif domain == "switch" and isinstance(value, bool):
            service = "turn_on" if value else "turn_off"
            await self._hass.services.async_call("switch", service, target, blocking=True)
        elif domain == "time" and isinstance(value, str):
            await self._hass.services.async_call(
                "time", "set_value", {**target, "time": value}, blocking=True
            )
        else:
            raise GuardRejected(Rejection.WRONG_TYPE, request, domain)


def production_sink(hass: HomeAssistant) -> WriteSink:
    """Return the sink used on HA: dry run until writes are unlocked (D-094)."""
    if WRITES_UNLOCKED:
        return HaServiceSink(hass)
    return DryRunSink()


def _number_check(value: WriteValue, attributes: object) -> tuple[Rejection, str] | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return Rejection.WRONG_TYPE, ""
    attrs = attributes if isinstance(attributes, dict) else {}
    try:
        low, high = float(attrs["min"]), float(attrs["max"])
        step = float(attrs.get("step", 1))
    except KeyError, TypeError, ValueError:
        return Rejection.RANGE_UNKNOWN, ""
    if not low <= value <= high:
        return Rejection.OUT_OF_RANGE, f"[{low}, {high}]"
    if step > 0:
        ratio = (value - low) / step
        if abs(ratio - round(ratio)) > 1e-6:
            return Rejection.OUT_OF_RANGE, f"step {step}"
    return None


def check_value(
    domain: str, value: WriteValue, snapshot: EntitySnapshot
) -> tuple[Rejection, str] | None:
    """Value check against the entity's own attributes; ``None`` when acceptable."""
    if domain == "number":
        return _number_check(value, dict(snapshot.attributes))
    if domain == "select":
        options = snapshot.attributes.get("options")
        if not isinstance(value, str):
            return Rejection.WRONG_TYPE, ""
        if not isinstance(options, list):
            return Rejection.RANGE_UNKNOWN, ""
        return None if value in options else (Rejection.NOT_AN_OPTION, "")
    if domain == "switch":
        return None if isinstance(value, bool) else (Rejection.WRONG_TYPE, "")
    if domain == "time":
        # A start time: whole minutes, "HH:MM:SS" as the time entity takes it.
        if not isinstance(value, str) or parse_hmm(value) is None:
            return Rejection.WRONG_TYPE, ""
        return None
    return Rejection.WRONG_DOMAIN, domain


class Guard:
    """Checks every write and hands accepted ones to the sink."""

    def __init__(  # noqa: PLR0913 - explicit keyword-only dependencies, wired in one place
        self,
        *,
        sink: WriteSink,
        lookup: Callable[[str], EntitySnapshot | None],
        allowed: Callable[[str], bool],
        control_enabled: Callable[[], bool],
        lock: TransactionLock,
        now: Callable[[], datetime],
        daily_limit: int = DEFAULT_DAILY_LIMIT,
        on_event: Callable[[GuardEvent], None] | None = None,
        grid: Callable[[], GridState] = lambda: GridState.ABSENT,
    ) -> None:
        self._sink = sink
        self._lookup = lookup
        self._allowed = allowed
        self._control_enabled = control_enabled
        self._lock = lock
        self._now = now
        self._daily_limit = daily_limit
        self._on_event = on_event
        self._grid = grid
        self._day: date | None = None
        self._sent_today = 0

    @property
    def sent_today(self) -> int:
        """Writes handed to the sink today (local date of ``now``)."""
        self._roll_day()
        return self._sent_today

    @property
    def counter(self) -> tuple[date, int]:
        """Today's date and write count (persisted: a restart must not reset the limit)."""
        self._roll_day()
        assert self._day is not None
        return self._day, self._sent_today

    def restore_counter(self, day: date, count: int) -> None:
        """Continue a persisted count; another day's count is dropped."""
        self._roll_day()
        if day == self._day and count > self._sent_today:
            self._sent_today = count

    def has_budget(self, writes: int) -> bool:
        """Whether ``writes`` and a rollback of all of them fit in today's limit.

        A transaction asks before its first write: the limit must never cut off the rollback
        of a half-written transaction, which would leave the inverter in a mixed state.
        """
        return self.has_room(2 * writes)

    def has_room(self, writes: int) -> bool:
        """Whether ``writes`` more writes, rollbacks included, fit in today's limit."""
        return self.sent_today + writes <= self._daily_limit

    def _roll_day(self) -> None:
        today = self._now().date()
        if today != self._day:
            self._day, self._sent_today = today, 0

    def _check(
        self, request: WriteRequest, txn: Transaction | None
    ) -> tuple[Rejection, str] | None:
        if not self._control_enabled():
            return Rejection.CONTROL_OFF, ""
        grid = self._grid()
        if grid is GridState.OFF:
            return Rejection.OFF_GRID, ""
        if grid is GridState.UNKNOWN:
            return Rejection.GRID_UNKNOWN, ""
        if txn is None or self._lock.active is not txn:
            return Rejection.NO_TRANSACTION, ""
        domain = request.entity_id.split(".", 1)[0]
        if domain not in WRITE_DOMAINS:
            return Rejection.WRONG_DOMAIN, domain
        if not self._allowed(request.entity_id):
            return Rejection.NOT_MAPPED, ""
        snapshot = self._lookup(request.entity_id)
        if snapshot is None or snapshot.state in UNAVAILABLE_STATES:
            return Rejection.ENTITY_UNAVAILABLE, ""
        problem = check_value(domain, request.value, snapshot)
        if problem is not None:
            return problem
        self._roll_day()
        if self._sent_today >= self._daily_limit:
            return Rejection.DAILY_LIMIT, str(self._daily_limit)
        return None

    def _emit(
        self, request: WriteRequest, txn: Transaction | None, outcome: str, detail: str
    ) -> None:
        if self._on_event is not None:
            event = GuardEvent(self._now(), txn.id if txn else None, request, outcome, detail)
            self._on_event(event)

    async def async_write(self, request: WriteRequest, txn: Transaction | None) -> None:
        """Write through the sink or raise ``GuardRejected``. Never retries."""
        problem = self._check(request, txn)
        if problem is not None:
            reason, detail = problem
            self._emit(request, txn, reason.value, detail)
            raise GuardRejected(reason, request, detail)
        self._sent_today += 1
        try:
            await self._sink.async_write(request)
        except GuardRejected as err:
            self._emit(request, txn, err.reason.value, err.detail)
            raise
        except Exception as err:
            self._emit(request, txn, Rejection.SINK_ERROR.value, repr(err))
            raise GuardRejected(Rejection.SINK_ERROR, request, repr(err)) from err
        self._emit(request, txn, "sent", "")
