import { mdiChevronLeft, mdiChevronRight } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-icon";
import { defineOnce } from "../define";
import "../components/voltems-save-status";
import { t } from "../i18n/i18n";
import { ActionErrors } from "../lib/action-errors";
import { navigate } from "../lib/navigation";
import { SaveStatusController } from "../lib/save-status";
import { THEME_EVENT } from "../lib/theme";
import type {
    AutoResponse,
    AutoSettings,
    BackupSummary,
    BatteryForm,
    HeatingForm,
    NotifySettings,
    NotifyView,
    SaveResult,
    SettingsView,
} from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import type { VoltemsPayload } from "../types/payload";
import type { ScheduleView } from "../types/schedule";
import "./schedule-profiles";
import type { ProfilesSaveDetail, VoltemsScheduleProfiles } from "./schedule-profiles";
import "./settings-about";
import "./settings-appearance";
import "./settings-auto";
import "./settings-backups";
import "./settings-battery";
import type { ForecastDraft } from "./settings-forecast";
import "./settings-forecast";
import "./settings-heating";
import "./settings-rhythm";
import "./settings-notify";
import {
    GROUPS,
    ICONS,
    isSection,
    presetName,
    type SectionId,
    sectionSummary,
} from "./settings-sections";
import type { TariffDraft } from "./settings-tariff";
import "./settings-tariff";

type Message = { type: string; [key: string]: unknown };
/** The entry reloads after a save; settings are read again after this delay. */
const RELOAD_MS = 3000;
const HA_INTEGRATION = "/config/integrations/integration/voltems";

/** Settings screen (D-080): installation (inverter, battery, tariff, PV forecast), AUTO,
 * notifications, backups. */
export class VoltemsViewSettings extends LitElement {
    static override properties = {
        hass: { attribute: false },
        payload: { attribute: false },
        prefix: {},
        section: {},
        demo: { type: Boolean },
        wide: { state: true },
        settings: { state: true },
        errors: { state: true },
        schedule: { state: true },
        profilesDirty: { state: true },
        auto: { state: true },
        notify: { state: true },
        backups: { state: true },
        preview: { state: true },
        message: { state: true },
        busy: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare payload: VoltemsPayload | undefined;
    declare prefix: string;
    declare section: string | undefined;
    /** Simulator: the inverter mapping lives in HA, so no link to it (D-148). */
    declare demo: boolean;
    /** Desktop (>= 870 px): the list on the left, the open section beside it (17.11). */
    declare wide: boolean;
    private readonly wideQuery = window.matchMedia("(min-width: 870px)");
    private readonly onWide = (): void => {
        this.wide = this.wideQuery.matches;
    };
    /** The appearance summary in the list follows a theme change at once. */
    private readonly onTheme = (): void => {
        this.requestUpdate();
    };
    declare settings: SettingsView | undefined;
    declare errors: Partial<Record<SectionId, Record<string, string>>>;
    declare schedule: ScheduleView | undefined;
    declare profilesDirty: boolean;
    declare auto: AutoResponse | undefined;
    declare notify: NotifyView | undefined;
    declare backups: BackupSummary[] | undefined;
    declare preview: { changes: Record<string, string> } | { error: string } | undefined;
    declare message: string;
    declare busy: boolean;

    private loaded = false;
    /** Reading the settings again after a save reloaded the entry; cleared when leaving. */
    private reloadTimer: number | undefined;

    constructor() {
        super();
        this.hass = undefined;
        this.payload = undefined;
        this.prefix = "/voltems";
        this.section = undefined;
        this.demo = false;
        this.wide = this.wideQuery.matches;
        this.settings = undefined;
        this.errors = {};
        this.schedule = undefined;
        this.profilesDirty = false;
        this.auto = undefined;
        this.notify = undefined;
        this.backups = undefined;
        this.preview = undefined;
        this.message = "";
        this.busy = false;
    }

    override connectedCallback(): void {
        super.connectedCallback();
        this.wideQuery.addEventListener("change", this.onWide);
        this.onWide();
        window.addEventListener(THEME_EVENT, this.onTheme);
    }

    override disconnectedCallback(): void {
        window.clearTimeout(this.reloadTimer);
        this.reloadTimer = undefined;
        this.wideQuery.removeEventListener("change", this.onWide);
        window.removeEventListener(THEME_EVENT, this.onTheme);
        super.disconnectedCallback();
    }

    protected override updated(): void {
        if (this.loaded || !this.hass || !this.payload?.configured) return;
        this.loaded = true;
        void this.load();
    }

    /** Each form's last save, next to its Save button. */
    private readonly status = new SaveStatusController(this);
    /** Other actions (loading, notification test, backups): the error next to them, with a retry. */
    private readonly actions = new ActionErrors<"load" | "notify" | "backups">(this);

    /** A command's answer, or undefined when it failed (the caller shows where). */
    private async call<T>(message: Message): Promise<T | undefined> {
        const hass = this.hass;
        if (!hass) return undefined;
        try {
            return await hass.connection.sendMessagePromise<T>(message);
        } catch (err) {
            console.error("[voltems] settings command failed", message.type, err);
            return undefined;
        }
    }

    private load(): Promise<boolean> {
        return this.actions.run("load", async () => {
            const [settings, schedule, auto, notify, backups] = await Promise.all([
                this.call<SettingsView>({ type: "voltems/settings/get" }),
                this.call<ScheduleView>({ type: "voltems/schedule/get" }),
                this.call<AutoResponse>({ type: "voltems/auto/get" }),
                this.call<NotifyView>({ type: "voltems/notify/get" }),
                this.call<{ backups: BackupSummary[] }>({ type: "voltems/backup/list" }),
            ]);
            if (settings) this.settings = settings;
            if (schedule) this.schedule = schedule;
            if (auto) this.auto = auto;
            if (notify) this.notify = notify;
            if (backups) this.backups = backups.backups;
            return [settings, schedule, auto, notify, backups].every((r) => r !== undefined);
        });
    }

    private async withBusy(action: () => Promise<void>): Promise<void> {
        this.busy = true;
        this.message = "";
        try {
            await action();
        } finally {
            this.busy = false;
        }
    }

    private saveAuto(event: CustomEvent<AutoSettings>): void {
        void this.withBusy(async () => {
            this.status.set("auto", "saving");
            const result = await this.call<AutoResponse>({
                type: "voltems/auto/settings",
                ...event.detail,
            });
            if (result && this.auto) {
                this.auto = {
                    ...this.auto,
                    settings: result.settings,
                    storm_active: result.storm_active,
                };
            }
            this.status.set("auto", result ? "saved" : "error");
        });
    }

    /** Battery, tariff, forecast: the entry reloads after a save, so everything is read again. */
    private saveSection(section: SectionId, message: Message): void {
        void this.withBusy(async () => {
            this.status.set(section, "saving");
            const result = await this.call<SaveResult>(message);
            this.status.set(section, result?.saved ? "saved" : "error");
            if (!result) return;
            this.errors = { ...this.errors, [section]: result.errors };
            if (!result.saved) return;
            window.clearTimeout(this.reloadTimer);
            this.reloadTimer = window.setTimeout(() => {
                this.reloadTimer = undefined;
                void this.load();
            }, RELOAD_MS);
        });
    }

    /** Profiles and installation: stored without reloading VoltEMS (schedule/settings). */
    private saveProfiles(event: CustomEvent<ProfilesSaveDetail>): void {
        void this.withBusy(async () => {
            this.status.set("profiles", "saving");
            const view = await this.call<ScheduleView>({
                type: "voltems/schedule/settings",
                ...event.detail,
            });
            this.status.set("profiles", view ? "saved" : "error");
            if (!view) return;
            this.schedule = view;
            await this.updateComplete;
            this.renderRoot
                .querySelector<VoltemsScheduleProfiles>("voltems-schedule-profiles")
                ?.reset(true);
        });
    }

    private saveBattery(event: CustomEvent<BatteryForm>): void {
        this.saveSection("battery", { type: "voltems/settings/battery", battery: event.detail });
    }

    private saveTariff(event: CustomEvent<TariffDraft>): void {
        this.saveSection("tariff", { type: "voltems/settings/tariff", ...event.detail });
    }

    private saveHeating(event: CustomEvent<HeatingForm>): void {
        this.saveSection("heating", { type: "voltems/settings/heating", ...event.detail });
    }

    private saveForecast(event: CustomEvent<ForecastDraft>): void {
        this.saveSection("forecast", { type: "voltems/settings/solcast", ...event.detail });
    }

    private open(section: SectionId | undefined): void {
        this.message = "";
        navigate(section ? `${this.prefix}/settings/${section}` : `${this.prefix}/settings`);
    }

    private saveNotify(event: CustomEvent<NotifySettings>): void {
        void this.withBusy(async () => {
            this.status.set("notify", "saving");
            const result = await this.call<NotifyView>({
                type: "voltems/notify/set",
                settings: event.detail,
            });
            this.status.set("notify", result ? "saved" : "error");
            if (result) this.notify = result;
        });
    }

    /** An action with its error next to it (`area`), run while the forms are busy. */
    private act(area: "notify" | "backups", action: () => Promise<boolean>): void {
        void this.actions.run(area, async () => {
            let done = false;
            await this.withBusy(async () => {
                done = await action();
            });
            return done;
        });
    }

    private summaryNow(): void {
        this.act("notify", async () => {
            const result = await this.call<{ sent: boolean }>({ type: "voltems/notify/summary" });
            if (result)
                this.message = t(
                    result.sent ? "settings.notify.summary_sent" : "settings.notify.summary_empty",
                );
            return result !== undefined;
        });
    }

    private testNotify(): void {
        this.act("notify", async () => {
            const sent = await this.call({ type: "voltems/notify/test" });
            if (sent !== undefined) this.message = t("settings.notify.test_sent");
            return sent !== undefined;
        });
    }

    private restore(event: CustomEvent<{ id: string }>): void {
        this.act("backups", async () => {
            const done = await this.call({
                type: "voltems/backup/restore",
                backup_id: event.detail.id,
            });
            if (done !== undefined) this.message = t("settings.backups.applied");
            return done !== undefined;
        });
    }

    private exportFile(event: CustomEvent<{ includeSecrets: boolean }>): void {
        this.act("backups", async () => {
            const payload = await this.call<object>({
                type: "voltems/config/export",
                include_secrets: event.detail.includeSecrets,
            });
            if (!payload) return false;
            const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
            const url = URL.createObjectURL(blob);
            const link = document.createElement("a");
            link.href = url;
            link.download = `voltems-${new Date().toISOString().slice(0, 10)}.json`;
            link.click();
            URL.revokeObjectURL(url);
            return true;
        });
    }

    private async importCommand(payload: unknown, confirm: boolean): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        try {
            const result = await hass.connection.sendMessagePromise<{
                applied: boolean;
                changes: Record<string, string>;
            }>({ type: "voltems/config/import", payload, confirm });
            this.preview = { changes: result.changes };
            if (result.applied) {
                this.preview = undefined;
                this.message = t("settings.backups.applied");
            }
        } catch (err) {
            const code = (err as { code?: string }).code ?? "error";
            this.preview = { error: code };
        }
    }

    override render() {
        const p = this.payload;
        if (!p?.configured) {
            return html`<voltems-card><p class="center">${t(p ? "status.not_configured.body" : "status.connecting")}</p></voltems-card>`;
        }
        return html`${this.actions.render("load", { message: t("common.load_failed") })}
            ${this.message ? html`<p class="note ok" role="status">${this.message}</p>` : nothing}
            ${this.renderList()}`;
    }

    /** Integration version (configured payload only). */
    private version(): string | undefined {
        const p = this.payload;
        return p?.configured ? (p.version ?? undefined) : undefined;
    }

    private sectionData() {
        return {
            settings: this.settings,
            auto: this.auto,
            notify: this.notify,
            backups: this.backups,
            schedule: this.schedule,
            version: this.version(),
        };
    }

    /**
     * Grouped list with summaries; a row opens its section (deep link /settings/<section>).
     * Desktop: the list on the left, the section beside it.
     */
    private renderList() {
        const section = isSection(this.section) ? this.section : undefined;
        if (this.wide) {
            return html`<div class="md">
                    <nav class="md-list">${this.renderRows(section)}</nav>
                    <div class="md-detail">
                        ${
                            section
                                ? this.renderSection(section)
                                : html`<voltems-card><p class="center">${t("settings.pick")}</p></voltems-card>`
                        }
                    </div>
                </div>`;
        }
        if (section) {
            return html`<button class="back" @click=${() => this.open(undefined)}>
                    <voltems-icon .path=${mdiChevronLeft}></voltems-icon>${t("nav.settings")}
                </button>
                ${this.renderSection(section)}`;
        }
        return this.renderRows(undefined);
    }

    private renderRows(selected: SectionId | undefined) {
        const data = this.sectionData();
        return GROUPS.map(
            (g) => html`<h3 class="group">${t(`settings.groups.${g.id}`)}</h3>
                <div class="list">
                    ${g.sections.map(
                        (id) => html`<button
                            class=${`row ${id === selected ? "selected" : ""}`}
                            aria-current=${id === selected ? "page" : "false"}
                            @click=${() => this.open(id)}
                        >
                            <voltems-icon class="icon" .path=${ICONS[id]}></voltems-icon>
                            <span class="text">
                                <span class="title">${t(`settings.sections.${id}`)}</span>
                                <span class="summary">${sectionSummary(id, data)}</span>
                            </span>
                            <voltems-icon class="chevron" .path=${mdiChevronRight}></voltems-icon>
                        </button>`,
                    )}
                </div>`,
        );
    }

    private renderSection(id: SectionId) {
        const heading = t(`settings.sections.${id}`);
        const errors = this.errors[id] ?? {};
        switch (id) {
            case "inverter": {
                const inv = this.settings?.inverter;
                return html`<voltems-card .heading=${heading}>
                    <p class="text-muted">${t("settings.inverter.intro")}</p>
                    ${
                        inv
                            ? html`<p class="text">${t("settings.inverter.mapped", { preset: presetName(inv.preset), fields: inv.fields })}</p>`
                            : nothing
                    }
                    ${
                        this.demo
                            ? html`<p class="text-muted">${t("settings.inverter.demo")}</p>`
                            : html`<div class="actions">
                                  <button class="btn" @click=${() => navigate(HA_INTEGRATION)}>${t("settings.inverter.open_ha")}</button>
                              </div>`
                    }
                </voltems-card>`;
            }
            case "battery":
                return html`<voltems-card .heading=${heading}>
                    <voltems-settings-battery
                        .status=${this.status.get("battery")}
                        .battery=${this.settings?.battery}
                        .socMin=${this.settings?.inverter?.soc_min ?? 10}
                        .errors=${errors}
                        .busy=${this.busy}
                        @save=${this.saveBattery}
                    ></voltems-settings-battery>
                </voltems-card>`;
            case "tariff":
                return html`<voltems-card .heading=${heading}>
                    <voltems-settings-tariff
                        .status=${this.status.get("tariff")}
                        .hass=${this.hass}
                        .view=${this.settings}
                        .errors=${errors}
                        .busy=${this.busy}
                        @save=${this.saveTariff}
                    ></voltems-settings-tariff>
                </voltems-card>`;
            case "forecast":
                return html`<voltems-card .heading=${heading}>
                    <voltems-settings-forecast
                        .status=${this.status.get("forecast")}
                        .view=${this.settings}
                        .errors=${errors}
                        .busy=${this.busy}
                        @save=${this.saveForecast}
                    ></voltems-settings-forecast>
                </voltems-card>`;
            case "heating":
                // Two cards: heating saves with a reload, the rhythm at once (Store, D-134).
                return html`<voltems-card .heading=${t("settings.heating.title")}>
                        <voltems-settings-heating
                            .status=${this.status.get("heating")}
                            .hass=${this.hass}
                            .heating=${this.settings?.heating}
                            .errors=${errors}
                            .busy=${this.busy}
                            @save=${this.saveHeating}
                        ></voltems-settings-heating>
                    </voltems-card>
                    <voltems-card class="next-card" .heading=${t("settings.rhythm.title")}>
                        <voltems-settings-rhythm .hass=${this.hass}></voltems-settings-rhythm>
                    </voltems-card>`;
            case "profiles":
                // The button saves all four tabs, so it sits below the card (D-083).
                return html`<voltems-card .heading=${heading}>
                        <voltems-schedule-profiles
                            .view=${this.schedule}
                            .busy=${this.busy}
                            @save=${this.saveProfiles}
                            @dirty-changed=${(e: CustomEvent<{ dirty: boolean }>) => {
                                this.profilesDirty = e.detail.dirty;
                            }}
                        ></voltems-schedule-profiles>
                    </voltems-card>
                    <div class="below">
                        <voltems-save-status .status=${this.status.get("profiles")}></voltems-save-status>
                        <button
                            class="btn primary"
                            ?disabled=${
                                this.busy ||
                                (!this.profilesDirty && this.schedule?.profiles_saved !== false)
                            }
                            @click=${() =>
                                this.renderRoot
                                    .querySelector<VoltemsScheduleProfiles>(
                                        "voltems-schedule-profiles",
                                    )
                                    ?.save()}
                        >
                            ${t("schedule.profiles.save")}
                        </button>
                    </div>`;
            case "auto":
                return html`<voltems-card .heading=${t("settings.auto.title")}>
                    <voltems-settings-auto
                        .status=${this.status.get("auto")}
                        .settings=${this.auto?.settings}
                        .reserveAvailable=${this.auto?.reserve_available ?? false}
                        .stormActive=${this.auto?.storm_active ?? false}
                        .hass=${this.hass}
                        .busy=${this.busy}
                        @save=${this.saveAuto}
                    ></voltems-settings-auto>
                </voltems-card>`;
            case "notify":
                return html`<voltems-card .heading=${t("settings.notify.title")}>
                    <voltems-settings-notify
                        .status=${this.status.get("notify")}
                        .view=${this.notify}
                        .busy=${this.busy}
                        @save=${this.saveNotify}
                        @test=${this.testNotify}
                        @summary=${this.summaryNow}
                    ></voltems-settings-notify>
                    ${this.actions.render("notify", { busy: this.busy })}
                </voltems-card>`;
            case "backups":
                return html`<voltems-card .heading=${t("settings.backups.title")}>
                    <voltems-settings-backups
                        .backups=${this.backups}
                        .preview=${this.preview}
                        .busy=${this.busy}
                        .timeZone=${this.hass?.config?.time_zone}
                        @restore=${this.restore}
                        @export=${this.exportFile}
                        @import-preview=${(e: CustomEvent<{ payload: unknown }>) => void this.withBusy(() => this.importCommand(e.detail.payload, false))}
                        @import-apply=${(e: CustomEvent<{ payload: unknown }>) => void this.withBusy(() => this.importCommand(e.detail.payload, true))}
                    ></voltems-settings-backups>
                    ${this.actions.render("backups", { busy: this.busy })}
                </voltems-card>`;
            case "appearance":
                return html`<voltems-card .heading=${t("settings.appearance.title")}>
                    <voltems-settings-appearance></voltems-settings-appearance>
                </voltems-card>`;
            case "about":
                return html`<voltems-card .heading=${t("settings.about.title")}>
                    <voltems-settings-about .version=${this.version()}></voltems-settings-about>
                </voltems-card>`;
        }
    }

    static override styles = css`
        :host {
            display: block;
        }
        .group {
            margin: var(--vem-space-4) 0 var(--vem-space-2);
            font-size: 12px;
            font-weight: 600;
            letter-spacing: 0.04em;
            text-transform: uppercase;
            color: var(--vem-text-3);
        }
        .group:first-of-type {
            margin-top: var(--vem-space-1);
        }
        .list {
            border-radius: var(--vem-radius-card);
            background: var(--vem-surface-1);
            border: 1px solid var(--vem-border);
            overflow: hidden;
        }
        .row {
            display: flex;
            align-items: center;
            gap: var(--vem-space-3);
            width: 100%;
            padding: var(--vem-space-3) var(--vem-space-4);
            border: 0;
            border-top: 1px solid var(--vem-border);
            background: transparent;
            color: var(--vem-text);
            font: inherit;
            text-align: left;
            cursor: pointer;
        }
        .row:first-child {
            border-top: 0;
        }
        .row:hover {
            background: var(--vem-surface-2);
        }
        .row .icon {
            --vem-icon-size: 22px;
            color: var(--vem-accent);
        }
        .row .text {
            display: grid;
            flex: 1;
            min-width: 0;
        }
        .row .title {
            font-weight: 600;
        }
        .row .summary {
            font-size: 13px;
            color: var(--vem-text-2);
            overflow: hidden;
            text-overflow: ellipsis;
            white-space: nowrap;
        }
        .row .chevron {
            --vem-icon-size: 20px;
            color: var(--vem-text-3);
        }
        .next-card {
            display: block;
            margin-top: var(--vem-space-3);
        }
        .md {
            display: grid;
            grid-template-columns: minmax(260px, 1fr) minmax(0, 2fr);
            gap: var(--vem-space-4);
            align-items: start;
        }
        /* The detail starts level with the first list card (under the group heading). */
        .md-detail {
            margin-top: 28px;
        }
        .md-list {
            position: sticky;
            top: calc(var(--vem-header-height) + var(--vem-space-3));
        }
        .row.selected {
            background: var(--vem-surface-3);
            box-shadow: inset 3px 0 0 var(--vem-accent);
        }
        .back {
            display: inline-flex;
            align-items: center;
            gap: 2px;
            margin-bottom: var(--vem-space-2);
            padding: 4px 8px 4px 0;
            border: 0;
            background: transparent;
            color: var(--vem-accent);
            font: inherit;
            cursor: pointer;
        }
        .text {
            font-size: 14px;
        }
        .below {
            display: flex;
            align-items: center;
            justify-content: flex-end;
            gap: var(--vem-space-2);
            margin-top: var(--vem-space-3);
        }
        .btn.primary {
            background: var(--vem-accent);
            border-color: transparent;
            color: var(--vem-accent-contrast);
            font-weight: 600;
        }
        .btn[disabled] {
            opacity: 0.45;
            cursor: default;
        }
        .text-muted {
            margin-top: 0;
            font-size: 13px;
            color: var(--vem-text-2);
        }
        .btn {
            min-height: 40px;
            padding: 0 var(--vem-space-4);
            border-radius: var(--vem-radius-pill);
            border: 1px solid var(--vem-border);
            background: var(--vem-surface-3);
            color: var(--vem-text);
            font: inherit;
            cursor: pointer;
        }
        .center {
            text-align: center;
            color: var(--vem-text-2);
        }
        .note {
            margin: 0 0 var(--vem-space-3);
            padding: var(--vem-space-2) var(--vem-space-3);
            border-radius: var(--vem-radius-inner);
            background: var(--vem-surface-2);
            border: 1px solid var(--vem-border);
            font-size: 13px;
        }
        .note.error {
            border-left: 4px solid var(--vem-error);
        }
        .note.ok {
            border-left: 4px solid var(--vem-ok);
        }
        .note.action-error {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: var(--vem-space-2);
            margin: var(--vem-space-3) 0 0;
        }
        .btn.small {
            min-height: 32px;
            padding: 0 var(--vem-space-3);
            font-size: 13px;
        }
    `;
}

defineOnce("voltems-view-settings", VoltemsViewSettings);
