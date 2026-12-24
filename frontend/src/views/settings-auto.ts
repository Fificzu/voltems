import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-overlay";
import { defineOnce } from "../define";
import "../components/voltems-entity-picker";
import "../components/voltems-save-status";
import "./settings-full-charge";
import type { SaveStatus } from "../components/voltems-save-status";
import { t } from "../i18n/i18n";
import { controls } from "../styles/controls";
import type {
    ArbitrageMode,
    AutoSettings,
    FullChargeStatus,
    StormCandidate,
    Strategy,
} from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import type { FullChargePatch } from "./settings-full-charge";

const STRATEGIES: Strategy[] = ["safety", "balanced", "max_profit"];
const ARBITRAGE: ArbitrageMode[] = ["off", "single", "full"];

/** AUTO strategy, arbitrage mode (explicit consent, D-088) and hysteresis; fires `save`. */
export class VoltemsSettingsAuto extends LitElement {
    static override properties = {
        settings: { attribute: false },
        reserveAvailable: { type: Boolean },
        stormActive: { type: Boolean },
        fullCharge: { attribute: false },
        fullPlanned: { attribute: false },
        hass: { attribute: false },
        busy: { type: Boolean },
        status: {},
        candidates: { state: true },
        draft: { state: true },
        confirmArbitrage: { state: true },
    };

    /** Mode waiting for the user's consent (selling grid energy). */
    private pendingArbitrage: ArbitrageMode = "off";

    declare settings: AutoSettings | undefined;
    declare reserveAvailable: boolean;
    declare stormActive: boolean;
    declare fullCharge: FullChargeStatus | null | undefined;
    /** Hold of the periodic full charge in the adopted plan. */
    declare fullPlanned: [string, string] | null | undefined;
    declare hass: HomeAssistant | undefined;
    declare busy: boolean;
    /** Result of the last save, shown left of the buttons. */
    declare status: SaveStatus;
    declare candidates: StormCandidate[] | undefined;
    declare draft: AutoSettings | undefined;
    declare confirmArbitrage: boolean;

    private chooseArbitrage(mode: ArbitrageMode): void {
        const current = this.draft?.arbitrage ?? "off";
        if (mode === "off" || current !== "off") {
            this.patch({ arbitrage: mode });
            return;
        }
        this.pendingArbitrage = mode; // turning it on from off needs consent
        this.confirmArbitrage = true;
    }

    /** Arbitrage modes, only with Max profit (D-088). */
    private renderArbitrage(d: AutoSettings) {
        const disabled = d.strategy !== "max_profit";
        return html`<div class="group">
            <span
                >${t("settings.auto.arbitrage")}
                <span class="hint">${t("settings.auto.arbitrage_hint")}</span></span
            >
            <div class="choices" role="radiogroup" aria-label=${t("settings.auto.arbitrage")}>
                ${ARBITRAGE.map(
                    (m) => html`<button
                        type="button"
                        role="radio"
                        class=${m === "off" ? "" : "warn"}
                        ?disabled=${disabled}
                        aria-checked=${d.arbitrage === m ? "true" : "false"}
                        @click=${() => this.chooseArbitrage(m)}
                    >
                        <strong>${t(`settings.auto.arbitrage_mode.${m}`)}</strong>
                        <span>${t(`settings.auto.arbitrage_mode_hint.${m}`)}</span>
                    </button>`,
                )}
            </div>
        </div>`;
    }

    constructor() {
        super();
        this.settings = undefined;
        this.reserveAvailable = false;
        this.stormActive = false;
        this.fullCharge = undefined;
        this.fullPlanned = undefined;
        this.hass = undefined;
        this.busy = false;
        this.status = "";
        this.candidates = undefined;
        this.draft = undefined;
        this.confirmArbitrage = false;
    }

    protected override willUpdate(changed: Map<string, unknown>): void {
        if (changed.has("settings") && this.settings) this.draft = { ...this.settings };
        if (changed.has("hass") && this.hass && this.candidates === undefined) {
            void this.loadCandidates(this.hass);
        }
    }

    private async loadCandidates(hass: HomeAssistant): Promise<void> {
        this.candidates = [];
        try {
            const result = await hass.connection.sendMessagePromise<{
                candidates: StormCandidate[];
            }>({ type: "voltems/auto/storm_candidates" });
            this.candidates = result.candidates;
        } catch (err) {
            console.error("[voltems] storm candidates failed", err);
        }
    }

    /** Storm / blackout reserve (D-146): an on/off alert raises the floor of every hour. */
    private renderStorm(d: AutoSettings) {
        // Stacked: entity names are long, a select beside its label grew wider than the card.
        return html`<div class="stacked">
                <span>${t("settings.auto.storm")}</span>
                <voltems-entity-picker
                    .options=${this.candidates ?? []}
                    .value=${d.storm_entity}
                    .label=${t("settings.auto.storm")}
                    .offLabel=${t("settings.auto.storm_off")}
                    @change=${(e: CustomEvent<{ value: string | null }>) =>
                        this.patch({ storm_entity: e.detail.value })}
                ></voltems-entity-picker>
                <span class="hint">${t("settings.auto.storm_hint")}</span>
            </div>
            ${
                d.storm_entity
                    ? html`<label class="field">
                              <span
                                  >${t("settings.auto.storm_soc")}
                                  <span class="hint"
                                      >${
                                          this.stormActive &&
                                          d.storm_entity === this.settings?.storm_entity
                                              ? t("settings.auto.storm_now_on")
                                              : t("settings.auto.storm_now_off")
                                      }</span
                                  ></span
                              >
                              <span class="num">
                                  <input
                                      type="number"
                                      min="0"
                                      max="100"
                                      step="5"
                                      .value=${String(d.storm_reserve_soc)}
                                      @change=${(e: Event) => {
                                          const n = Number((e.target as HTMLInputElement).value);
                                          if (Number.isFinite(n) && n >= 0 && n <= 100)
                                              this.patch({ storm_reserve_soc: Math.round(n) });
                                      }}
                                  />
                                  <span class="unit">%</span>
                              </span>
                          </label>`
                    : nothing
            }`;
    }

    private patch(changes: Partial<AutoSettings>): void {
        if (this.draft) this.draft = { ...this.draft, ...changes };
    }

    private save(): void {
        this.dispatchEvent(
            new CustomEvent("save", { detail: this.draft, bubbles: true, composed: true }),
        );
    }

    /**
     * Whether AUTO also keeps the Sell profile's price threshold (D-165). Only strategies that
     * sell; off, the planner weighs each sale itself (D-162).
     */
    private renderSellThreshold(d: AutoSettings) {
        if (d.strategy !== "max_profit") return nothing;
        return html`<label class="field">
            <span
                >${t("settings.auto.sell_threshold")}
                <span class="hint">${t("settings.auto.sell_threshold_hint")}</span></span
            >
            <input
                type="checkbox"
                .checked=${d.sell_threshold ?? false}
                @change=${(e: Event) =>
                    this.patch({ sell_threshold: (e.target as HTMLInputElement).checked })}
            />
        </label>`;
    }

    /** Cheap-day reserve (D-086): SOC kept on days wholly in the cheapest zone. */
    private renderReserve(d: AutoSettings) {
        // A label: the whole row toggles, not only the 20 px box.
        return html`<label class="field">
                <span
                    >${t("settings.auto.reserve")}
                    <span class="hint">${t("settings.auto.reserve_hint")}</span></span
                >
                <input
                    type="checkbox"
                    .checked=${d.reserve_enabled}
                    @change=${(e: Event) =>
                        this.patch({ reserve_enabled: (e.target as HTMLInputElement).checked })}
                />
            </label>
            ${
                d.reserve_enabled
                    ? html`<label class="field">
                              <span>${t("settings.auto.reserve_soc")}</span>
                              <span class="num">
                                  <input
                                      type="number"
                                      min="0"
                                      max="100"
                                      step="5"
                                      .value=${String(d.reserve_soc)}
                                      @change=${(e: Event) => {
                                          const n = Number((e.target as HTMLInputElement).value);
                                          if (Number.isFinite(n) && n >= 0 && n <= 100)
                                              this.patch({ reserve_soc: Math.round(n) });
                                      }}
                                  />
                                  <span class="unit">%</span>
                              </span>
                          </label>
                          <label class="field">
                              <span
                                  >${t("settings.auto.reserve_ready")}
                                  <span class="hint">${t("settings.auto.reserve_ready_hint")}</span></span
                              >
                              <select
                                  @change=${(e: Event) =>
                                      this.patch({
                                          reserve_ready_hour: Number(
                                              (e.target as HTMLSelectElement).value,
                                          ),
                                      })}
                              >
                                  ${Array.from({ length: 13 }, (_, h) => h).map(
                                      (h) =>
                                          html`<option value=${h} ?selected=${h === d.reserve_ready_hour}>
                                              ${h === 0 ? t("settings.auto.reserve_midnight") : `${String(h).padStart(2, "0")}:00`}
                                          </option>`,
                                  )}
                              </select>
                          </label>`
                    : nothing
            }`;
    }

    override render() {
        const d = this.draft;
        if (!d) return nothing;
        const changed = JSON.stringify(d) !== JSON.stringify(this.settings);
        return html`<p class="small muted">${t("settings.auto.intro")}</p>
            <div class="choices" role="radiogroup" aria-label=${t("settings.auto.title")}>
                ${STRATEGIES.map(
                    (s) => html`<button
                        type="button"
                        role="radio"
                        aria-checked=${d.strategy === s ? "true" : "false"}
                        @click=${() => this.patch({ strategy: s })}
                    >
                        <strong>${t(`settings.auto.strategy.${s}`)}</strong>
                        <span>${t(`settings.auto.strategy_hint.${s}`)}</span>
                    </button>`,
                )}
            </div>
            ${this.renderArbitrage(d)}
            ${this.renderSellThreshold(d)}
            <label class="field">
                <span
                    >${t("settings.auto.hysteresis")}
                    <span class="hint">${t("settings.auto.hysteresis_hint")}</span></span
                >
                <span class="num">
                    <input
                        type="number"
                        min="0"
                        max="100"
                        step="0.05"
                        .value=${d.hysteresis_pln.toFixed(2)}
                        @change=${(e: Event) => {
                            const n = Number(
                                (e.target as HTMLInputElement).value.replace(",", "."),
                            );
                            if (Number.isFinite(n) && n >= 0) this.patch({ hysteresis_pln: n });
                        }}
                    />
                    <span class="unit">${t("format.currency")}</span>
                </span>
            </label>
            ${this.reserveAvailable ? this.renderReserve(d) : nothing}
            <voltems-settings-full-charge
                .draft=${d}
                .saved=${this.settings}
                .status=${this.fullCharge}
                .planned=${this.fullPlanned}
                .timeZone=${this.hass?.config?.time_zone}
                @patch=${(e: CustomEvent<FullChargePatch>) => this.patch(e.detail)}
            ></voltems-settings-full-charge>
            ${this.renderStorm(d)}
            <div class="actions end">
                <voltems-save-status .status=${this.status}></voltems-save-status>
                <button type="button" class="btn primary" ?disabled=${!changed || this.busy} @click=${this.save}>
                    ${t("settings.save")}
                </button>
            </div>
            <voltems-overlay
                variant="modal"
                heading=${t("settings.auto.arbitrage_confirm_title")}
                .open=${this.confirmArbitrage}
                @closed=${() => {
                    this.confirmArbitrage = false;
                }}
            >
                <p class="note warn">${t("settings.auto.arbitrage_confirm")}</p>
                <div class="actions end">
                    <button type="button" class="btn" @click=${() => {
                        this.confirmArbitrage = false;
                    }}>
                        ${t("settings.cancel")}
                    </button>
                    <button
                        type="button"
                        class="btn primary"
                        @click=${() => {
                            this.patch({ arbitrage: this.pendingArbitrage });
                            this.confirmArbitrage = false;
                        }}
                    >
                        ${t("settings.auto.arbitrage_enable")}
                    </button>
                </div>
            </voltems-overlay>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .actions {
                margin-top: var(--vem-space-4);
            }
            .small {
                font-size: 13px;
            }
            .muted {
                color: var(--vem-text-2);
            }
            .choices {
                display: grid;
                gap: var(--vem-space-2);
                margin: var(--vem-space-3) 0;
            }
            .choices button {
                display: grid;
                gap: 2px;
                text-align: left;
                padding: var(--vem-space-2) var(--vem-space-3);
                border-radius: var(--vem-radius-inner);
                border: 1px solid var(--vem-border);
                background: var(--vem-surface-2);
                color: var(--vem-text);
                font: inherit;
                cursor: pointer;
            }
            .choices button span {
                font-size: 12px;
                color: var(--vem-text-2);
            }
            .choices button[aria-checked="true"] {
                border-color: var(--vem-accent);
                background: color-mix(in srgb, var(--vem-accent) 12%, transparent);
            }
            input[type="checkbox"] {
                width: 20px;
                height: 20px;
                accent-color: var(--vem-accent);
            }
            .choices button:disabled {
                opacity: 0.5;
                cursor: default;
            }
            .choices button.warn[aria-checked="true"] {
                border-color: var(--vem-warning);
                background: color-mix(in srgb, var(--vem-warning) 12%, transparent);
            }
            .group {
                margin-top: var(--vem-space-3);
            }
            .stacked {
                display: grid;
                gap: 6px;
                padding: var(--vem-space-2) 0;
                border-bottom: 1px solid var(--vem-border);
            }
            .stacked .hint {
                font-size: 12px;
                color: var(--vem-text-3);
            }
            .group .hint {
                display: block;
                font-size: 12px;
                color: var(--vem-text-2);
            }
        `,
    ];
}

defineOnce("voltems-settings-auto", VoltemsSettingsAuto);
