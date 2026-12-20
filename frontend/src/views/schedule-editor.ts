import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-segmented";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { isReserveTopUp, MODES } from "../lib/schedule";
import { controls } from "../styles/controls";
import type { HourSetting, Mode, Profiles, PvExport, ScheduleView } from "../types/schedule";

type NumberKey =
    | "tou_soc"
    | "charge_current_a"
    | "discharge_current_a"
    | "export_limit_w"
    | "min_sell_price"
    | "grid_charge_current_a"
    | "sell_stop_soc";

/** Keys that may be empty (null). */
const NULLABLE: ReadonlySet<NumberKey> = new Set([
    "min_sell_price",
    "grid_charge_current_a",
    "sell_stop_soc",
]);

/**
 * Form for one hour setting (also used for bulk edits and mode profiles). Controlled: every
 * edit fires `value-changed` with the new setting; the parent owns the value. Choosing another
 * mode copies that mode's profile (D-060).
 */
export class VoltemsHourEditor extends LitElement {
    static override properties = {
        value: { attribute: false },
        profiles: { attribute: false },
        limits: { attribute: false },
        fixedMode: { type: Boolean },
        reserveSoc: { type: Number },
    };

    declare value: HourSetting | undefined;
    declare profiles: Profiles | undefined;
    /** Battery reserve: a grid charge up to it only tops the battery up (D-100). */
    declare reserveSoc: number | undefined;
    declare limits: ScheduleView["limits"] | undefined;
    declare fixedMode: boolean;

    constructor() {
        super();
        this.value = undefined;
        this.profiles = undefined;
        this.limits = undefined;
        this.fixedMode = false;
        this.reserveSoc = undefined;
    }

    private emit(value: HourSetting): void {
        this.value = value;
        this.dispatchEvent(
            new CustomEvent("value-changed", { detail: { value }, bubbles: true, composed: true }),
        );
    }

    private patch(changes: Partial<HourSetting>): void {
        if (this.value) this.emit({ ...this.value, ...changes });
    }

    private setMode(mode: Mode): void {
        const profile = this.profiles?.[mode];
        if (profile) this.emit({ ...profile });
        else this.patch({ mode });
    }

    private onNumber(key: NumberKey, event: Event): void {
        const raw = (event.target as HTMLInputElement).value.trim().replace(",", ".");
        if (raw === "") {
            if (NULLABLE.has(key)) this.patch({ [key]: null });
            return;
        }
        const value = Number(raw);
        if (Number.isFinite(value)) this.patch({ [key]: value });
    }

    private number(
        key: NumberKey,
        label: string,
        unit: string,
        opts: {
            min?: number;
            max?: number | null | undefined;
            step?: number;
            hint?: string;
        } = {},
    ) {
        const value = this.value?.[key];
        return html`<label class="field">
            <span>${label}${opts.hint ? html`<span class="hint">${opts.hint}</span>` : nothing}</span>
            <span class="num">
                <input
                    type="number"
                    inputmode="decimal"
                    min=${opts.min ?? nothing}
                    max=${opts.max ?? nothing}
                    step=${opts.step ?? 1}
                    .value=${value == null ? "" : key === "min_sell_price" ? value.toFixed(2) : String(value)}
                    @change=${(e: Event) => this.onNumber(key, e)}
                />
                <span class="unit">${unit}</span>
            </span>
        </label>`;
    }

    private segmented<T extends string>(
        label: string,
        options: { value: T; label: string }[],
        value: T,
        onChange: (value: T) => void,
        column = false,
    ) {
        return html`<div class="field ${column ? "column" : ""}">
            <span>${label}</span>
            <voltems-segmented
                small
                .label=${label}
                .options=${options}
                .value=${value}
                @value-changed=${(e: CustomEvent<{ value: T }>) => {
                    e.stopPropagation();
                    onChange(e.detail.value);
                }}
            ></voltems-segmented>
        </div>`;
    }

    private renderModeFields(v: HourSetting) {
        const limits = this.limits;
        const soc = { min: limits?.soc_min ?? 0, max: limits?.soc_max ?? 100 };
        if (v.mode === "charge") {
            const topUp =
                this.reserveSoc !== undefined &&
                isReserveTopUp(v, this.reserveSoc, limits?.soc_min ?? 0);
            return html`${this.number("tou_soc", t("schedule.editor.tou_soc_charge"), "%", soc)}
                ${
                    topUp
                        ? html`<p class="topup-note">
                              ${t("schedule.topup.editor", {
                                  soc: Math.max(this.reserveSoc ?? 0, limits?.soc_min ?? 0),
                              })}
                          </p>`
                        : nothing
                }
                ${this.segmented(
                    t("schedule.editor.grid_charge"),
                    [
                        { value: "yes", label: t("schedule.editor.yes") },
                        { value: "no", label: t("schedule.editor.no") },
                    ],
                    v.grid_charge ? "yes" : "no",
                    (value) => this.patch({ grid_charge: value === "yes" }),
                )}
                ${
                    v.grid_charge
                        ? this.number(
                              "grid_charge_current_a",
                              t("schedule.editor.grid_charge_current"),
                              "A",
                              { min: 0, max: limits?.grid_charge_current_max_a },
                          )
                        : nothing
                }
                ${this.renderPvExport(v)}`;
        }
        if (v.mode === "sell") {
            return html`${this.number("tou_soc", t("schedule.editor.tou_soc_sell"), "%", {
                ...soc,
                hint: t("schedule.editor.tou_soc_sell_hint"),
            })}
                ${this.number("sell_stop_soc", t("schedule.editor.sell_stop_soc"), "%", soc)}
                ${this.number("export_limit_w", t("schedule.editor.export_limit"), "W", {
                    min: 0,
                    max: limits?.export_limit_max_w,
                    step: 100,
                })}
                ${this.number(
                    "min_sell_price",
                    t("schedule.editor.min_price_sell"),
                    t("format.currency"),
                    {
                        min: 0,
                        step: 0.01,
                        hint: t("schedule.editor.min_price_sell_hint"),
                    },
                )}`;
        }
        return html`${this.number("tou_soc", t("schedule.editor.tou_soc_normal"), "%", {
            ...soc,
            hint: t("schedule.editor.tou_soc_normal_hint"),
        })}
            ${this.renderPvExport(v)}`;
    }

    private renderPvExport(v: HourSetting) {
        const options = (["by_price", "always", "never"] as const).map((value) => ({
            value,
            label: t(`schedule.editor.pv_export_option.${value}`),
        }));
        return html`${this.segmented<PvExport>(
            t("schedule.editor.pv_export"),
            options,
            v.pv_export,
            (value) => this.patch({ pv_export: value }),
            true,
        )}
        ${
            v.pv_export === "by_price"
                ? this.number(
                      "min_sell_price",
                      t("schedule.editor.min_price_export"),
                      t("format.currency"),
                      {
                          min: 0,
                          step: 0.01,
                      },
                  )
                : nothing
        }`;
    }

    override render() {
        const v = this.value;
        if (!v) return nothing;
        const limits = this.limits;
        return html`
            ${
                this.fixedMode
                    ? nothing
                    : html`<div class="modes" role="radiogroup" aria-label=${t("schedule.editor.mode")}>
                          ${MODES.map(
                              (mode) => html`<button
                                  type="button"
                                  role="radio"
                                  class="mode m-${mode}"
                                  aria-checked=${v.mode === mode ? "true" : "false"}
                                  @click=${() => this.setMode(mode)}
                              >
                                  ${t(`schedule.mode_short.${mode}`)}
                              </button>`,
                          )}
                      </div>
                      <p class="hint">${t(`schedule.mode_hint.${v.mode}`)}</p>`
            }
            ${this.renderModeFields(v)}
            <details>
                <summary>${t("schedule.editor.advanced")}</summary>
                ${this.number("charge_current_a", t("schedule.editor.charge_current"), "A", {
                    min: 0,
                    max: limits?.charge_current_max_a,
                })}
                ${this.number("discharge_current_a", t("schedule.editor.discharge_current"), "A", {
                    min: 0,
                    max: limits?.discharge_current_max_a,
                })}
                ${
                    v.mode === "sell"
                        ? nothing
                        : this.number("export_limit_w", t("schedule.editor.export_limit"), "W", {
                              min: 0,
                              max: limits?.export_limit_max_w,
                              step: 100,
                          })
                }
            </details>
        `;
    }

    static override styles = [
        controls,
        css`
            .topup-note {
                margin: calc(-1 * var(--vem-space-1)) 0 var(--vem-space-2);
                font-size: 12px;
                color: var(--vem-text-2);
            }
            :host {
                display: block;
            }
            .modes {
                display: grid;
                grid-template-columns: repeat(3, 1fr);
                gap: var(--vem-space-2);
            }
            .mode {
                min-height: 44px;
                border-radius: var(--vem-radius-inner);
                border: 1px solid var(--vem-border);
                background: var(--vem-surface-2);
                color: var(--vem-text-2);
                font: inherit;
                font-size: 14px;
                font-weight: 600;
                cursor: pointer;
            }
            .mode[aria-checked="true"] {
                color: var(--mode-color);
                border-color: var(--mode-color);
                background: color-mix(in srgb, var(--mode-color) 14%, transparent);
            }
            .mode:focus-visible {
                outline: 2px solid var(--vem-accent);
                outline-offset: 2px;
            }
            p.hint {
                margin: var(--vem-space-2) 0 var(--vem-space-1);
                font-size: 12px;
                color: var(--vem-text-3);
            }
            details {
                margin-top: var(--vem-space-2);
            }
            .field.column {
                flex-direction: column;
                align-items: stretch;
                gap: var(--vem-space-2);
            }
            .field.column voltems-segmented {
                align-self: flex-start;
            }
            summary {
                cursor: pointer;
                padding: var(--vem-space-2) 0;
                font-size: 13px;
                color: var(--vem-text-2);
            }
        `,
    ];
}

defineOnce("voltems-hour-editor", VoltemsHourEditor);
