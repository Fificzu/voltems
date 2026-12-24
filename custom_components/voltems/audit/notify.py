"""Push notifications (07, D-071, D-074).

The target is chosen by the user among the ``notify.*`` services (nothing is hard-coded), each
category can be switched off, and noisy categories are throttled. Notifications are driven by
audit events, so whatever is notified is also in the log. Tapping one opens the panel log.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import logging
import re
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import OPT_NOTIFY
from ..i18n import CATEGORY, async_lookup, async_t
from ..stats.model import Period
from .grace import ISSUE_GRACE
from .model import AuditEvent, EventType, Severity

if TYPE_CHECKING:
    from ..coordinator import VoltemsRuntimeData

_LOGGER = logging.getLogger(__name__)

CATEGORIES: Final = (
    "errors",
    "plan_change",
    "control_change",
    "stale_data",
    "write_limit",
    "battery_care",
    "daily_summary",
)
THROTTLE: Final = {"plan_change": timedelta(hours=1), "stale_data": timedelta(hours=1)}
# The same error again (same event, kind and reason) within this time is not sent again: an
# unreadable field failed every hourly globals run, 24 notifications a day (20.12 review).
# Another error goes out at once.
ERROR_REPEAT: Final = timedelta(hours=6)
_REASON_CODE: Final = re.compile(r"[^a-z0-9]+")
# Transactions VoltEMS runs on its own (hourly globals, repairs): a refusal leaves the inverter
# unchanged without anyone watching, so it is notified; a send from the panel shows its result.
AUTOMATIC_TXN_KINDS: Final = frozenset({"runtime", "tou_repair", "auto_tou"})
PLAN_CHANGE_REASONS: Final = frozenset(
    {"better", "soc_drift", "grid_sale", "reserve_short", "storm_reserve", "full_charge"}
)
STALE_GRACE: Final = ISSUE_GRACE  # restarts make data unavailable for minutes
DEFAULT_SUMMARY_HOUR: Final = 8
LOG_PATH: Final = "/voltems/log"
# notify services that are not a device the user would pick.
NOT_TARGETS: Final = frozenset({"notify", "send_message", "persistent_notification"})
_SERVICE: Final = re.compile(r"^[a-z0-9_]+$")
SNAPSHOT_KEY: Final = "voltems.daily"  # removed in D-082, deleted on load
MINUS: Final = "\u2212"


@dataclass(frozen=True, slots=True)
class NotifySettings:
    """``entry.options[OPT_NOTIFY]``; no target until the user picks one."""

    target: str | None = None
    persistent: bool = False
    events: Mapping[str, bool] = field(default_factory=lambda: dict.fromkeys(CATEGORIES, True))
    summary_hour: int = DEFAULT_SUMMARY_HOUR

    def enabled(self, category: str) -> bool:
        """Whether a category is switched on and has somewhere to go."""
        return bool(self.events.get(category, True)) and (
            self.target is not None or self.persistent
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialise."""
        return {
            "target": self.target,
            "persistent": self.persistent,
            "events": {c: bool(self.events.get(c, True)) for c in CATEGORIES},
            "summary_hour": self.summary_hour,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> NotifySettings:
        """Deserialise and validate (raises on nonsense)."""
        if not raw:
            return cls()
        target = raw.get("target")
        if target is not None and not _SERVICE.match(str(target)):
            msg = f"invalid notify service: {target}"
            raise ValueError(msg)
        hour = int(raw.get("summary_hour", DEFAULT_SUMMARY_HOUR))
        if not 0 <= hour <= 23:
            msg = f"invalid summary hour: {hour}"
            raise ValueError(msg)
        events = raw.get("events") or {}
        unknown = set(events) - set(CATEGORIES)
        if unknown:
            msg = f"unknown categories: {sorted(unknown)}"
            raise ValueError(msg)
        return cls(
            target=str(target) if target is not None else None,
            persistent=bool(raw.get("persistent", False)),
            events={c: bool(events.get(c, True)) for c in CATEGORIES},
            summary_hour=hour,
        )


def _pl(value: float, digits: int) -> str:
    """Format with a decimal comma and a real minus sign, as in the panel."""
    return f"{value:.{digits}f}".replace(".", ",").replace("-", MINUS)


def classify(event: AuditEvent) -> str | None:
    """Notification category of an audit event (None = not notified)."""
    if event.type is EventType.ERROR or (
        event.type is EventType.TXN and event.key in {"txn_rolled_back", "txn_failed"}
    ):
        return "errors"
    if (
        event.type is EventType.TXN
        and event.key == "txn_rejected"
        and event.params.get("kind") in AUTOMATIC_TXN_KINDS
    ):
        return "errors"
    # Only changes the user did not cause: not the first plan nor a settings change (D-077).
    if event.type is EventType.PLAN and event.params.get("reason") in PLAN_CHANGE_REASONS:
        return "plan_change"
    if event.type is EventType.CONTROL_CHANGE:
        # Control coming back after a restart or reload is no news (D-114).
        return None if event.key == "control_restored" else "control_change"
    if event.type is EventType.DATA_ISSUE and event.severity is not Severity.INFO:
        return "stale_data"
    if event.type is EventType.WRITE and event.key == "write_limit":
        return "write_limit"
    if event.key == "full_charge_overdue":
        return "battery_care"  # D-168
    return None


def available_targets(services: Mapping[str, Any]) -> list[str]:
    """List the selectable ``notify.*`` services (devices, TVs, ...)."""
    return sorted(name for name in services if name not in NOT_TARGETS)


class Notifier:
    """Turns audit events into notifications; sends the daily summary."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._last_sent: dict[str, datetime] = {}
        self._errors_sent: dict[str, datetime] = {}
        self._stale_since: datetime | None = None
        self._stale_reported = False

    @property
    def settings(self) -> NotifySettings:
        """Current settings (invalid stored settings disable notifications)."""
        try:
            return NotifySettings.from_dict(self.entry.options.get(OPT_NOTIFY))
        except TypeError, ValueError:
            return NotifySettings(events=dict.fromkeys(CATEGORIES, False))

    @property
    def runtime(self) -> VoltemsRuntimeData:
        """Runtime objects of the entry."""
        runtime: VoltemsRuntimeData = self.entry.runtime_data
        return runtime

    async def async_load(self) -> None:
        """Remove the old daily snapshot store (D-082: the summary reads the statistics)."""
        await Store[dict[str, Any]](self.hass, 1, SNAPSHOT_KEY).async_remove()

    @callback
    def async_start(self) -> None:
        """Listen to the log, the data status and the clock."""
        runtime = self.runtime
        self.entry.async_on_unload(runtime.audit.async_add_listener(self._on_event))
        self.entry.async_on_unload(runtime.coordinator.async_add_listener(self._on_data))
        self.entry.async_on_unload(
            async_track_time_change(self.hass, self._on_hour, minute=0, second=5)
        )
        # The coordinator only notifies on change: lasting bad data is checked every minute.
        self.entry.async_on_unload(
            async_track_time_interval(self.hass, self._data_tick, timedelta(minutes=1))
        )

    # ── events ─────────────────────────────────────────────────────────

    @callback
    def _on_event(self, event: AuditEvent) -> None:
        category = classify(event)
        if category is None or not self.settings.enabled(category):
            return
        now = dt_util.utcnow()
        throttle = THROTTLE.get(category)
        last = self._last_sent.get(category)
        if throttle is not None and last is not None and now - last < throttle:
            return
        if category == "errors":
            key = f"{event.key}|{event.params.get('kind', '')}|{event.params.get('reason', '')}"
            repeated = self._errors_sent.get(key)
            if repeated is not None and now - repeated < ERROR_REPEAT:
                return
            self._errors_sent = {
                k: t for k, t in self._errors_sent.items() if now - t < ERROR_REPEAT
            }
            self._errors_sent[key] = now
        self._last_sent[category] = now
        self.hass.async_create_task(self._async_send_event(category, event))

    async def _async_send_event(self, category: str, event: AuditEvent) -> None:
        params = {k: v for k, v in event.params.items() if v is not None}
        if "reason" in params:
            params["reason"] = await self._reason_text(str(params["reason"]))
        title = await async_t(self.hass, f"notify_title_{category}")
        body = await async_t(self.hass, f"notify_{event.key}", **params)
        await self.async_send(category, title, body)

    async def _reason_text(self, reason: str) -> str:
        """Put a technical reason in words (20.12 review: raw codes in Polish messages).

        ``"code"`` or ``"code: detail"`` (e.g. ``field unreadable: solar_export``): the code is
        translated, the detail (a field) kept in brackets; unknown codes stay as they are.
        """
        code, _, detail = reason.partition(":")
        slug = _REASON_CODE.sub("_", code.strip().lower()).strip("_")
        text = await async_lookup(self.hass, CATEGORY, f"notify_reason_{slug}") if slug else None
        if text is None:
            return reason
        return f"{text} ({detail.strip()})" if detail.strip() else text

    @callback
    def _data_tick(self, _now: datetime) -> None:
        self._on_data()

    @callback
    def _on_data(self) -> None:
        """Report inverter data that stays bad past the restart grace period."""
        data = self.runtime.coordinator.data
        now = dt_util.utcnow()
        if data.status.value == "ok":
            if self._stale_reported:
                self.runtime.audit.async_add(
                    AuditEvent(now, EventType.DATA_ISSUE, Severity.INFO, "inverter_data_ok")
                )
            self._stale_since, self._stale_reported = None, False
            return
        if self._stale_since is None:
            self._stale_since = now
        if not self._stale_reported and now - self._stale_since >= STALE_GRACE:
            self._stale_reported = True
            self.runtime.audit.async_add(
                AuditEvent(
                    now,
                    EventType.DATA_ISSUE,
                    Severity.WARNING,
                    "inverter_data_stale",
                    {"status": data.status.value},
                )
            )

    # ── daily summary ──────────────────────────────────────────────────

    @callback
    def _on_hour(self, now: datetime) -> None:
        settings = self.settings
        if dt_util.as_local(now).hour == settings.summary_hour and settings.enabled(
            "daily_summary"
        ):
            self.hass.async_create_task(self.async_send_summary())

    async def async_send_summary(self, day: date | None = None) -> bool:
        """Send the summary of a settled day (default yesterday); False when it has no data.

        The day comes from the statistics (D-079): hours settled with frozen prices, so it is
        exact and survives restarts. The old "today so far" snapshot was overwritten after
        midnight and the summary was never sent (D-082).
        """
        day = day or dt_util.now().date() - timedelta(days=1)
        totals = (await self.runtime.stats.async_summary(Period.DAY, day)).totals
        if totals.hours == 0:
            return False
        accuracy = self.runtime.forecast.accuracy()
        params: dict[str, object] = {
            "sold": _pl(totals.sold_pln, 2),
            "bought": _pl(totals.bought_pln, 2),
            "balance": ("+" if totals.balance_pln > 0 else "") + _pl(totals.balance_pln, 2),
            "sold_kwh": _pl(totals.sold_kwh, 1),
            "bought_kwh": _pl(totals.bought_kwh, 1),
            "pv": _pl(totals.pv_kwh, 1),
            "accuracy": "—" if accuracy is None else f"{accuracy * 100:.0f}",
        }
        title = await async_t(self.hass, "notify_title_daily_summary")
        body = await async_t(self.hass, "notify_daily_summary", **params)
        if totals.missing:
            note = await async_t(self.hass, "notify_daily_summary_incomplete", hours=totals.missing)
            body = f"{body} {note}"
        await self.async_send("daily_summary", title, body)
        return True

    # ── sending ────────────────────────────────────────────────────────

    async def async_send(self, category: str, title: str, message: str) -> None:
        """Send to the chosen device and/or as a persistent notification; never raises."""
        settings = self.settings
        if settings.target is not None:
            try:
                await self.hass.services.async_call(
                    "notify",
                    settings.target,
                    {
                        "title": title,
                        "message": message,
                        "data": {"clickAction": LOG_PATH, "url": LOG_PATH, "tag": category},
                    },
                    blocking=False,
                )
            except Exception:
                _LOGGER.warning("VoltEMS notification to notify.%s failed", settings.target)
        if settings.persistent:
            persistent_notification.async_create(
                self.hass, message, title=title, notification_id=f"voltems_{category}"
            )

    async def async_send_test(self) -> None:
        """Test message from the panel."""
        title = await async_t(self.hass, "notify_title_test")
        body = await async_t(self.hass, "notify_test")
        await self.async_send("test", title, body)
