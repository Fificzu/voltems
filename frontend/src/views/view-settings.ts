import { mdiChevronLeft } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-icon";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { navigate } from "../lib/navigation";
import type { SaveStatusController } from "../lib/save-status";
import { THEME_EVENT } from "../lib/theme";
import { controls } from "../styles/controls";
import type {
    AutoResponse,
    BackupSummary,
    BatteryForm,
    NotifySettings,
    NotifyView,
    SettingsView,
} from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import type { VoltemsPayload } from "../types/payload";
import type { ScheduleView } from "../types/schedule";
import type { ProfilesSaveDetail, VoltemsScheduleProfiles } from "./schedule-profiles";
import { type ImportPreview, SettingsController } from "./settings-controller";
import "./settings-list";
import { SECTION_VIEWS, type SectionContext } from "./settings-section-views";
import { isSection, type SectionId } from "./settings-sections";

/**
 * Settings screen (D-080): installation (inverter, battery, tariff, PV forecast), AUTO,
 * notifications, backups. The data and commands live in SettingsController, each section's
 * content in SECTION_VIEWS; this element lays them out (list, or list and section side by side).
 */
export class VoltemsViewSettings extends LitElement {
    static override properties = {
        hass: { attribute: false },
        payload: { attribute: false },
        prefix: {},
        section: {},
        demo: { type: Boolean },
        wide: { state: true },
        profilesDirty: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare payload: VoltemsPayload | undefined;
    declare prefix: string;
    declare section: string | undefined;
    /** Simulator: the inverter mapping lives in HA, so no link to it (D-148). */
    declare demo: boolean;
    /** Desktop (>= 870 px): the list on the left, the open section beside it (17.11). */
    declare wide: boolean;
    declare profilesDirty: boolean;
    private readonly wideQuery = window.matchMedia("(min-width: 870px)");
    private readonly onWide = (): void => {
        this.wide = this.wideQuery.matches;
    };
    /** The appearance summary in the list follows a theme change at once. */
    private readonly onTheme = (): void => {
        this.requestUpdate();
    };
    private readonly data = new SettingsController(this, () => this.hass);
    private loaded = false;

    constructor() {
        super();
        this.hass = undefined;
        this.payload = undefined;
        this.prefix = "/voltems";
        this.section = undefined;
        this.demo = false;
        this.wide = this.wideQuery.matches;
        this.profilesDirty = false;
    }

    // What the backend said, read through the controller (tests and the summaries use it).
    get settings(): SettingsView | undefined {
        return this.data.settings;
    }
    get schedule(): ScheduleView | undefined {
        return this.data.schedule;
    }
    get auto(): AutoResponse | undefined {
        return this.data.auto;
    }
    get notify(): NotifyView | undefined {
        return this.data.notify;
    }
    get backups(): BackupSummary[] | undefined {
        return this.data.backups;
    }
    get errors(): SettingsController["errors"] {
        return this.data.errors;
    }
    get preview(): ImportPreview | undefined {
        return this.data.preview;
    }
    get message(): string {
        return this.data.message;
    }
    get busy(): boolean {
        return this.data.busy;
    }
    private get status(): SaveStatusController {
        return this.data.status;
    }

    override connectedCallback(): void {
        super.connectedCallback();
        this.wideQuery.addEventListener("change", this.onWide);
        this.onWide();
        window.addEventListener(THEME_EVENT, this.onTheme);
    }

    override disconnectedCallback(): void {
        this.wideQuery.removeEventListener("change", this.onWide);
        window.removeEventListener(THEME_EVENT, this.onTheme);
        super.disconnectedCallback();
    }

    protected override updated(): void {
        if (this.loaded || !this.hass || !this.payload?.configured) return;
        this.loaded = true;
        void this.data.load();
    }

    // Event handlers the forms call (kept as methods: tests drive them directly).
    private saveBattery(event: CustomEvent<BatteryForm>): void {
        this.data.saveBattery(event.detail);
    }

    private saveNotify(event: CustomEvent<NotifySettings>): void {
        this.data.saveNotify(event.detail);
    }

    private testNotify(): void {
        this.data.testNotify();
    }

    /** Saved profiles: the form takes the stored ones as its new starting point. */
    private async saveProfiles(detail: ProfilesSaveDetail): Promise<void> {
        if (!(await this.data.saveProfiles(detail))) return;
        await this.updateComplete;
        this.profilesElement()?.reset(true);
    }

    private profilesElement(): VoltemsScheduleProfiles | null {
        return this.renderRoot.querySelector<VoltemsScheduleProfiles>("voltems-schedule-profiles");
    }

    private open(section: SectionId | undefined): void {
        this.data.setMessage("");
        navigate(section ? `${this.prefix}/settings/${section}` : `${this.prefix}/settings`);
    }

    /** Integration version (configured payload only). */
    private version(): string | undefined {
        const p = this.payload;
        return p?.configured ? (p.version ?? undefined) : undefined;
    }

    private context(): SectionContext {
        return {
            data: this.data,
            hass: this.hass,
            demo: this.demo,
            version: this.version(),
            profilesDirty: this.profilesDirty,
            setProfilesDirty: (dirty) => {
                this.profilesDirty = dirty;
            },
            saveProfiles: (detail) => void this.saveProfiles(detail),
            profiles: () => this.profilesElement(),
        };
    }

    override render() {
        const p = this.payload;
        if (!p?.configured) {
            return html`<voltems-card><p class="center">${t(p ? "status.not_configured.body" : "status.connecting")}</p></voltems-card>`;
        }
        return html`${this.data.actions.render("load", { message: t("common.load_failed") })}
            ${this.message ? html`<p class="note ok" role="status">${this.message}</p>` : nothing}
            ${this.renderList()}`;
    }

    private renderRows(selected: SectionId | undefined) {
        return html`<voltems-settings-list
            .data=${this.data.data(this.version())}
            .selected=${selected}
            @section-open=${(e: CustomEvent<{ id: SectionId }>) => this.open(e.detail.id)}
        ></voltems-settings-list>`;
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
                                ? SECTION_VIEWS[section](this.context())
                                : html`<voltems-card><p class="center">${t("settings.pick")}</p></voltems-card>`
                        }
                    </div>
                </div>`;
        }
        if (section) {
            return html`<button class="back" @click=${() => this.open(undefined)}>
                    <voltems-icon .path=${mdiChevronLeft}></voltems-icon>${t("nav.settings")}
                </button>
                ${SECTION_VIEWS[section](this.context())}`;
        }
        return this.renderRows(undefined);
    }

    static override styles = [
        controls,
        css`
        :host {
            display: block;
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
        .text-muted {
            margin-top: 0;
            font-size: 13px;
            color: var(--vem-text-2);
        }
        .center {
            text-align: center;
            color: var(--vem-text-2);
        }
        /* controls' button in the screen's own text size (as before the shared styles). */
        .btn {
            font-size: inherit;
            font-weight: inherit;
        }
        /* controls' note, at the top of the screen and in the text colour. */
        .note {
            margin: 0 0 var(--vem-space-3);
            color: inherit;
        }
        .note.ok {
            border-left: 4px solid var(--vem-ok);
        }
        .note.action-error {
            margin: var(--vem-space-3) 0 0;
        }
    `,
    ];
}

defineOnce("voltems-view-settings", VoltemsViewSettings);
