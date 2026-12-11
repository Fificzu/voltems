"""External change episodes and the sync report."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.voltems.executor.reconcile import (
    ChangeTracker,
    RepairDecision,
    RepairOutcome,
    RepairPolicy,
    SyncStatus,
    compare,
    episode_summary,
)
from custom_components.voltems.planner.model import SlotCharge, ToUProgram, ToUSlot

T0 = datetime(2026, 11, 1, 0, 37, 54, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def test_first_value_is_the_baseline_and_none_is_ignored() -> None:
    tracker = ChangeTracker()
    assert tracker.observe(at(0), "solar_export", False) is None
    assert tracker.observe(at(1), "solar_export", None) is None  # HA restart
    assert tracker.observe(at(50), "solar_export", False) is None
    assert tracker.open_episode is None


def test_fight_over_a_switch_is_one_episode_with_no_net_change() -> None:
    # 1.11.2026: an automation turned export on, a controller turned it off 14 s later (D-059).
    tracker = ChangeTracker()
    tracker.observe(at(0), "solar_export", False)
    assert tracker.observe(at(0), "solar_export", True) is None
    assert tracker.observe(at(14), "solar_export", False) is None
    episode = tracker.open_episode
    assert episode is not None
    assert episode.transitions == 2
    assert episode.net_changes == {}
    assert tracker.flush(at(14 + 119)) is None
    closed = tracker.flush(at(14 + 120))
    assert closed is episode
    assert tracker.open_episode is None


def test_a_change_after_the_gap_closes_the_previous_episode() -> None:
    tracker = ChangeTracker()
    tracker.observe(at(0), "prog2_time", "6:00")
    tracker.observe(at(0), "prog3_time", "9:00")
    tracker.observe(at(1), "prog2_time", "1:00")
    tracker.observe(at(2), "prog3_time", "6:00")
    closed = tracker.observe(at(500), "prog2_time", "6:00")
    assert closed is not None
    summary = episode_summary(closed)
    assert summary["transitions"] == 2
    assert summary["changes"]["prog2_time"] == {"before": "6:00", "after": "1:00", "transitions": 1}
    assert set(closed.net_changes) == {"prog2_time", "prog3_time"}
    assert tracker.open_episode is not None
    assert tracker.open_episode.start == at(500)


def program(*socs: int) -> ToUProgram:
    return ToUProgram(
        tuple(ToUSlot(i * 240, soc, 8000, SlotCharge.NONE) for i, soc in enumerate(socs))
    )


def test_compare() -> None:
    actual = program(100, 20, 20, 20, 20, 100)
    assert compare(None, None).status is SyncStatus.UNREADABLE
    assert compare(actual, None).in_sync is None
    assert compare(None, actual).status is SyncStatus.NO_EXPECTED
    assert compare(actual, actual).in_sync is True
    report = compare(program(100, 20, 30, 20, 20, 100), actual)
    assert report.in_sync is False
    assert report.differences == ((3, "capacity"),)


# ── repair policy (D-097) ──────────────────────────────────────────────


def test_repair_is_paced_and_escalates_on_a_tug_of_war() -> None:
    policy = RepairPolicy()
    t0 = datetime(2026, 11, 9, 12)
    out = SyncStatus.OUT_OF_SYNC
    assert policy.decide(t0, out, control_on=False) is RepairDecision.NONE
    assert policy.decide(t0, SyncStatus.UNREADABLE, control_on=True) is RepairDecision.NONE
    assert policy.decide(t0, SyncStatus.IN_SYNC, control_on=True) is RepairDecision.NONE
    assert policy.decide(t0, out, control_on=True) is RepairDecision.REPAIR
    assert policy.record(t0, RepairOutcome.DONE) is False
    # Someone undid it: wait 5 minutes before the next attempt.
    assert policy.decide(t0 + timedelta(minutes=2), out, control_on=True) is RepairDecision.WAIT
    t1 = t0 + timedelta(minutes=5)
    assert policy.decide(t1, out, control_on=True) is RepairDecision.REPAIR
    assert policy.record(t1, RepairOutcome.DONE) is False
    t2 = t1 + timedelta(minutes=5)
    assert policy.decide(t2, out, control_on=True) is RepairDecision.REPAIR
    assert policy.record(t2, RepairOutcome.REFUSED) is True  # 3rd in an hour: escalate once
    assert policy.decide(t2 + timedelta(hours=2), out, control_on=True) is RepairDecision.PAUSED
    policy.resume()
    assert policy.decide(t2 + timedelta(hours=2), out, control_on=True) is RepairDecision.REPAIR


def test_mixed_state_escalates_at_once_and_old_attempts_expire() -> None:
    policy = RepairPolicy()
    t0 = datetime(2026, 11, 9, 12)
    policy.record(t0, RepairOutcome.DONE)
    policy.record(t0 + timedelta(minutes=5), RepairOutcome.DONE)
    later = t0 + timedelta(hours=2)  # both attempts out of the 1 h window
    assert policy.decide(later, SyncStatus.OUT_OF_SYNC, control_on=True) is RepairDecision.REPAIR
    assert policy.record(later, RepairOutcome.DONE) is False
    assert policy.record(later + timedelta(minutes=5), RepairOutcome.MIXED) is True
    assert policy.paused
