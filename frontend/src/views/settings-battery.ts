import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import "../components/voltems-save-status";
import type { SaveStatus } from "../components/voltems-save-status";
import { t } from "../i18n/i18n";
import { formatNumber } from "../lib/format";
import { controls } from "../styles/controls";
import type { BatteryForm } from "../types/admin";
import { settingsForm } from "./settings-form";

type WearMode = "price" | "manual";

const DEFAULT_CYCLES = 6000;
const DEFAULT_SELL_MARGIN = 0.3;
const DEFAULT_DEPOSIT = 0.8;

/** Number from an input ("12,5" allowed); null when empty or not a number. */
export function parseNumber(value: string): number | null {
    const text = value.trim().replace(",", ".");
    if (text === "") return null;
    const n = Number(text);
    return Number.isFinite(n) ? n : null;
}

/** Battery capacity, reserve SOC and wear cost (from the battery price or by hand); fires `save`. */
export class VoltemsSettingsBattery extends LitElement {
    static override properties = {
        battery: { attribute: false },
        socMin: { type: Number },
        errors: { attribute: false },
        busy: { type: Boolean },
        status: {},
        draft: { state: true },
        mode: { state: true },
    };

    declare battery: BatteryForm | null | undefined;
    declare socMin: number;
    declare errors: Record<string, string>;
    declare busy: boolean;
    /** Result of the last save, shown left of the button (setup screen). */
    declare status: SaveStatus;
    declare draft: BatteryForm;
    declare mode: WearMode;

    constructor() {
        super();
        this.battery = undefined;
        this.socMin = 10;
        this.errors = {};
        this.busy = false;
        this.status = "";
        this.draft = {
            capacity_kwh: 0,
            reserve_soc: 20,
            wear_cost_pln_kwh: null,
            price_pln: null,
            cycles: DEFAULT_CYCLES,
            sell_margin_pln_kwh: DEFAULT_SELL_MARGIN,
            deposit_auto: true,
            deposit_value: DEFAULT_DEPOSIT,
        };
        this.mode = "price";
    }

    protected override willUpdate(changed: Map<string, unknown>): void {
        if (changed.has("battery") && this.battery) {
            this.draft = { ...this.battery };
            this.mode = this.battery.price_pln ? "price" : "manual";
        }
    }

    private patch(changes: Partial<BatteryForm>): void {
        this.draft = { ...this.draft, ...changes };
    }

    /** Wear cost the backend will compute from the price (same formula, rounded for display). */
    private computedWear(): number | null {
        const d = this.draft;
        if (!d.price_pln || !d.capacity_kwh || !d.cycles) return null;
        return d.price_pln / (d.capacity_kwh * d.cycles);
    }

    private save(): void {
        const d = this.draft;
        const detail =
            this.mode === "price" ? { ...d, wear_cost_pln_kwh: null } : { ...d, price_pln: null };
        this.dispatchEvent(new CustomEvent("save", { detail, bubbles: true, composed: true }));
    }

    private numberField(
        key: keyof BatteryForm,
        unit: string,
        options: { step?: string; min?: number; max?: number } = {},
    ) {
        const value = this.draft[key];
        return html`<label class="field">
            <span
                >${t(`settings.battery.${key}`)}
                <span class="hint">${t(`settings.battery.${key}_hint`)}</span>
                ${
                    this.errors[key]
                        ? html`<span class="error">${t(`settings.errors.${this.errors[key]}`)}</span>`
                        : nothing
                }</span
            >
            <span class="num">
                <input
                    type="text"
                    inputmode="decimal"
                    .value=${value === null || value === undefined ? "" : String(value).replace(".", ",")}
                    min=${options.min ?? nothing}
                    max=${options.max ?? nothing}
                    @change=${(e: Event) => {
                        const n = parseNumber((e.target as HTMLInputElement).value);
                        this.patch({ [key]: n } as Partial<BatteryForm>);
                    }}
                />
                <span class="unit">${unit}</span>
            </span>
        </label>`;
    }

    /** Deposit value (D-131): by season, or typed in when the box is cleared. */
    private renderDeposit() {
        // Stacked: the long hint and the checkbox label do not fit beside each other at 380 px.
        return html`<div class="stacked deposit">
                <span>${t("settings.battery.deposit")}</span>
                <span class="hint">${t("settings.battery.deposit_hint")}</span>
                <label class="check">
                    <input
                        type="checkbox"
                        .checked=${this.draft.deposit_auto}
                        @change=${(e: Event) =>
                            this.patch({ deposit_auto: (e.target as HTMLInputElement).checked })}
                    />
                    ${t("settings.battery.deposit_auto")}
                </label>
            </div>
            ${this.draft.deposit_auto ? nothing : this.numberField("deposit_value", "", { min: 0, max: 1 })}`;
    }

    override render() {
        const wear = this.computedWear();
        return html`<p class="intro">${t("settings.battery.intro")}</p>
            ${this.numberField("capacity_kwh", "kWh")}
            ${this.numberField("reserve_soc", "%", { min: this.socMin, max: 100 })}
            <div class="field wear">
                <span>${t("settings.battery.wear")}<span class="hint">${t("settings.battery.wear_hint")}</span></span>
                <span class="toggle" role="radiogroup" aria-label=${t("settings.battery.wear")}>
                    ${(["price", "manual"] as WearMode[]).map(
                        (m) => html`<button
                            type="button"
                            role="radio"
                            aria-checked=${this.mode === m ? "true" : "false"}
                            @click=${() => {
                                this.mode = m;
                            }}
                        >
                            ${t(`settings.battery.wear_mode.${m}`)}
                        </button>`,
                    )}
                </span>
            </div>
            ${
                this.mode === "price"
                    ? html`${this.numberField("price_pln", t("format.currency"))} ${this.numberField("cycles", "")}
                          <p class="calc">
                              ${t("settings.battery.wear_computed", {
                                  value: formatNumber(wear, 3),
                              })}
                          </p>`
                    : this.numberField("wear_cost_pln_kwh", t("format.price_unit"))
            }
            ${this.numberField("sell_margin_pln_kwh", t("format.price_unit"), { min: 0, max: 5 })}
            ${this.renderDeposit()}
            ${this.errors.base ? html`<p class="note error">${t(`settings.errors.${this.errors.base}`)}</p>` : nothing}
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
            .toggle {
                display: inline-flex;
                border: 1px solid var(--vem-border);
                border-radius: var(--vem-radius-pill);
                overflow: hidden;
                flex: none;
            }
            .toggle button {
                font: inherit;
                font-size: 13px;
                padding: 6px 12px;
                border: 0;
                background: transparent;
                color: var(--vem-text-2);
                cursor: pointer;
            }
            .toggle button[aria-checked="true"] {
                background: var(--vem-surface-3);
                color: var(--vem-text);
                font-weight: 600;
            }
            .check {
                display: flex;
                align-items: center;
                gap: var(--vem-space-2);
                font-size: 13px;
            }
            .check input {
                width: 18px;
                height: 18px;
                accent-color: var(--vem-accent);
            }
            .calc {
                margin: var(--vem-space-2) 0 0;
                font-size: 13px;
                color: var(--vem-text-2);
            }
        `,
    ];
}

defineOnce("voltems-settings-battery", VoltemsSettingsBattery);
