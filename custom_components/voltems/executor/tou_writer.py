"""Transactional ToU write: diff -> order -> write -> readback -> rollback (03).

1. Preconditions: no other transaction, complete 6/6 readback, no slot with Sell on (D-158).
2. Diff against the physical program: only differing fields are written.
3. Start times first (in ``write_order``), then SOC, power and charge, slot by slot.
4. Every write goes through the guard and is confirmed by readback with a timeout. On a
   ``select`` start time (Sunsynk add-on) a time is only written once the add-on offers it (its
   window was republished); when the window never comes the field is not written at all
   (``time_window_stale``, D-128). A ``time`` entity (ha-solarman, ESPHome) takes any time, but
   the same order keeps the starts in cyclic order after every single write (D-158).
5. A field written earlier may show its old value again while the next start time waits for
   its window: the add-on echoes a command before the inverter took it (D-169). It is written
   once more; when it reverts again the transaction ends with ``write_reverted``.
6. Any refusal or timeout rolls back the fields written in this transaction, newest first.

In E4a this runs only against the simulator (D-058).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol

from ..adapter.codec import CodecError, source_text
from ..adapter.mapping import EntitySnapshot
from ..adapter.tou import ToUEntities, read_program, sell_active
from ..planner.model import ToUProgram, parse_hmm
from .guard import (
    Guard,
    GuardRejected,
    Rejection,
    Transaction,
    TransactionBusy,
    TransactionLock,
    WriteRequest,
)
from .write_order import WriteOrderError, plan_time_writes

DEFAULT_READBACK_TIMEOUT: Final = 30.0
# The add-on did not offer the start time in time: its window was not republished (D-128).
TIME_WINDOW_STALE: Final = "time_window_stale"
# The inverter did not keep a confirmed value, also after one more write (D-169).
WRITE_REVERTED: Final = "write_reverted"
TXN_KIND: Final = "tou"
# The day's writes leave no room for this transaction and its rollback.
DAILY_LIMIT: Final = Rejection.DAILY_LIMIT.value
# A slot sells the battery (newer firmware's Sell bit, D-158): VoltEMS never writes around it.
SELL_ACTIVE: Final = "tou_sell_active"


class InverterIO(Protocol):
    """Read access to the inverter entities plus waiting for a state."""

    def read(self, entity_id: str) -> EntitySnapshot | None:
        """Return the current snapshot of an entity."""

    async def async_wait_for(
        self, entity_id: str, predicate: Callable[[EntitySnapshot | None], bool]
    ) -> None:
        """Return once ``predicate`` holds for the entity (callers bound it with a timeout)."""


class TxnStatus(StrEnum):
    """Outcome of a transaction."""

    COMMITTED = "committed"
    NOTHING_TO_DO = "nothing_to_do"
    REJECTED = "rejected"  # refused before any write
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"  # rollback incomplete: inverter state is mixed (escalate)


@dataclass(frozen=True, slots=True)
class FieldWrite:
    """One planned field change; ``kind`` decides how it is written and confirmed."""

    field: str
    entity_id: str
    kind: str  # "time" | "number" | "select" | "switch"
    before: int | str | bool
    after: int | str | bool


@dataclass(frozen=True, slots=True)
class TxnResult:
    """What happened, for the audit log and the UI."""

    status: TxnStatus
    reason: str | None = None
    written: tuple[FieldWrite, ...] = ()
    rolled_back: tuple[FieldWrite, ...] = ()
    retried: tuple[FieldWrite, ...] = ()  # reverted by the inverter and written once more


def plan_field_writes(
    current: ToUProgram, target: ToUProgram, entities: ToUEntities
) -> list[FieldWrite]:
    """All writes taking ``current`` to ``target``, in a valid order (times first)."""
    if len(current.slots) != len(target.slots) or len(target.slots) != len(entities.slots):
        msg = "program sizes differ"
        raise WriteOrderError(msg)
    # `before` of a time write is the slot's start just before that write (a slot may move
    # twice when a detour is needed), so a newest-first rollback replays valid windows.
    times = list(current.times)
    ordered: list[FieldWrite] = []
    for w in plan_time_writes(current.times, target.times):
        entity = entities.slots[w.slot].time
        ordered.append(
            FieldWrite(f"prog{w.slot + 1}_time", entity, "time", times[w.slot], w.minute)
        )
        times[w.slot] = w.minute
    for index, (now, want, ents) in enumerate(
        zip(current.slots, target.slots, entities.slots, strict=True), start=1
    ):
        if now.soc != want.soc:
            ordered.append(
                FieldWrite(f"prog{index}_capacity", ents.capacity, "number", now.soc, want.soc)
            )
        if now.power_w != want.power_w:
            ordered.append(
                FieldWrite(f"prog{index}_power", ents.power, "number", now.power_w, want.power_w)
            )
        if now.charge != want.charge:
            try:
                before, after = (
                    entities.charge_option(now.charge),
                    entities.charge_option(want.charge),
                )
            except CodecError as err:
                # The source cannot hold the value (a switch knows only grid or none).
                raise ValueNotWritable(str(err)) from err
            ordered.append(
                FieldWrite(
                    f"prog{index}_charge", ents.charge, entities.charge_domain, before, after
                )
            )
    return ordered


class ValueNotWritable(WriteOrderError):
    """A target value has no form in the source entity (fail-closed, D-158)."""


def _time_option(snapshot: EntitySnapshot | None, minute: int) -> str | None:
    """Find the add-on's own spelling of ``minute`` among the offered options."""
    if snapshot is None:
        return None
    options = snapshot.attributes.get("options")
    if not isinstance(options, list):
        return None
    return next((o for o in options if isinstance(o, str) and parse_hmm(o) == minute), None)


def _matches(kind: str, value: int | str | bool) -> Callable[[EntitySnapshot | None], bool]:
    def check(snapshot: EntitySnapshot | None) -> bool:
        if snapshot is None:
            return False
        if kind == "time":
            return parse_hmm(snapshot.state) == value
        if kind == "number":
            try:
                return abs(float(snapshot.state) - float(value)) < 1e-6
            except ValueError:
                return False
        if isinstance(value, bool):
            return snapshot.state == source_text(value)
        return snapshot.state == value

    return check


class ToUWriter:
    """Runs ToU transactions through the guard."""

    def __init__(
        self,
        *,
        guard: Guard,
        lock: TransactionLock,
        io: InverterIO,
        entities: ToUEntities,
        readback_timeout: float = DEFAULT_READBACK_TIMEOUT,
    ) -> None:
        self._guard = guard
        self._lock = lock
        self._io = io
        self._entities = entities
        self._timeout = readback_timeout

    async def _wait(
        self, entity_id: str, predicate: Callable[[EntitySnapshot | None], bool]
    ) -> bool:
        try:
            async with asyncio.timeout(self._timeout):
                await self._io.async_wait_for(entity_id, predicate)
        except TimeoutError:
            return False
        return True

    def _reverted(self, done: Sequence[FieldWrite]) -> FieldWrite | None:
        """Return a confirmed write whose entity shows its previous value again, if any."""
        latest = {w.entity_id: w for w in done}  # a slot may move twice: its last write counts
        return next(
            (w for w in latest.values() if _matches(w.kind, w.before)(self._io.read(w.entity_id))),
            None,
        )

    async def _window_option(
        self, write: FieldWrite, minute: int, done: Sequence[FieldWrite]
    ) -> str:
        """Wait until the add-on offers ``minute`` for the slot; returns its spelling.

        The add-on republishes a slot's window after each neighbour write. When a field in
        ``done`` reverts, the window depending on it never comes, so the wait ends at once.
        """
        waits = [
            self._io.async_wait_for(write.entity_id, lambda s: _time_option(s, minute) is not None),
            *(
                self._io.async_wait_for(w.entity_id, _matches(w.kind, w.before))
                for w in {w.entity_id: w for w in done}.values()
            ),
        ]
        tasks = [asyncio.ensure_future(wait) for wait in waits]
        try:
            await asyncio.wait(tasks, timeout=self._timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        reverted = self._reverted(done)
        if reverted is not None:
            raise WriteReverted(reverted)
        option = _time_option(self._io.read(write.entity_id), minute)
        if option is None:
            # The add-on did not republish the window (D-128): writing would only be
            # refused as "not an option", so stop here with the real cause.
            raise WindowNotOffered(write, minute)
        return option

    async def _apply(
        self,
        write: FieldWrite,
        value: int | str | bool,
        txn: Transaction,
        done: Sequence[FieldWrite] = (),
    ) -> None:
        """Write one field and wait for readback; raises on refusal or timeout.

        ``done``: the fields already written, watched while a start time waits for its window.
        """
        source: float | str | bool
        if write.kind == "time" and self._entities.time_domain == "time":
            source = self._entities.time_value(int(value))
        elif write.kind == "time":
            source = await self._window_option(write, int(value), done)
        elif write.kind == "number":
            source = float(value)
        elif isinstance(value, bool):
            source = value
        else:
            source = str(value)
        await self._guard.async_write(WriteRequest(write.field, write.entity_id, source), txn)
        if not await self._wait(write.entity_id, _matches(write.kind, value)):
            raise ReadbackTimeout(write)

    async def _rollback(self, done: Sequence[FieldWrite], txn: Transaction) -> list[FieldWrite]:
        """Restore ``done`` newest first; returns what could not be restored."""
        failed: list[FieldWrite] = []
        for write in reversed(done):
            if _matches(write.kind, write.before)(self._io.read(write.entity_id)):
                continue
            try:
                await self._apply(write, write.before, txn)
            except GuardRejected, ReadbackTimeout, WindowNotOffered:
                failed.append(write)
        return failed

    async def async_write(self, target: ToUProgram) -> TxnResult:
        """Bring the physical program to ``target`` in one transaction."""
        try:
            txn = self._lock.begin(TXN_KIND)
        except TransactionBusy:
            return TxnResult(TxnStatus.REJECTED, "busy")
        try:
            return await self._run(target, txn)
        finally:
            self._lock.end(txn)

    def _plan(self, target: ToUProgram) -> list[FieldWrite] | TxnResult:
        """Return the writes to make, or why there are none (nothing written yet)."""
        current = read_program(self._io.read, self._entities)
        if current is None:
            return TxnResult(TxnStatus.REJECTED, "readback_incomplete")
        selling = sell_active(self._io.read, self._entities)
        if selling is None:
            return TxnResult(TxnStatus.REJECTED, "readback_incomplete")
        if selling:
            return TxnResult(TxnStatus.REJECTED, SELL_ACTIVE)
        try:
            plan = plan_field_writes(current, target, self._entities)
        except ValueNotWritable:
            return TxnResult(TxnStatus.REJECTED, Rejection.NOT_AN_OPTION.value)
        except WriteOrderError:
            return TxnResult(TxnStatus.REJECTED, "write_order")
        if not plan:
            return TxnResult(TxnStatus.NOTHING_TO_DO)
        if not self._guard.has_budget(len(plan)):
            return TxnResult(TxnStatus.REJECTED, DAILY_LIMIT)
        return plan

    async def _apply_or_retry(
        self,
        write: FieldWrite,
        done: Sequence[FieldWrite],
        retried: list[FieldWrite],
        spare: int,
        txn: Transaction,
    ) -> None:
        """Write one planned field; a field in ``done`` that reverted is first written again.

        Once per field and only while the daily limit has room for it besides ``spare`` (the
        rest of the plan and a full rollback). Otherwise ``WriteReverted`` ends the transaction.
        """
        while True:
            try:
                await self._apply(write, write.after, txn, done)
            except WriteReverted as err:
                again = err.write
                if again in retried or not self._guard.has_room(1 + spare):
                    raise
                retried.append(again)
                try:
                    await self._apply(again, again.after, txn)
                except GuardRejected as refused:
                    raise WriteReverted(again, refused.reason.value) from refused
                except (ReadbackTimeout, WindowNotOffered) as failed:
                    raise WriteReverted(again) from failed
            else:
                return

    async def _run(self, target: ToUProgram, txn: Transaction) -> TxnResult:
        plan = self._plan(target)
        if isinstance(plan, TxnResult):
            return plan
        done: list[FieldWrite] = []
        retried: list[FieldWrite] = []
        for index, write in enumerate(plan):
            spare = len(plan) - index + len(plan)
            try:
                await self._apply_or_retry(write, done, retried, spare, txn)
            except GuardRejected as err:
                reason = err.reason.value
                if err.maybe_written:
                    done.append(write)  # the service was called: it may have landed
            except WindowNotOffered:
                reason = TIME_WINDOW_STALE
            except WriteReverted as err:
                reason = err.reason  # the field is already in ``done``
            except ReadbackTimeout:
                # The value may still land later: roll it back too.
                done.append(write)
                reason = "readback_timeout"
            else:
                done.append(write)
                continue
            if not done:
                return TxnResult(TxnStatus.REJECTED, reason)
            failed = await self._rollback(done, txn)
            status = TxnStatus.FAILED if failed else TxnStatus.ROLLED_BACK
            restored = tuple(w for w in done if w not in failed)
            return TxnResult(status, reason, tuple(done), restored, tuple(retried))
        return TxnResult(TxnStatus.COMMITTED, None, tuple(done), retried=tuple(retried))


class ReadbackTimeout(Exception):
    """The inverter did not confirm a written value in time."""

    def __init__(self, write: FieldWrite) -> None:
        super().__init__(f"{write.entity_id} != {write.after!r}")
        self.write = write


class WriteReverted(Exception):
    """A confirmed field shows its previous value again: the inverter did not keep it (D-169).

    ``reason`` ends the transaction: a refusal of the second write is reported as itself.
    """

    def __init__(self, write: FieldWrite, reason: str = WRITE_REVERTED) -> None:
        super().__init__(f"{write.entity_id} back to {write.before!r}")
        self.write = write
        self.reason = reason


class WindowNotOffered(Exception):
    """The add-on never offered a start time: its window was not republished (D-128)."""

    def __init__(self, write: FieldWrite, minute: int) -> None:
        super().__init__(f"{write.entity_id}: {minute} not offered")
        self.write = write
