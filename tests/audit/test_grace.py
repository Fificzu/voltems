"""Grace period before a lasting problem is reported (D-076)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.voltems.audit.grace import ISSUE_GRACE, IssueGrace

T0 = datetime(2026, 11, 6, 12, 7, tzinfo=UTC)


def test_short_problem_after_a_restart_is_never_reported() -> None:
    grace = IssueGrace()
    assert grace.observe("no_consumption", T0) is None
    assert grace.remaining(T0) == ISSUE_GRACE
    assert grace.observe("no_consumption", T0 + timedelta(minutes=9)) is None
    assert grace.observe(None, T0 + timedelta(minutes=9, seconds=30)) is None
    assert grace.remaining(T0 + timedelta(minutes=10)) is None
    # A new problem starts a new grace period.
    assert grace.observe("no_prices", T0 + timedelta(minutes=15)) is None


def test_lasting_problem_is_reported_once() -> None:
    grace = IssueGrace()
    grace.observe("no_consumption", T0)
    assert grace.observe("no_consumption", T0 + ISSUE_GRACE) == "no_consumption"
    assert grace.remaining(T0 + ISSUE_GRACE) is None
    assert grace.observe("no_consumption", T0 + timedelta(hours=2)) is None


def test_cause_changing_within_the_grace_reports_the_current_one() -> None:
    grace = IssueGrace()
    grace.observe("no_consumption", T0)
    assert grace.observe("no_prices", T0 + timedelta(minutes=5)) is None
    assert grace.observe("no_prices", T0 + timedelta(minutes=10)) == "no_prices"


def test_new_cause_after_a_report_is_reported_at_once() -> None:
    grace = IssueGrace()
    grace.observe("no_prices", T0)
    grace.observe("no_prices", T0 + ISSUE_GRACE)
    assert grace.observe("cannot_fit", T0 + timedelta(minutes=11)) == "cannot_fit"


def test_recovery_resets_the_report() -> None:
    grace = IssueGrace()
    grace.observe("no_prices", T0)
    grace.observe("no_prices", T0 + ISSUE_GRACE)
    grace.observe(None, T0 + timedelta(minutes=20))
    assert grace.observe("no_prices", T0 + timedelta(minutes=21)) is None
    assert grace.observe("no_prices", T0 + timedelta(minutes=31)) == "no_prices"
