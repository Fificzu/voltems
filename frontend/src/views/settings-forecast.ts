import { html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import "../components/voltems-save-status";
import type { SaveStatus } from "../components/voltems-save-status";
import { t } from "../i18n/i18n";
import { controls } from "../styles/controls";
import type { SettingsView } from "../types/admin";
import { parseNumber } from "./settings-battery";
import { settingsForm } from "./settings-form";

export interface ForecastDraft {
    api_key: string;
    daily_budget: number;
    disable: boolean;
}

const DEFAULT_BUDGET = 10;

/**
 * Solcast PV forecast: write-only key (an empty field keeps the stored one, D-047), daily request
 * budget, switching it off. Optional: without it the planner assumes no PV. Fires `save`.
 */
export class VoltemsSettingsForecast extends LitElement {
    static override properties = {
        view: { attribute: false },
        errors: { attribute: false },
        busy: { type: Boolean },
        status: {},
        key: { state: true },
        budget: { state: true },
    };

    declare view: SettingsView | undefined;
    declare errors: Record<string, string>;
    declare busy: boolean;
    /** Result of the last save, shown left of the button (setup screen). */
    declare status: SaveStatus;
    declare key: string;
    declare budget: number;

    constructor() {
        super();
        this.view = undefined;
        this.errors = {};
        this.busy = false;
        this.status = "";
        this.key = "";
        this.budget = DEFAULT_BUDGET;
    }

    protected override willUpdate(changed: Map<string, unknown>): void {
        if (changed.has("view") && this.view) {
            this.budget = this.view.solcast.daily_budget ?? DEFAULT_BUDGET;
            this.key = "";
        }
    }

    private fire(disable: boolean): void {
        const detail: ForecastDraft = { api_key: this.key, daily_budget: this.budget, disable };
        this.dispatchEvent(new CustomEvent("save", { detail, bubbles: true, composed: true }));
    }

    override render() {
        const v = this.view;
        if (!v) return nothing;
        const s = v.solcast;
        const max = v.max_daily_budget;
        return html`<p class="intro">${t("settings.forecast.intro")}</p>
            <p class="note">
                ${
                    s.configured
                        ? t("settings.forecast.configured", { sites: s.sites.join(", ") })
                        : t("settings.forecast.not_configured")
                }
            </p>
            <label class="stacked">
                <span>${t("settings.forecast.api_key")}</span>
                <input
                    class="text"
                    type="password"
                    autocomplete="off"
                    .value=${this.key}
                    placeholder=${s.configured ? t("settings.forecast.api_key_keep") : ""}
                    @input=${(e: Event) => {
                        this.key = (e.target as HTMLInputElement).value;
                    }}
                />
                <span class="hint">${t("settings.forecast.api_key_hint")}</span>
            </label>
            <label class="field">
                <span>${t("settings.forecast.budget")}<span class="hint">${t("settings.forecast.budget_hint", { max })}</span></span>
                <span class="num">
                    <input
                        type="text"
                        inputmode="numeric"
                        .value=${String(this.budget)}
                        @change=${(e: Event) => {
                            const n = parseNumber((e.target as HTMLInputElement).value);
                            if (n !== null) this.budget = Math.round(n);
                        }}
                    />
                    <span class="unit">${t("settings.forecast.per_day")}</span>
                </span>
            </label>
            ${this.errors.base ? html`<p class="note error">${t(`settings.errors.${this.errors.base}`)}</p>` : nothing}
            <div class="actions end">
                <voltems-save-status .status=${this.status}></voltems-save-status>
                ${
                    s.configured
                        ? html`<button type="button" class="btn" ?disabled=${this.busy} @click=${() => this.fire(true)}>
                              ${t("settings.forecast.disable")}
                          </button>`
                        : nothing
                }
                <button
                    type="button"
                    class="btn primary"
                    ?disabled=${this.busy || (!s.configured && this.key.trim() === "")}
                    @click=${() => this.fire(false)}
                >
                    ${t("settings.save")}
                </button>
            </div>`;
    }

    static override styles = [controls, settingsForm];
}

defineOnce("voltems-settings-forecast", VoltemsSettingsForecast);
