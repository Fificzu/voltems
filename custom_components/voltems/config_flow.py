"""Setup wizard and options flow.

Both share the same steps (D-023): preset -> device -> fields (review with statuses) -> battery
-> tariff (OSD, then seller product, meter clock and the prosumer sell rule) -> Solcast (optional:
API key -> sites detected once, daily request budget; D-047).
Only reads the device/entity registry and states; the result is stored in ``entry.options``
(D-024). Nothing is ever written to the inverter or to other integrations.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Mapping
from typing import Any, Final

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryBaseFlow,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    DeviceFilterSelectorConfig,
    DeviceSelector,
    DeviceSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util
import probatio as vol

from .adapter.fields import FieldGroup, catalog
from .adapter.mapping import FieldStatus, InverterMapping, auto_map, features, validate
from .adapter.preset import CUSTOM_PRESET_ID, Preset, available_presets, load_preset
from .adapter.reader import read_state
from .adapter.signs import SignVerdict, check_signs
from .const import (
    DOMAIN,
    OPT_BATTERY,
    OPT_DYNAMIC,
    OPT_INVERTER,
    OPT_SELL,
    OPT_SOLCAST,
    OPT_TARIFF,
    PANEL_TITLE,
)
from .data.dynamic_price import ROLES, DynamicSettings
from .data.price_service import async_get_catalog, selection_from_options
from .data.prices import SellSettings
from .data.solcast_source import DEFAULT_DAILY_BUDGET, MAX_DAILY_BUDGET, SolcastSettings
from .data.tariff_form import parse_tariff
from .data.tariffs import METER_CLOCKS, Catalog, TariffSelection, product_choices
from .entry_stores import async_remove_entry_stores
from .ha_adapter import (
    candidate_devices,
    detect_preset,
    foreign_writable,
    map_device,
    state_lookup,
)
from .i18n import async_lookup, async_t
from .settings_logic import (
    async_solcast_settings,
    dynamic_price_candidates,
    is_sell_sensor,
)
from .setup_logic import (
    DEFAULT_BATTERY_CYCLES,
    DEFAULT_RESERVE_SOC,
    SECTIONS,
    BatterySettings,
    lacks_preset_values,
    mapping_from_form,
    parse_battery,
    polarity_key,
    read_error,
)

DEFAULT_PRESET: Final = "sunsynk_kellerza"
CONFIG_VERSION: Final = 5
# Optional fields that are simply absent are not worth listing in the summary.
_QUIET_OPTIONAL: Final = frozenset({FieldStatus.MISSING, FieldStatus.UNAVAILABLE})


BUY_MODES: Final = ("catalog", "dynamic")


class _SetupSteps(ConfigEntryBaseFlow):
    """Steps shared by the config flow and the options flow."""

    _preset: Preset | None = None
    _base: InverterMapping | None = None
    _mapping: InverterMapping | None = None
    _battery: BatterySettings | None = None
    _osd: str | None = None
    # Wizard results collected until the last step persists them.
    _pending: dict[str, Any]

    @property
    @abstractmethod
    def _current(self) -> Mapping[str, Any]:
        """Currently stored options ({} in the wizard)."""

    @abstractmethod
    async def _async_after_mapping(self, mapping: InverterMapping) -> ConfigFlowResult:
        """Persist the inverter mapping (the end of the HA wizard, D-080)."""

    def _current_solcast(self) -> SolcastSettings | None:
        raw = self._current.get(OPT_SOLCAST)
        try:
            return SolcastSettings.from_dict(raw) if raw else None
        except KeyError, TypeError, ValueError:
            return None

    def _current_mapping(self) -> InverterMapping | None:
        raw = self._current.get(OPT_INVERTER)
        return InverterMapping.from_dict(raw) if raw else None

    # ── preset ───────────────────────────────────────────────────────────────
    async def async_step_preset(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose the inverter preset."""
        if user_input is not None:
            self._preset = await self.hass.async_add_executor_job(load_preset, user_input["preset"])
            if self._preset.is_custom:
                current = self._current_mapping()
                self._base = (
                    current
                    if current is not None and current.preset_id == self._preset.id
                    else auto_map(self._preset, None, [])
                )
                return await self.async_step_fields()
            return await self.async_step_device()

        presets = await self.hass.async_add_executor_job(available_presets)
        current = self._current_mapping()
        default = current.preset_id if current is not None else await self._detected_preset(presets)
        schema = vol.Schema(
            {
                vol.Required("preset", default=default): SelectSelector(
                    SelectSelectorConfig(
                        options=presets, translation_key="preset", mode=SelectSelectorMode.LIST
                    )
                )
            }
        )
        return self.async_show_form(step_id="preset", data_schema=schema)

    async def _detected_preset(self, preset_ids: list[str]) -> str:
        """Preset of an inverter device found in HA; the verified one first, then the others."""
        order = [DEFAULT_PRESET, *(p for p in preset_ids if p != DEFAULT_PRESET)]
        presets = await self.hass.async_add_executor_job(
            lambda: [load_preset(p) for p in order if p in preset_ids and p != CUSTOM_PRESET_ID]
        )
        return detect_preset(self.hass, presets) or DEFAULT_PRESET

    # ── device ───────────────────────────────────────────────────────────────
    async def async_step_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the inverter device; the preset maps its entities automatically."""
        preset = self._preset
        assert preset is not None
        assert preset.platform is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            device_id = str(user_input["device"])
            current = self._current_mapping()
            if (
                current is not None
                and current.preset_id == preset.id
                and current.device_id == device_id
            ):
                # Re-editing the same device keeps the user's corrections.
                self._base = current
                return await self.async_step_fields()
            base = map_device(self.hass, preset, device_id)
            if not base.fields:
                errors["base"] = "no_entities_found"
            else:
                self._base = base
                return await self.async_step_fields()

        candidates = candidate_devices(self.hass, preset)
        current = self._current_mapping()
        default = (
            current.device_id
            if current is not None and current.device_id in candidates
            else next(iter(candidates), None)
        )
        if not candidates and user_input is None:
            errors["base"] = "no_devices_found"
        key = vol.Required("device", default=default) if default else vol.Required("device")
        schema = vol.Schema(
            {
                key: DeviceSelector(
                    DeviceSelectorConfig(
                        filter=DeviceFilterSelectorConfig(integration=preset.platform)
                    )
                )
            }
        )
        return self.async_show_form(step_id="device", data_schema=schema, errors=errors)

    # ── fields ───────────────────────────────────────────────────────────────
    async def async_step_fields(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Review the mapping, with the status of every field."""
        preset, base = self._preset, self._base
        assert preset is not None
        assert base is not None
        errors: dict[str, str] = {}
        shown = base
        if user_input is not None:
            shown = mapping_from_form(preset, base, user_input)
            statuses = validate(shown, state_lookup(self.hass))
            if foreign_writable(self.hass, shown):
                errors["base"] = "foreign_writable"  # D-107: only the inverter's own entities
            elif features(shown, statuses).read:
                self._mapping = shown
                return await self._async_after_mapping(shown)
            else:
                errors["base"] = read_error(shown, statuses)

        return self.async_show_form(
            step_id="fields",
            data_schema=_fields_schema(shown),
            errors=errors,
            description_placeholders={"summary": await self._summary(shown)},
        )

    async def _summary(self, mapping: InverterMapping) -> str:
        statuses = validate(mapping, state_lookup(self.hass))
        defs = catalog(mapping.capabilities.tou_slots)
        custom = mapping.preset_id == CUSTOM_PRESET_ID
        lines: list[str] = []
        for name, status in statuses.items():
            group = defs[name].group
            if status is FieldStatus.OK or (not defs[name].needed and status in _QUIET_OPTIONAL):
                continue
            if custom and lacks_preset_values(defs[name], mapping.fields.get(name), status):
                continue  # explained once by the read-only note below
            label = await async_lookup(
                self.hass, "config", f"step.fields.sections.{SECTIONS[group]}.data.{name}"
            )
            status_text = await async_t(self.hass, f"field_status_{status.value}")
            lines.append(f"- {label or name}: {status_text}")

        feats = features(mapping, statuses)
        on, off = await async_t(self.hass, "feature_on"), await async_t(self.hass, "feature_off")
        summary = await async_t(
            self.hass,
            "features_summary",
            read=on if feats.read else off,
            tou=on if feats.tou else off,
            control=on if feats.control else off,
        )
        signs = await self._signs_note(mapping)
        if foreign := foreign_writable(self.hass, mapping):
            entities = ", ".join(foreign)
            note = await async_t(self.hass, "mapping_foreign_writable", entities=entities)
            signs = f"{signs}\n\n{note}"
        if custom:  # no value maps: ToU and control stay off whatever the entities (D-028)
            summary = f"{await async_t(self.hass, 'mapping_custom_read_only')}\n\n{summary}"
        if not lines:
            return f"{await async_t(self.hass, 'mapping_all_ok')}{signs}\n\n{summary}"
        problems = await async_t(self.hass, "mapping_problems")
        return f"{problems}\n" + "\n".join(lines) + f"{signs}\n\n{summary}"

    async def _signs_note(self, mapping: InverterMapping) -> str:
        """Warn when the current readings add up only with a power sign flipped (D-158)."""
        result = read_state(mapping, state_lookup(self.hass), dt_util.utcnow())
        if result.state is None:
            return ""
        s = result.state
        verdict = check_signs(s.pv_power_w, s.grid_power_w, s.battery_power_w, s.load_power_w)
        if verdict not in (SignVerdict.GRID_REVERSED, SignVerdict.BATTERY_REVERSED):
            return ""
        return "\n\n" + await async_t(self.hass, f"sign_{verdict.value}")


def _fields_schema(mapping: InverterMapping) -> vol.Schema:
    groups: dict[FieldGroup, dict[Any, Any]] = {group: {} for group in SECTIONS}
    for name, definition in catalog(mapping.capabilities.tou_slots).items():
        current = mapping.fields.get(name)
        groups[definition.group][
            vol.Optional(
                name, description={"suggested_value": current.entity_id if current else None}
            )
        ] = EntitySelector(EntitySelectorConfig(domain=list(definition.domains)))
        if definition.polarities:
            polarity = current.polarity.value if current and current.polarity else None
            groups[definition.group][
                vol.Optional(polarity_key(name), description={"suggested_value": polarity})
            ] = SelectSelector(
                SelectSelectorConfig(
                    options=sorted(p.value for p in definition.polarities),
                    translation_key="polarity",
                )
            )
    return vol.Schema(
        {
            vol.Required(SECTIONS[group]): section(
                vol.Schema(fields), {"collapsed": group is not FieldGroup.READ}
            )
            for group, fields in groups.items()
        }
    )


class _SectionSteps(_SetupSteps):
    """Battery, tariff and PV forecast steps: options flow only (the panel has them too)."""

    @abstractmethod
    async def _async_after_battery(
        self, mapping: InverterMapping, battery: BatterySettings
    ) -> ConfigFlowResult:
        """Persist the battery."""

    @abstractmethod
    async def _async_after_tariff(
        self, selection: TariffSelection, sell: SellSettings, dynamic: DynamicSettings | None
    ) -> ConfigFlowResult:
        """Persist the tariff, the sell rule and the optional dynamic price."""

    @abstractmethod
    async def _async_after_solcast(self, settings: SolcastSettings | None) -> ConfigFlowResult:
        """Persist the result; ``None`` = no Solcast (disabled)."""

    # ── battery ──────────────────────────────────────────────────────────────
    async def async_step_battery(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Battery capacity, reserve SOC and wear cost (with calculator)."""
        mapping = self._mapping or self._current_mapping()
        assert mapping is not None
        soc_min = mapping.capabilities.soc_min
        errors: dict[str, str] = {}
        current_raw = self._current.get(OPT_BATTERY)
        current = BatterySettings.from_dict(current_raw) if current_raw else None
        if user_input is not None:
            settings, errors = parse_battery(user_input, soc_min, current)
            if settings is not None:
                return await self._async_after_battery(mapping, settings)

        values: Mapping[str, Any] = user_input or (current.to_dict() if current else {})
        schema = vol.Schema(
            {
                vol.Required(
                    "capacity_kwh", default=values.get("capacity_kwh", vol.UNDEFINED)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0.1,
                        max=1000,
                        step=0.1,
                        unit_of_measurement="kWh",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    "reserve_soc",
                    default=values.get("reserve_soc", max(DEFAULT_RESERVE_SOC, soc_min)),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=soc_min,
                        max=100,
                        step=1,
                        unit_of_measurement="%",
                        mode=NumberSelectorMode.SLIDER,
                    )
                ),
                vol.Optional(
                    "price_pln", description={"suggested_value": values.get("price_pln")}
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=1_000_000,
                        step=1,
                        unit_of_measurement="zł",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    "cycles", default=values.get("cycles", DEFAULT_BATTERY_CYCLES)
                ): NumberSelector(
                    NumberSelectorConfig(min=100, max=20_000, step=100, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    "wear_cost_pln_kwh",
                    description={
                        "suggested_value": values.get("wear_cost_pln_kwh")
                        if not values.get("price_pln")
                        else None
                    },
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=5,
                        step="any",
                        unit_of_measurement="zł/kWh",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="battery", data_schema=schema, errors=errors)

    # ── tariff ───────────────────────────────────────────────────────────────
    async def _async_catalog(self) -> Catalog | None:
        return await async_get_catalog(self.hass)

    async def async_step_tariff_osd(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the distribution operator (OSD) and how the BUY price is set (17.11).

        "Catalog": the seller's price list. "Dynamic": a sensor with hourly prices (e.g.
        Pstryk); the seller does not matter then, only the distribution tariff.
        """
        catalog = await self._async_catalog()
        if catalog is None:
            return self.async_abort(reason="catalog_unavailable")
        errors: dict[str, str] = {}
        if user_input is not None:
            self._osd = str(user_input["osd"])
            if user_input.get("buy_mode") != "dynamic":
                return await self.async_step_tariff()
            if dynamic_price_candidates(self.hass):
                return await self.async_step_tariff_dynamic()
            errors["base"] = "no_dynamic_entities"

        current = selection_from_options(self._current)
        osds = sorted(catalog.osd.values(), key=lambda o: o.name)
        default = current.osd if current is not None and current.osd in catalog.osd else osds[0].id
        buy_mode = "dynamic" if self._current_dynamic() else "catalog"
        schema = vol.Schema(
            {
                vol.Required("osd", default=default): SelectSelector(
                    SelectSelectorConfig(
                        options=[SelectOptionDict(value=o.id, label=o.name) for o in osds],
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Required("buy_mode", default=buy_mode): SelectSelector(
                    SelectSelectorConfig(
                        options=list(BUY_MODES),
                        translation_key="buy_mode",
                        mode=SelectSelectorMode.LIST,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="tariff_osd", data_schema=schema, errors=errors)

    async def async_step_tariff(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Seller product (implies the tariff group), meter clock and the sell rule."""
        catalog = await self._async_catalog()
        if catalog is None:
            return self.async_abort(reason="catalog_unavailable")
        osd_id = self._osd
        assert osd_id is not None
        choices = product_choices(catalog, osd_id)
        errors: dict[str, str] = {}
        if not choices:
            errors["base"] = "no_products"
        elif user_input is not None:
            choice, error = parse_tariff(
                catalog,
                osd=osd_id,
                product=str(user_input["product"]),
                meter_clock=str(user_input["meter_clock"]),
                sell=user_input.get("sell", {}),
                dynamic={},  # the price list: no dynamic price (17.11)
            )
            if choice is not None:
                return await self._async_after_tariff(choice.selection, choice.sell, choice.dynamic)
            errors["base"] = error or "tariff_invalid"

        current = selection_from_options(self._current)
        current_value = (
            f"{current.seller}/{current.product}"
            if current is not None and current.osd == osd_id
            else None
        )
        values = {c.value for c in choices}
        default_product = current_value if current_value in values else None
        unverified = await async_t(self.hass, "tariff_unverified")
        options = [
            SelectOptionDict(
                value=c.value,
                label=f'{c.seller.name} · {c.tariff.code} "{c.product.name}"'
                + ("" if c.verified else f" ({unverified})"),
            )
            for c in choices
        ]
        sell = SellSettings.from_dict(self._current.get(OPT_SELL))
        clock = current.meter_clock if current is not None else METER_CLOCKS[0]
        product_key = (
            vol.Required("product", default=default_product)
            if default_product
            else vol.Required("product")
        )
        schema = vol.Schema(
            {
                product_key: SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                ),
                vol.Required("meter_clock", default=clock): SelectSelector(
                    SelectSelectorConfig(
                        options=list(METER_CLOCKS),
                        translation_key="meter_clock",
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Required("sell"): section(
                    vol.Schema(
                        {
                            vol.Required("multiplier", default=sell.multiplier): NumberSelector(
                                NumberSelectorConfig(
                                    min=0, max=2, step=0.01, mode=NumberSelectorMode.BOX
                                )
                            ),
                            vol.Required(
                                "negative_as_zero", default=sell.negative_as_zero
                            ): BooleanSelector(),
                        }
                    ),
                    {"collapsed": True},
                ),
            }
        )
        return self.async_show_form(step_id="tariff", data_schema=schema, errors=errors)

    async def async_step_tariff_dynamic(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Dynamic BUY price (17.11): distribution tariff, the price sensor and its role.

        The seller does not matter: the first product of the chosen tariff is saved (it gives
        the zones and the distribution fees, like in the panel).
        """
        catalog = await self._async_catalog()
        if catalog is None:
            return self.async_abort(reason="catalog_unavailable")
        osd_id = self._osd
        assert osd_id is not None
        choices = product_choices(catalog, osd_id)
        candidates = dynamic_price_candidates(self.hass)
        errors: dict[str, str] = {}
        if not choices:
            errors["base"] = "no_products"
        elif user_input is not None:
            entity = str(user_input["entity_id"])
            if entity not in {c["entity_id"] for c in candidates}:
                errors["base"] = "no_dynamic_entities"
            else:
                choice, error = parse_tariff(
                    catalog,
                    osd=osd_id,
                    product=str(user_input["product"]),
                    meter_clock=str(user_input["meter_clock"]),
                    sell=user_input.get("sell", {}),
                    dynamic={"entity_id": entity, "role": user_input["role"]},
                )
                if choice is not None:
                    return await self._async_after_tariff(
                        choice.selection, choice.sell, choice.dynamic
                    )
                errors["base"] = error or "tariff_invalid"

        tariffs: dict[str, str] = {}
        for c in choices:
            tariffs.setdefault(c.tariff.code, c.value)
        current = selection_from_options(self._current)
        default_product = (
            tariffs.get(current.tariff) if current is not None and current.osd == osd_id else None
        )
        dynamic = self._current_dynamic()
        sell_suffix = await async_t(self.hass, "dynamic_sell")
        entity_options = [
            SelectOptionDict(
                value=c["entity_id"],
                label=f"{c['name']} ({c['entity_id']})"
                + (f" - {sell_suffix}" if is_sell_sensor(c["entity_id"]) else ""),
            )
            for c in candidates
        ]
        default_entity = (
            dynamic.entity_id
            if dynamic is not None and dynamic.entity_id in {c["entity_id"] for c in candidates}
            else None
        )
        sell = SellSettings.from_dict(self._current.get(OPT_SELL))
        clock = current.meter_clock if current is not None else METER_CLOCKS[0]
        schema = vol.Schema(
            {
                (
                    vol.Required("product", default=default_product)
                    if default_product
                    else vol.Required("product")
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=value, label=code)
                            for code, value in tariffs.items()
                        ],
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                (
                    vol.Required("entity_id", default=default_entity)
                    if default_entity
                    else vol.Required("entity_id")
                ): SelectSelector(
                    SelectSelectorConfig(options=entity_options, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Required("role", default=dynamic.role if dynamic else ROLES[0]): SelectSelector(
                    SelectSelectorConfig(
                        options=list(ROLES),
                        translation_key="dynamic_role",
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Required("meter_clock", default=clock): SelectSelector(
                    SelectSelectorConfig(
                        options=list(METER_CLOCKS),
                        translation_key="meter_clock",
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Required("sell"): section(
                    vol.Schema(
                        {
                            vol.Required("multiplier", default=sell.multiplier): NumberSelector(
                                NumberSelectorConfig(
                                    min=0, max=2, step=0.01, mode=NumberSelectorMode.BOX
                                )
                            ),
                            vol.Required(
                                "negative_as_zero", default=sell.negative_as_zero
                            ): BooleanSelector(),
                        }
                    ),
                    {"collapsed": True},
                ),
            }
        )
        return self.async_show_form(step_id="tariff_dynamic", data_schema=schema, errors=errors)

    def _current_dynamic(self) -> DynamicSettings | None:
        raw = self._current.get(OPT_DYNAMIC)
        try:
            return DynamicSettings.from_dict(raw) if raw else None
        except KeyError, TypeError, ValueError:
            return None

    # ── Solcast ──────────────────────────────────────────────────────────────
    async def async_step_solcast(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the optional Solcast key; the sites are detected once here (D-047)."""
        current = self._current_solcast()
        errors: dict[str, str] = {}
        if user_input is not None:
            result = await async_solcast_settings(
                self.hass,
                current,
                api_key=str(user_input.get("api_key") or ""),
                daily_budget=int(user_input["daily_budget"]),
                disable=bool(user_input.get("disable")),
            )
            if result.error is None:
                return await self._async_after_solcast(result.settings)
            errors["base"] = result.error

        budget_default = current.daily_budget if current is not None else DEFAULT_DAILY_BUDGET
        fields: dict[Any, Any] = {
            vol.Optional("api_key"): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
            vol.Required("daily_budget", default=budget_default): NumberSelector(
                NumberSelectorConfig(
                    min=1, max=MAX_DAILY_BUDGET, step=1, mode=NumberSelectorMode.BOX
                )
            ),
        }
        if current is not None:
            fields[vol.Optional("disable", default=False)] = BooleanSelector()
        site_names = (
            ", ".join(site.name for site in current.sites)
            if current is not None
            else await async_t(self.hass, "solcast_not_configured")
        )
        return self.async_show_form(
            step_id="solcast",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={"sites": site_names},
        )


class VoltemsConfigFlow(_SetupSteps, ConfigFlow, domain=DOMAIN):
    """Setup wizard. ``single_config_entry`` in the manifest blocks a second entry."""

    VERSION = CONFIG_VERSION

    def __init__(self) -> None:
        self._pending = {}

    @property
    def _current(self) -> Mapping[str, Any]:
        return {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Start the wizard."""
        return await self.async_step_preset(user_input)

    async def _async_after_mapping(self, mapping: InverterMapping) -> ConfigFlowResult:
        # Up to 1.0.8 a removal left the control state behind, without an entry id: it would
        # switch control back on for the new entry, armed (D-170). With an entry already there
        # (a second wizard) the files are its own, and HA refuses this one below.
        if not self._async_current_entries(include_ignore=False):
            await async_remove_entry_stores(self.hass)
        # Battery, tariff and the PV forecast are set in the panel (its setup screen, D-080).
        return self.async_create_entry(
            title=PANEL_TITLE, data={}, options={OPT_INVERTER: mapping.to_dict()}
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> VoltemsOptionsFlow:
        """Options flow: change any section later."""
        return VoltemsOptionsFlow()


class VoltemsOptionsFlow(_SectionSteps, OptionsFlowWithReload):
    """Options flow; the entry is reloaded when options change."""

    def __init__(self) -> None:
        self._pending = {}

    @property
    def _current(self) -> Mapping[str, Any]:
        return self.config_entry.options

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Menu of sections; without an inverter mapping (an E0 entry) the mapping comes first.

        Battery, tariff and forecast are also in the panel (D-080); kept here as a fallback.
        """
        if OPT_INVERTER not in self._current:
            return await self.async_step_preset()
        return self.async_show_menu(
            step_id="init", menu_options=["preset", "battery", "tariff_osd", "solcast"]
        )

    def _save(self, updates: Mapping[str, Any], drop: tuple[str, ...] = ()) -> ConfigFlowResult:
        runtime = getattr(self.config_entry, "runtime_data", None)
        backups = getattr(runtime, "backups", None)
        if backups is not None and runtime is not None:
            # 07: every configuration change is preceded by a backup.
            backups.async_add("options_flow", self.config_entry.options, runtime.schedule.as_dict())
        data = {**self._current, **self._pending, **updates}
        for key in drop:
            data.pop(key, None)
        return self.async_create_entry(data=data)

    async def _async_after_mapping(self, mapping: InverterMapping) -> ConfigFlowResult:
        return self._save({OPT_INVERTER: mapping.to_dict()})

    async def _async_after_battery(
        self, mapping: InverterMapping, battery: BatterySettings
    ) -> ConfigFlowResult:
        return self._save({OPT_BATTERY: battery.to_dict()})

    async def _async_after_tariff(
        self, selection: TariffSelection, sell: SellSettings, dynamic: DynamicSettings | None
    ) -> ConfigFlowResult:
        updates: dict[str, Any] = {OPT_TARIFF: selection.to_dict(), OPT_SELL: sell.to_dict()}
        if dynamic is not None:
            updates[OPT_DYNAMIC] = dynamic.to_dict()
            return self._save(updates)
        return self._save(updates, drop=(OPT_DYNAMIC,))

    async def _async_after_solcast(self, settings: SolcastSettings | None) -> ConfigFlowResult:
        if settings is None:
            return self._save({}, drop=(OPT_SOLCAST,))
        return self._save({OPT_SOLCAST: settings.to_dict()})
