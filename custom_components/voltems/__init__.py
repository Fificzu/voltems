"""VoltEMS: energy management for Deye inverters."""

from __future__ import annotations

import logging
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .adapter.mapping import InverterMapping, add_missing_fields
from .adapter.preset import load_preset
from .audit.backup import BackupStore
from .audit.log import AuditLog
from .audit.notify import Notifier
from .auto_service import STORAGE_KEY as PLAN_KEY
from .auto_service import AutoService
from .config_flow import CONFIG_VERSION
from .const import (
    DOMAIN,
    ISSUE_NOT_CONFIGURED,
    ISSUE_TARIFF_MISSING,
    ISSUE_TIME_ZONE,
    OPT_BATTERY,
    OPT_HEATING,
    OPT_INSTALLATION,
    OPT_INVERTER,
    OPT_MODE,
    OPT_SOLCAST,
    OPT_TARIFF,
    PRICE_TZ,
    SIGNAL_UPDATE,
)
from .coordinator import ControlState, VoltemsConfigEntry, VoltemsCoordinator, VoltemsRuntimeData
from .data.forecast_service import ForecastService
from .data.heating import HeatingSettings
from .data.price_service import MoneySources, PriceService, async_get_catalog
from .data.rce_source import RceSource
from .data.rhythm_store import RhythmStore
from .data.solcast_source import SolcastSettings, SolcastSource
from .data.temperature_service import TemperatureService
from .executor.control import STORAGE_KEY as CONTROL_KEY
from .executor.control import ControlService
from .executor.monitor import ToUMonitor
from .executor.snapshot import STORAGE_KEY as SNAPSHOTS_KEY
from .executor.snapshot import SnapshotStore
from .full_charge_service import STORAGE_KEY as FULL_CHARGE_KEY
from .full_charge_service import FullChargeService
from .ha_adapter import map_device
from .panel import async_register_panel, async_unregister_panel
from .plan_history import STORAGE_KEY as PLAN_HISTORY_KEY
from .planner.model import WorkMode
from .planner.schedule_store import STORAGE_KEY as SCHEDULE_KEY
from .planner.schedule_store import ScheduleStore
from .planner.settings import InstallationSettings
from .setup_logic import BatterySettings, installation_set
from .stats.service import StatsService
from .websocket_admin import async_register as async_register_admin_websocket
from .websocket_api import async_register as async_register_websocket
from .websocket_control import async_register as async_register_control_websocket
from .websocket_rhythm import async_register as async_register_rhythm_websocket
from .websocket_schedule import async_register as async_register_schedule_websocket
from .websocket_settings import async_register as async_register_settings_websocket

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

_LOGGER = logging.getLogger(__name__)


def is_configured(entry: ConfigEntry) -> bool:
    """Inverter (HA wizard), battery, tariff and load connection (panel) are set (D-080, D-084).

    Until then only the panel runs and shows its setup screen.
    """
    return (
        load_mapping(entry) is not None
        and OPT_BATTERY in entry.options
        and OPT_TARIFF in entry.options
        and installation_set(entry.options)
    )


def load_mapping(entry: ConfigEntry) -> InverterMapping | None:
    """Return the stored mapping; None when missing or unreadable (treated as unconfigured)."""
    raw = entry.options.get(OPT_INVERTER)
    if not raw:
        return None
    try:
        return InverterMapping.from_dict(raw)
    except KeyError, TypeError, ValueError:
        _LOGGER.warning("Stored VoltEMS mapping is invalid; finish the configuration again")
        return None


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register integration-wide things once per HA run (websocket commands)."""
    async_register_websocket(hass)
    async_register_schedule_websocket(hass)
    async_register_admin_websocket(hass)
    async_register_settings_websocket(hass)
    async_register_control_websocket(hass)
    async_register_rhythm_websocket(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: VoltemsConfigEntry) -> bool:
    """Set up VoltEMS from a config entry."""
    await async_register_panel(hass)
    # Open panels refresh when the entry becomes loaded (or starts unloading); notifying from
    # inside setup would be too early, the entry is not "loaded" yet at that point.
    entry.async_on_unload(
        entry.async_on_state_change(lambda: async_dispatcher_send(hass, SIGNAL_UPDATE))
    )

    _check_time_zone(hass)
    mapping = load_mapping(entry)
    if mapping is not None and is_configured(entry):
        ir.async_delete_issue(hass, DOMAIN, ISSUE_NOT_CONFIGURED)
        coordinator = VoltemsCoordinator(hass, entry, mapping)
        await coordinator.async_config_entry_first_refresh()
        coordinator.async_start()
        integration = await async_get_integration(hass, DOMAIN)
        version = str(integration.version) if integration.version else None
        prices = await _async_start_prices(hass, entry, mapping)
        forecast = await _async_start_forecast(hass, entry, coordinator)
        audit = AuditLog(hass)
        await audit.async_load()
        schedule = ScheduleStore(hass)
        await schedule.async_load()
        # Read-only watch of the physical program (E4a). The expected program is the Manual
        # schedule the user marked as set by hand.
        tou = ToUMonitor(hass, mapping, audit, expected=lambda: schedule.expected_program)
        tou.async_start(entry)
        entry.async_on_unload(schedule.async_add_listener(tou.async_expected_changed))
        auto = AutoService(hass, entry)
        await auto.async_load()
        # Delayed saves would be lost when the entry reloads (options, restore, import).
        entry.async_on_unload(audit.async_flush)
        entry.async_on_unload(schedule.async_flush)
        entry.async_on_unload(auto.history.async_flush)
        notifier = Notifier(hass, entry)
        await notifier.async_load()
        backups = BackupStore(hass)
        await backups.async_load()
        stats = StatsService(hass, mapping, prices)
        await stats.async_load()
        entry.async_on_unload(stats.async_flush)
        snapshots = SnapshotStore(hass)
        await snapshots.async_load()
        control = ControlService(hass, entry)
        restore_control = await control.async_load(mapping)
        entry.runtime_data = VoltemsRuntimeData(
            coordinator=coordinator,
            version=version,
            controls=ControlState(mode=str(entry.options.get(OPT_MODE, "manual"))),
            battery=BatterySettings.from_dict(entry.options[OPT_BATTERY]),
            prices=prices,
            forecast=forecast,
            audit=audit,
            tou=tou,
            schedule=schedule,
            auto=auto,
            notifier=notifier,
            backups=backups,
            stats=stats,
            snapshots=snapshots,
            control=control,
            full_charge=await _async_full_charge(hass, entry),
        )
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        auto.async_start()
        entry.async_on_unload(entry.runtime_data.full_charge.async_start())
        entry.async_on_unload(control.async_start())
        if restore_control:
            # Control was on before the restart (D-027): back on only if still allowed.
            await control.async_enable(restore=True)
            async_dispatcher_send(hass, SIGNAL_UPDATE)  # the switch shows it at once
        notifier.async_start()
        entry.async_on_unload(stats.async_start())
    else:
        # Entry created before the wizard existed (E0). Keep running (panel only) and ask the
        # user to finish the configuration in the options flow.
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_NOT_CONFIGURED,
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_NOT_CONFIGURED,
        )
    return True


async def _async_full_charge(hass: HomeAssistant, entry: VoltemsConfigEntry) -> FullChargeService:
    """Return the full charge history (D-168), saved when the entry unloads."""
    service = FullChargeService(hass, entry)
    await service.async_load()
    entry.async_on_unload(service.async_flush)
    return service


def _check_time_zone(hass: HomeAssistant) -> None:
    """Flag a Home Assistant time zone other than Poland's in Repairs (20.12, Filip).

    Prices, tariff zones and the settlement run on Polish time anyway; the schedule's hours and
    the inverter's programs follow HA's time zone, so they would not line up.
    """
    if hass.config.time_zone == PRICE_TZ.key:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_TIME_ZONE)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_TIME_ZONE,
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_TIME_ZONE,
        translation_placeholders={"time_zone": hass.config.time_zone},
    )


async def _async_start_prices(
    hass: HomeAssistant, entry: VoltemsConfigEntry, mapping: InverterMapping
) -> PriceService:
    """RCE cache + catalog + settings; flags a missing tariff in Repairs (SELL works anyway)."""
    rce = RceSource(hass)
    await rce.async_load()
    imported = mapping.fields.get("grid_import_energy")
    exported = mapping.fields.get("grid_export_energy")
    energy_ids = (imported.entity_id, exported.entity_id) if imported and exported else None

    def _day_totals() -> tuple[float | None, float | None]:
        data = getattr(entry, "runtime_data", None)
        today = data.coordinator.data.today if data is not None else None
        if today is None or today.source == "statistics":
            return None, None  # no independent counter to trim against
        return today.grid_import_kwh, today.grid_export_kwh

    prices = PriceService(
        hass,
        rce,
        await async_get_catalog(hass),
        entry.options,
        money=MoneySources(energy_ids, _day_totals) if energy_ids is not None else None,
    )
    entry.async_on_unload(prices.async_start())
    entry.async_on_unload(
        prices.async_add_listener(lambda: async_dispatcher_send(hass, SIGNAL_UPDATE))
    )
    entry.async_on_unload(
        prices.async_add_money_listener(lambda: async_dispatcher_send(hass, SIGNAL_UPDATE))
    )
    # The tariff is required since D-080; an old issue from before is cleared.
    ir.async_delete_issue(hass, DOMAIN, ISSUE_TARIFF_MISSING)
    return prices


async def _async_start_forecast(
    hass: HomeAssistant, entry: VoltemsConfigEntry, coordinator: VoltemsCoordinator
) -> ForecastService:
    """Solcast (optional) + consumption forecast; PV forecast stays off without Solcast."""
    solcast: SolcastSource | None = None
    raw = entry.options.get(OPT_SOLCAST)
    if raw:
        try:
            settings = SolcastSettings.from_dict(raw)
        except KeyError, TypeError, ValueError:
            _LOGGER.warning("Stored Solcast settings are invalid; configure Solcast again")
        else:
            solcast = SolcastSource(hass, settings) if settings.sites else None
            if solcast is not None:
                await solcast.async_load()

    def _produced_today() -> float | None:
        today = coordinator.data.today
        return today.pv_kwh if today is not None else None

    temperature = TemperatureService(
        hass, HeatingSettings.from_dict(entry.options.get(OPT_HEATING))
    )
    await temperature.async_load()
    rhythm = RhythmStore(hass)
    await rhythm.async_load()
    forecast = ForecastService(
        hass, solcast, coordinator.mapping, _produced_today, temperature=temperature, rhythm=rhythm
    )
    entry.async_on_unload(forecast.async_start())
    entry.async_on_unload(
        forecast.async_add_listener(lambda: async_dispatcher_send(hass, SIGNAL_UPDATE))
    )
    return forecast


# Stores of the control state and of this battery, removed with the entry (D-160).
REMOVED_WITH_ENTRY: Final = (
    CONTROL_KEY,
    SCHEDULE_KEY,
    PLAN_KEY,
    PLAN_HISTORY_KEY,
    SNAPSHOTS_KEY,
    FULL_CHARGE_KEY,
)


async def async_unload_entry(hass: HomeAssistant, entry: VoltemsConfigEntry) -> bool:
    """Unload a config entry."""
    data = getattr(entry, "runtime_data", None)
    if data is not None:
        # A held test write goes back before the guard and its entities go (D-160).
        await data.control.async_unload()
    if is_configured(entry) and not await hass.config_entries.async_unload_platforms(
        entry, PLATFORMS
    ):
        return False
    # A reload (every saved setting) keeps the sidebar entry, or the frontend would leave the
    # open panel for the default dashboard; disabling removes it, deleting does below.
    if entry.disabled_by is not None:
        async_unregister_panel(hass)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clean up the sidebar entry, repairs and the control state when the integration is removed.

    The control state goes with the entry (D-160): added again, VoltEMS starts with control off
    and nothing sent or expected, possibly on another inverter mapping. History (log,
    statistics, settings backups, learned consumption) stays for a new entry.
    """
    async_unregister_panel(hass)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_NOT_CONFIGURED)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_TARIFF_MISSING)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_TIME_ZONE)
    # HA unloads the entry first, which flushes the delayed saves: nothing writes them back.
    for key in REMOVED_WITH_ENTRY:
        await Store[dict[str, Any]](hass, 1, key).async_remove()


async def _with_new_preset_fields(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Options with the fields the preset gained added; user corrections stay as they are."""
    options = dict(entry.options)
    mapping = load_mapping(entry)
    if mapping is not None and mapping.device_id is not None:
        preset = await hass.async_add_executor_job(load_preset, mapping.preset_id)
        if not preset.is_custom:
            fresh = map_device(hass, preset, mapping.device_id)
            options[OPT_INVERTER] = add_missing_fields(mapping, fresh).to_dict()
    return options


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate old entries.

    v1 (E0): no options; kept as is, ``is_configured`` stays False until the wizard is finished.
    v2 -> v3: the preset gained the daily counters (D-035); add new preset fields to the stored
    mapping without touching existing (possibly user-corrected) ones.
    v3 -> v4: installation settings (D-060); the only existing installation has everything on
    the inverter's LOAD port.
    v4 -> v5: the preset gained the grid connection (D-144); added like in v2 -> v3.
    """
    if entry.version > CONFIG_VERSION:  # downgrade from a newer version is not supported
        return False
    if entry.version == 1:
        hass.config_entries.async_update_entry(entry, version=2)
    if entry.version == 2:
        options = await _with_new_preset_fields(hass, entry)
        hass.config_entries.async_update_entry(entry, options=options, version=3)
    if entry.version == 3:
        options = dict(entry.options)
        if OPT_INVERTER in options and OPT_INSTALLATION not in options:
            # Only the reference installation existed before v4: whole house on LOAD (D-060).
            options[OPT_INSTALLATION] = InstallationSettings(
                normal_variant=WorkMode.ZERO_EXPORT_LOAD
            ).to_dict()
        hass.config_entries.async_update_entry(entry, options=options, version=4)
    if entry.version == 4:
        options = await _with_new_preset_fields(hass, entry)
        hass.config_entries.async_update_entry(entry, options=options, version=5)
    _LOGGER.info("VoltEMS config entry at version %s", entry.version)
    return True
