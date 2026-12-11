"""Grace period before a lasting problem is logged and notified (D-076).

Right after a restart or an entry reload the services load their data for a few minutes
(consumption history, prices, inverter states). A problem seen in that window is usually gone a
moment later, so it is reported only when it lasts at least ``ISSUE_GRACE``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

ISSUE_GRACE: Final = timedelta(minutes=10)


@dataclass(slots=True)
class IssueGrace:
    """Tracks one ongoing problem (identified by a code) and decides when to report it.

    The grace period starts when a problem appears and ends when none is observed. Once the
    problem was reported, a different code is reported at once and the same code never again.
    """

    grace: timedelta = ISSUE_GRACE
    since: datetime | None = None
    reported: str | None = None

    def observe(self, code: str | None, now: datetime) -> str | None:
        """Record the current problem (None = all fine); return the code to report now."""
        if code is None:
            self.since, self.reported = None, None
            return None
        if self.since is None:
            self.since = now
        if self.reported is None and now - self.since < self.grace:
            return None
        if code == self.reported:
            return None
        self.reported = code
        return code

    def remaining(self, now: datetime) -> timedelta | None:
        """Time left until a pending (not yet reported) problem is due, else None."""
        if self.since is None or self.reported is not None:
            return None
        return max(timedelta(0), self.since + self.grace - now)
