import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import "../components/voltems-save-status";
import type { SaveStatus } from "../components/voltems-save-status";
import { t } from "../i18n/i18n";
import { formatNumber } from "../lib/format";
import { controls } from "../styles/controls";
import type { HeatingForm, TemperatureCandidate, TemperatureCandidates } from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import { settingsForm } from "./settings-form";

const NONE = "";
const OPEN_METEO = "open_meteo";

/** "Ariston Outside temp · 3,0 °C" (the current value helps to tell outdoor from indoor). */
function candidateLabel(c: TemperatureCandidate): string {
    if (c.entity_id === OPEN_METEO) return t("settings.heating.open_meteo");
    const value = c.value === null ? "" : ` · ${formatNumber(c.value, 1)} °C`;
    return `${c.name}${value}`;
}

/**
 * Electric heating and the outdoor temperature sources (D-133): a measured temperature (sensor
 * with statistics or a weather entity) and an hourly forecast (weather entity); fires `save`.
 */
export class VoltemsSettingsHeating extends LitElement {
    static override properties = {
        hass: { attribute: false },
        heating: { attribute: false },
        errors: { attribute: false },
        busy: { type: Boolean },
        status: {},
        draft: { state: true },
        candidates: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare heating: HeatingForm | null | undefined;
    declare errors: Record<string, string>;
    declare busy: boolean;
    /** Result of the last save, shown left of the buttons. */
    declare status: SaveStatus;
    declare draft: HeatingForm;
    declare candidates: TemperatureCandidates | undefined;

    constructor() {
        super();
        this.errors = {};
        this.busy = false;
        this.status = "";
        this.draft = { electric: false, measure: null, forecast: null };
        this.candidates = undefined;
    }

    override connectedCallback(): void {
        super.connectedCallback();
        void this.load();
    }

    protected override willUpdate(changed: Map<string, unknown>): void {
        if (changed.has("heating") && this.heating) this.draft = { ...this.heating };
    }

    private async load(): Promise<void> {
        try {
            const found = await this.hass?.connection.sendMessagePromise<TemperatureCandidates>({
                type: "voltems/settings/temperature_candidates",
            });
            if (!found) return;
            this.candidates = found;
            // Nothing chosen yet: start from VoltEMS's suggestion.
            this.draft = {
                ...this.draft,
                measure: this.draft.measure ?? found.suggested.measure,
                forecast: this.draft.forecast ?? found.suggested.forecast,
            };
        } catch (err) {
            console.error("[voltems] settings/temperature_candidates failed", err);
            this.candidates = {
                measure: [],
                forecast: [],
                suggested: { measure: null, forecast: null },
            };
        }
    }

    private patch(changes: Partial<HeatingForm>): void {
        this.draft = { ...this.draft, ...changes };
    }

    private save(): void {
        this.dispatchEvent(
            new CustomEvent("save", { detail: { ...this.draft }, bubbles: true, composed: true }),
        );
    }

    private renderSelect(key: "measure" | "forecast", options: TemperatureCandidate[]) {
        const value = this.draft[key];
        return html`<label class="stacked ${key}">
            <span>${t(`settings.heating.${key}`)}</span>
            <select
                ?disabled=${!this.candidates}
                @change=${(e: Event) => {
                    const chosen = (e.target as HTMLSelectElement).value;
                    this.patch({ [key]: chosen === NONE ? null : chosen });
                }}
            >
                <option value=${NONE} ?selected=${value === null}>
                    ${t(this.candidates ? "settings.heating.none" : "settings.tariff.loading")}
                </option>
                ${options.map(
                    (c) =>
                        html`<option value=${c.entity_id} ?selected=${c.entity_id === value}>
                            ${candidateLabel(c)}
                        </option>`,
                )}
            </select>
            <span class="hint">${t(`settings.heating.${key}_hint`)}</span>
            ${
                this.errors[key]
                    ? html`<span class="error">${t(`settings.errors.${this.errors[key]}`)}</span>`
                    : nothing
            }
        </label>`;
    }

    override render() {
        const c = this.candidates;
        return html`<p class="intro">${t("settings.heating.intro")}</p>
            <label class="check">
                <input
                    type="checkbox"
                    .checked=${this.draft.electric}
                    @change=${(e: Event) =>
                        this.patch({ electric: (e.target as HTMLInputElement).checked })}
                />
                ${t("settings.heating.electric")}
            </label>
            ${this.renderSelect("measure", c?.measure ?? [])}
            ${this.renderSelect("forecast", c?.forecast ?? [])}
            ${
                this.draft.measure === OPEN_METEO || this.draft.forecast === OPEN_METEO
                    ? html`<p class="intro">${t("settings.heating.open_meteo_note")}</p>`
                    : nothing
            }
            <div class="actions end">
                <voltems-save-status .status=${this.status}></voltems-save-status>
                <button type="button" class="btn primary" ?disabled=${this.busy} @click=${this.save}>
                    ${t("settings.save")}
                </button>
            </div>`;
    }

    static override styles = [
        controls,
        settingsForm,
        css`
            .check {
                display: flex;
                align-items: center;
                gap: var(--vem-space-2);
                margin: var(--vem-space-2) 0 var(--vem-space-3);
            }
            .check input {
                width: 18px;
                height: 18px;
                accent-color: var(--vem-accent);
            }
        `,
    ];
}

defineOnce("voltems-settings-heating", VoltemsSettingsHeating);
