import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import { defineOnce } from "../define";
import { lookup, t, uiLocale } from "../i18n/i18n";
import pl from "../i18n/pl.json";
import { formatNumber } from "../lib/format";
import type { AutoReview, ReviewDay } from "../types/admin";
import type { HomeAssistant } from "../types/hass";

function num(value: number | null | undefined, digits = 1): string {
    return formatNumber(value, digits);
}

function percent(value: number | null): string {
    return value == null ? t("schedule.review.no_data") : `${Math.round(value * 100)} %`;
}

function reasonText(reason: string): string {
    const key = `schedule.review.reason.${reason}`;
    return lookup(pl, key) === undefined ? reason : t(key);
}

/**
 * Week review of AUTO (D-102): plan stability, what was planned and how accurate the forecasts
 * were. Only VoltEMS's own records: no comparison with another controller.
 */
export class VoltemsScheduleReview extends LitElement {
    static override properties = {
        hass: { attribute: false },
        revision: { type: Number },
        review: { state: true },
        failed: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare revision: number;
    declare review: AutoReview | undefined;
    declare failed: boolean;
    private fetched = -1;

    constructor() {
        super();
        this.hass = undefined;
        this.revision = 0;
        this.review = undefined;
        this.failed = false;
    }

    protected override updated(): void {
        if (!this.hass || this.revision === this.fetched) return;
        this.fetched = this.revision;
        void this.load();
    }

    private async load(): Promise<void> {
        try {
            this.review = await this.hass?.connection.sendMessagePromise<AutoReview>({
                type: "voltems/auto/review",
            });
            this.failed = false;
        } catch (err) {
            console.error("[voltems] review failed", err);
            this.failed = true;
        }
    }

    private dayLabel(iso: string): string {
        const [y, m, d] = iso.split("-").map(Number);
        const date = new Date(y ?? 2026, (m ?? 1) - 1, d ?? 1);
        return new Intl.DateTimeFormat(uiLocale(), {
            weekday: "short",
            day: "2-digit",
            month: "2-digit",
        }).format(date);
    }

    private renderDay(day: ReviewDay) {
        const plans = Object.entries(day.plans)
            .map(([reason, count]) => `${reasonText(reason)} ×${count}`)
            .join(", ");
        const f = day.forecast;
        const empty = !day.planned.hours && !plans;
        return html`<li>
            <div class="line">
                <strong>${this.dayLabel(day.date)}</strong>
                ${
                    empty
                        ? html`<span class="muted">${t("schedule.review.no_data")}</span>`
                        : html`<span>${t("schedule.review.changes", { count: day.plan_changes })}</span>
                              ${
                                  day.failures
                                      ? html`<span class="warn">${t("schedule.review.failures", { count: day.failures })}</span>`
                                      : nothing
                              }`
                }
            </div>
            ${
                empty
                    ? nothing
                    : html`<div class="detail">
                          ${
                              plans
                                  ? html`<div>${t("schedule.review.day_plans", { plans })}${
                                        day.duration_ms.avg != null
                                            ? html` · ${t("schedule.review.day_time", {
                                                  avg: day.duration_ms.avg,
                                                  max: day.duration_ms.max ?? "—",
                                              })}`
                                            : nothing
                                    }</div>`
                                  : nothing
                          }
                          <div>
                              ${t("schedule.review.day_planned", {
                                  sell_kwh: num(day.planned.sell_kwh),
                                  sell_pln: num(day.planned.sell_pln, 2),
                                  charge_kwh: num(day.planned.grid_charge_kwh),
                                  hold: day.planned.hold_hours,
                              })}
                          </div>
                          ${
                              f.hours
                                  ? html`<div>
                                        ${t("schedule.review.day_forecast", {
                                            pv_plan: num(f.pv_planned_kwh),
                                            pv_real: num(f.pv_actual_kwh),
                                            pv: percent(f.pv_accuracy),
                                            load_plan: num(f.load_planned_kwh),
                                            load_real: num(f.load_actual_kwh),
                                            load: percent(f.load_accuracy),
                                        })}
                                    </div>`
                                  : nothing
                          }
                      </div>`
            }
        </li>`;
    }

    override render() {
        const r = this.review;
        return html`<voltems-card .heading=${t("schedule.review.title")}>
            <p class="small muted">${t("schedule.review.intro")}</p>
            ${this.failed ? html`<p class="note error" role="alert">${t("schedule.error")}</p>` : nothing}
            ${
                !r
                    ? html`<p class="muted">${t("schedule.loading")}</p>`
                    : html`<div class="totals">
                              <div>
                                  ${t("schedule.review.changes", { count: r.totals.plan_changes })}
                                  ·
                                  ${t("schedule.review.failures", { count: r.totals.failures })}
                              </div>
                              <div>
                                  ${t("schedule.review.planned", {
                                      sell_kwh: num(r.totals.sell_kwh),
                                      sell_pln: num(r.totals.sell_pln, 2),
                                      charge_kwh: num(r.totals.grid_charge_kwh),
                                  })}
                              </div>
                              <div>
                                  ${t("schedule.review.accuracy", {
                                      pv: percent(r.totals.pv_accuracy),
                                      load: percent(r.totals.load_accuracy),
                                  })}
                              </div>
                          </div>
                          <ul>
                              ${r.days.map((d) => this.renderDay(d))}
                          </ul>
                          <p class="small muted">${t("schedule.review.forecast_legend")}</p>`
            }
        </voltems-card>`;
    }

    static override styles = css`
        :host {
            display: block;
            font-size: 14px;
        }
        .small {
            font-size: 12px;
        }
        .muted {
            color: var(--vem-text-2);
        }
        .warn {
            color: var(--vem-warning);
        }
        .totals {
            display: grid;
            gap: 4px;
            margin: var(--vem-space-2) 0;
            padding: var(--vem-space-2) var(--vem-space-3);
            border-radius: var(--vem-radius-inner);
            background: var(--vem-surface-2);
            font-size: 13px;
        }
        ul {
            list-style: none;
            margin: 0;
            padding: 0;
        }
        li {
            padding: var(--vem-space-2) 0;
            border-bottom: 1px solid var(--vem-border);
        }
        li:last-child {
            border-bottom: 0;
        }
        .line {
            display: flex;
            gap: var(--vem-space-2);
            align-items: baseline;
            flex-wrap: wrap;
        }
        .detail {
            display: grid;
            gap: 2px;
            margin-top: 2px;
            font-size: 12px;
            color: var(--vem-text-2);
        }
    `;
}

defineOnce("voltems-schedule-review", VoltemsScheduleReview);
