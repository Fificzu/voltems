import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatNumber, formatPercent } from "../lib/format";
import type { DraftEstimate } from "../types/schedule";
import type { AutoSummary } from "./schedule-auto-preview";

export function pln(value: number, locale?: string, signed = false): string {
    const text = new Intl.NumberFormat(locale, {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    }).format(Math.abs(value));
    const sign = signed ? (value > 0 ? "+" : value < 0 ? "−" : "") : "";
    return `${sign}${text} zł`;
}

function kwh(value: number, locale?: string): string {
    return `${new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(value)} kWh`;
}

/**
 * "Szacunek szkicu" (D-117): what the Manual draft would earn over the next 24 h from the
 * forecasts, against Normal operation all day. Information only: the numbers come from the
 * planner's hour model, not from the inverter.
 */
export class VoltemsScheduleEstimate extends LitElement {
    static override properties = {
        estimate: { attribute: false },
        auto: { attribute: false },
        autoOn: { type: Boolean },
        locale: {},
    };

    declare estimate: DraftEstimate | null | undefined;
    /** AUTO preview line (D-125); undefined: preview off or in AUTO. */
    declare auto: AutoSummary | undefined;
    /** The "AUTO preview" switch in the heading; undefined: no switch (e.g. in AUTO). */
    declare autoOn: boolean | undefined;
    declare locale: string | undefined;

    constructor() {
        super();
        this.estimate = undefined;
        this.auto = undefined;
        this.autoOn = undefined;
        this.locale = undefined;
    }

    /** "AUTO: +8,61 zł (o 2,07 zł więcej) · Szczegóły" under the draft's gain. */
    private renderAuto() {
        const a = this.auto;
        if (!a) return nothing;
        const details = html`<button
            type="button"
            class="link"
            @click=${() =>
                this.dispatchEvent(
                    new CustomEvent("auto-details", { bubbles: true, composed: true }),
                )}
        >
            ${t("schedule.preview.details")}
        </button>`;
        if (a.state === "loading")
            return html`<p class="auto muted">${t("schedule.preview.loading")}</p>`;
        if (a.state === "error")
            return html`<p class="auto muted">
                ${t("schedule.preview.error", { reason: t(`schedule.auto.error.${a.error}`) })} ·
                ${details}
            </p>`;
        if (a.state === "same")
            return html`<p class="auto muted">${t("schedule.preview.line_is_auto")} · ${details}</p>`;
        if (a.state === "no_better")
            return html`<p class="auto muted">
                ${t("schedule.preview.line_no_better", { threshold: pln(a.threshold ?? 0, this.locale) })} ·
                ${details}
            </p>`;
        const l = this.locale;
        const compare =
            a.diff === undefined
                ? ""
                : Math.abs(a.diff) < 0.005
                  ? t("schedule.preview.line_same")
                  : t(a.diff > 0 ? "schedule.preview.line_more" : "schedule.preview.line_less", {
                        amount: pln(Math.abs(a.diff), l),
                    });
        return html`<p class="auto">
            <span>${t("schedule.preview.line", { gain: a.gain === undefined ? "—" : pln(a.gain, l, true) })}</span>
            ${compare ? html`<span class=${`cmp ${a.diff !== undefined && a.diff > 0.005 ? "up" : ""}`}>${compare}</span>` : nothing}
            · ${details}
        </p>`;
    }

    override render() {
        const e = this.estimate;
        if (e === undefined) return nothing;
        return html`<voltems-card heading=${t("schedule.estimate.title")}>
            ${
                this.autoOn === undefined
                    ? nothing
                    : html`<label slot="action" class="toggle">
                          <input
                              type="checkbox"
                              role="switch"
                              .checked=${this.autoOn}
                              @change=${(ev: Event) =>
                                  this.dispatchEvent(
                                      new CustomEvent("auto-toggle", {
                                          detail: { on: (ev.target as HTMLInputElement).checked },
                                          bubbles: true,
                                          composed: true,
                                      }),
                                  )}
                          />
                          <span>${t("schedule.preview.toggle")}</span>
                      </label>`
            }
            ${
                e === null
                    ? html`<p class="muted">${t("schedule.estimate.none")}</p>`
                    : html`<p class="gain ${e.gain > 0.005 ? "up" : e.gain < -0.005 ? "down" : ""}">
                              <span class="value">${pln(e.gain, this.locale, true)}</span>
                              <span class="label">${t("schedule.estimate.gain")}</span>
                          </p>
                          ${this.renderAuto()}
                          <dl class="sum">
                              <dt>${t("schedule.estimate.revenue")}</dt>
                              <dd>${pln(e.revenue, this.locale, true)}</dd>
                              <dt>${t("schedule.estimate.purchase")}</dt>
                              <dd>${pln(-e.purchase, this.locale, true)}</dd>
                              <dt class="total">${t("schedule.estimate.balance")}</dt>
                              <dd class="total">${pln(-e.cost, this.locale, true)}</dd>
                              <dt>${t("schedule.estimate.baseline")}</dt>
                              <dd>${pln(-e.baseline_cost, this.locale, true)}</dd>
                              <dt>${t("schedule.estimate.end_energy")}</dt>
                              <dd>${pln(e.end_value - e.baseline_end_value, this.locale, true)}</dd>
                              <dt class="total">${t("schedule.estimate.gain_row")}</dt>
                              <dd class="total">${pln(e.gain, this.locale, true)}</dd>
                          </dl>
                          <dl class="facts">
                              <dt>${t("schedule.estimate.grid")}</dt>
                              <dd>
                                  ${t("schedule.estimate.grid_value", {
                                      imported: kwh(e.imported, this.locale),
                                      exported: kwh(e.exported, this.locale),
                                  })}
                              </dd>
                              ${
                                  e.sold_from_battery > 0.05
                                      ? html`<dt>${t("schedule.estimate.sold")}</dt>
                                            <dd>${kwh(e.sold_from_battery, this.locale)}</dd>`
                                      : nothing
                              }
                              <dt>${t("schedule.estimate.soc_end")}</dt>
                              <dd>${formatPercent(e.soc_end, this.locale)}</dd>
                          </dl>
                          <p class="hint">
                              ${t("schedule.estimate.hint")}
                              ${e.estimated_prices ? t("schedule.estimate.estimated") : nothing}
                              ${
                                  e.deposit_value !== undefined && e.deposit_value < 1
                                      ? t("schedule.estimate.deposit", {
                                            value: formatNumber(e.deposit_value, 1, this.locale),
                                        })
                                      : nothing
                              }
                          </p>`
            }
        </voltems-card>`;
    }

    static override styles = css`
        :host {
            display: block;
            font-size: 14px;
        }
        .gain {
            display: grid;
            gap: 2px;
            margin: 0 0 var(--vem-space-3);
        }
        .gain .value {
            font-size: 22px;
            font-weight: 700;
            font-variant-numeric: tabular-nums;
        }
        .gain.up .value {
            color: var(--vem-accent);
        }
        .gain.down .value {
            color: var(--vem-warning);
        }
        .gain .label {
            font-size: 13px;
            color: var(--vem-text-2);
        }
        .auto {
            margin: var(--vem-space-3) 0;
            padding: var(--vem-space-2) var(--vem-space-3);
            border-radius: var(--vem-radius-inner);
            background: var(--vem-surface-2);
            border: 1px solid var(--vem-border);
            font-size: 13px;
        }
        /* Grey variants keep the line's spacing (the later .muted rule set its own margin). */
        .auto.muted {
            margin: var(--vem-space-3) 0;
            font-size: 13px;
            color: var(--vem-text-2);
        }
        .auto .cmp {
            color: var(--vem-text-2);
        }
        .auto .cmp.up {
            color: var(--vem-accent);
        }
        .toggle {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-size: 12px;
            color: var(--vem-text-2);
            cursor: pointer;
            white-space: nowrap;
        }
        .toggle input {
            accent-color: var(--vem-accent);
            width: 15px;
            height: 15px;
            margin: 0;
        }
        .link {
            padding: 0;
            border: 0;
            background: none;
            color: var(--vem-accent);
            font: inherit;
            font-weight: 600;
            cursor: pointer;
        }
        dl {
            display: grid;
            grid-template-columns: minmax(0, 1fr) auto;
            gap: var(--vem-space-1) var(--vem-space-3);
            margin: 0;
            font-size: 13px;
        }
        dt {
            color: var(--vem-text-2);
        }
        dd {
            margin: 0;
            text-align: right;
            font-variant-numeric: tabular-nums;
        }
        .sum .total {
            padding-top: var(--vem-space-1);
            border-top: 1px solid var(--vem-border);
            font-weight: 600;
            color: var(--vem-text);
        }
        .facts {
            margin-top: var(--vem-space-3);
        }
        .hint,
        .muted {
            margin: var(--vem-space-3) 0 0;
            font-size: 12px;
            color: var(--vem-text-2);
        }
    `;
}

defineOnce("voltems-schedule-estimate", VoltemsScheduleEstimate);
