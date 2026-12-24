/**
 * The content of each settings section (D-080), as a table instead of one long switch. The
 * templates render inside the Settings screen and use its styles.
 */
import { html, nothing, type TemplateResult } from "lit";
import { t } from "../i18n/i18n";
import { navigate } from "../lib/navigation";
import type { AutoSettings, BatteryForm, HeatingForm, NotifySettings } from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import type { ProfilesSaveDetail, VoltemsScheduleProfiles } from "./schedule-profiles";
import "./schedule-profiles";
import "./settings-about";
import "./settings-appearance";
import "./settings-auto";
import "./settings-backups";
import "./settings-battery";
import type { SettingsController } from "./settings-controller";
import "./settings-forecast";
import type { ForecastDraft } from "./settings-forecast";
import "./settings-heating";
import "./settings-notify";
import "./settings-rhythm";
import { presetName, type SectionId } from "./settings-sections";
import "./settings-tariff";
import type { TariffDraft } from "./settings-tariff";
import "../components/voltems-card";
import "../components/voltems-save-status";

const HA_INTEGRATION = "/config/integrations/integration/voltems";

/** What a section needs from the screen. */
export interface SectionContext {
    data: SettingsController;
    hass: HomeAssistant | undefined;
    /** Simulator: the inverter mapping lives in HA, so no link to it (D-148). */
    demo: boolean;
    version: string | undefined;
    profilesDirty: boolean;
    setProfilesDirty(dirty: boolean): void;
    saveProfiles(detail: ProfilesSaveDetail): void;
    /** The profiles element, for the Save button below its card. */
    profiles(): VoltemsScheduleProfiles | null;
}

type SectionView = (c: SectionContext) => TemplateResult;

const heading = (id: SectionId) => t(`settings.sections.${id}`);

const inverter: SectionView = (c) => {
    const inv = c.data.settings?.inverter;
    return html`<voltems-card .heading=${heading("inverter")}>
        <p class="text-muted">${t("settings.inverter.intro")}</p>
        ${
            inv
                ? html`<p class="text">${t("settings.inverter.mapped", { preset: presetName(inv.preset), fields: inv.fields })}</p>`
                : nothing
        }
        ${
            c.demo
                ? html`<p class="text-muted">${t("settings.inverter.demo")}</p>`
                : html`<div class="actions">
                      <button class="btn" @click=${() => navigate(HA_INTEGRATION)}>${t("settings.inverter.open_ha")}</button>
                  </div>`
        }
    </voltems-card>`;
};

const battery: SectionView = (c) => html`<voltems-card .heading=${heading("battery")}>
    <voltems-settings-battery
        .status=${c.data.status.get("battery")}
        .battery=${c.data.settings?.battery}
        .socMin=${c.data.settings?.inverter?.soc_min ?? 10}
        .errors=${c.data.errors.battery ?? {}}
        .busy=${c.data.busy}
        @save=${(e: CustomEvent<BatteryForm>) => c.data.saveBattery(e.detail)}
    ></voltems-settings-battery>
</voltems-card>`;

const tariff: SectionView = (c) => html`<voltems-card .heading=${heading("tariff")}>
    <voltems-settings-tariff
        .status=${c.data.status.get("tariff")}
        .hass=${c.hass}
        .view=${c.data.settings}
        .errors=${c.data.errors.tariff ?? {}}
        .busy=${c.data.busy}
        @save=${(e: CustomEvent<TariffDraft>) => c.data.saveTariff(e.detail)}
    ></voltems-settings-tariff>
</voltems-card>`;

const forecast: SectionView = (c) => html`<voltems-card .heading=${heading("forecast")}>
    <voltems-settings-forecast
        .status=${c.data.status.get("forecast")}
        .view=${c.data.settings}
        .errors=${c.data.errors.forecast ?? {}}
        .busy=${c.data.busy}
        @save=${(e: CustomEvent<ForecastDraft>) => c.data.saveForecast(e.detail)}
    ></voltems-settings-forecast>
</voltems-card>`;

/** Two cards: heating saves with a reload, the rhythm at once (Store, D-134). */
const heating: SectionView = (c) => html`<voltems-card .heading=${t("settings.heating.title")}>
        <voltems-settings-heating
            .status=${c.data.status.get("heating")}
            .hass=${c.hass}
            .heating=${c.data.settings?.heating}
            .errors=${c.data.errors.heating ?? {}}
            .busy=${c.data.busy}
            @save=${(e: CustomEvent<HeatingForm>) => c.data.saveHeating(e.detail)}
        ></voltems-settings-heating>
    </voltems-card>
    <voltems-card class="next-card" .heading=${t("settings.rhythm.title")}>
        <voltems-settings-rhythm .hass=${c.hass}></voltems-settings-rhythm>
    </voltems-card>`;

/** The button saves all four tabs, so it sits below the card (D-083). */
const profiles: SectionView = (c) => {
    const schedule = c.data.schedule;
    return html`<voltems-card .heading=${heading("profiles")}>
            <voltems-schedule-profiles
                .view=${schedule}
                .busy=${c.data.busy}
                @save=${(e: CustomEvent<ProfilesSaveDetail>) => c.saveProfiles(e.detail)}
                @dirty-changed=${(e: CustomEvent<{ dirty: boolean }>) => c.setProfilesDirty(e.detail.dirty)}
            ></voltems-schedule-profiles>
        </voltems-card>
        <div class="below">
            <voltems-save-status .status=${c.data.status.get("profiles")}></voltems-save-status>
            <button
                class="btn primary"
                ?disabled=${c.data.busy || (!c.profilesDirty && schedule?.profiles_saved !== false)}
                @click=${() => c.profiles()?.save()}
            >
                ${t("schedule.profiles.save")}
            </button>
        </div>`;
};

const auto: SectionView = (c) => html`<voltems-card .heading=${t("settings.auto.title")}>
    <voltems-settings-auto
        .status=${c.data.status.get("auto")}
        .settings=${c.data.auto?.settings}
        .reserveAvailable=${c.data.auto?.reserve_available ?? false}
        .stormActive=${c.data.auto?.storm_active ?? false}
        .fullCharge=${c.data.auto?.full_charge}
        .fullPlanned=${c.data.auto?.mode === "auto" ? c.data.auto.plan?.full_window : undefined}
        .hass=${c.hass}
        .busy=${c.data.busy}
        @save=${(e: CustomEvent<AutoSettings>) => c.data.saveAuto(e.detail)}
    ></voltems-settings-auto>
</voltems-card>`;

const notify: SectionView = (c) => html`<voltems-card .heading=${t("settings.notify.title")}>
    <voltems-settings-notify
        .status=${c.data.status.get("notify")}
        .view=${c.data.notify}
        .busy=${c.data.busy}
        @save=${(e: CustomEvent<NotifySettings>) => c.data.saveNotify(e.detail)}
        @test=${() => c.data.testNotify()}
        @summary=${() => c.data.summaryNow()}
    ></voltems-settings-notify>
    ${c.data.actions.render("notify", { busy: c.data.busy })}
</voltems-card>`;

const backups: SectionView = (c) => html`<voltems-card .heading=${t("settings.backups.title")}>
    <voltems-settings-backups
        .backups=${c.data.backups}
        .preview=${c.data.preview}
        .busy=${c.data.busy}
        .timeZone=${c.hass?.config?.time_zone}
        @restore=${(e: CustomEvent<{ id: string }>) => c.data.restore(e.detail.id)}
        @export=${(e: CustomEvent<{ includeSecrets: boolean }>) => c.data.exportFile(e.detail.includeSecrets)}
        @import-preview=${(e: CustomEvent<{ payload: unknown }>) => c.data.importFile(e.detail.payload, false)}
        @import-apply=${(e: CustomEvent<{ payload: unknown }>) => c.data.importFile(e.detail.payload, true)}
    ></voltems-settings-backups>
    ${c.data.actions.render("backups", { busy: c.data.busy })}
</voltems-card>`;

const appearance: SectionView = () => html`<voltems-card .heading=${t("settings.appearance.title")}>
    <voltems-settings-appearance></voltems-settings-appearance>
</voltems-card>`;

const about: SectionView = (c) => html`<voltems-card .heading=${t("settings.about.title")}>
    <voltems-settings-about .version=${c.version}></voltems-settings-about>
</voltems-card>`;

export const SECTION_VIEWS: Record<SectionId, SectionView> = {
    inverter,
    battery,
    tariff,
    forecast,
    heating,
    profiles,
    auto,
    notify,
    appearance,
    backups,
    about,
};
