import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-overlay";
import { defineOnce } from "../define";
import { has, t, tOr } from "../i18n/i18n";
import { repeatedHourOffsets } from "../lib/dst";
import { dateFormat, formatMoney, formatNumber, formatPrice } from "../lib/format";
import { planActionKey } from "../lib/schedule";
import { controls } from "../styles/controls";
import type { AutoPlan, AutoResponse, PlanAction, PlannedHour } from "../types/admin";
import { headCell, priceCell, priceColumnStyles, priceLegend } from "./price-columns";

const MODE_CLASS: Record<PlanAction, string> = {
    self_use: "m-normal",
    hold: "m-normal hold",
    grid_charge: "m-charge",
    battery_sell: "m-sell",
};

function num(value: number | null | undefined, digits = 2): string {
    return formatNumber(value, digits);
}

/** Mirrors FIT_DEVIATION_PP (auto_plan.py): the inverter's SOC this far from the plan is shown. */
const FIT_DEVIATION_PP = 5;

/** The fitted six programs leave the battery away from the plan at this hour's end (D-152). */
export function fittedOff(hour: PlannedHour): boolean {
    return (
        hour.fitted_soc_end !== undefined &&
        Math.abs(hour.fitted_soc_end - hour.soc_end) > FIT_DEVIATION_PP
    );
}

/** Reason params holding a time (ISO), shown as a local time by the caller's formatter. */
const TIME_PARAMS = new Set(["at"]);

/** Reason sentence of a planned hour (i18n key + params). */
export function reasonText(
    hour: PlannedHour,
    time: (iso: string) => string = (iso) => iso,
): string {
    const key = `plan.reason.${hour.reason}`;
    if (!has(key)) return t("plan.reason.unknown");
    const params: Record<string, string> = {};
    for (const [name, value] of Object.entries(hour.reason_params)) {
        if (typeof value === "number") params[name] = num(value);
        else if (typeof value === "string" && TIME_PARAMS.has(name)) params[name] = time(value);
        else params[name] = String(value ?? "—");
    }
    return t(key, params);
}

/**
 * AUTO plan (D-073): status card with the shadow-mode banner, the hourly plan and a sheet with
 * each hour's reason. Fires `instruction` to open the manual instruction of the plan (shadow mode
 * only: with control on AUTO sends the plan itself, D-139).
 */
export class VoltemsScheduleAuto extends LitElement {
    static override properties = {
        auto: { attribute: false },
        timeZone: {},
        controlOn: { type: Boolean },
        selected: { state: true },
    };

    declare auto: AutoResponse | undefined;
    declare timeZone: string | undefined;
    /** VoltEMS controls the inverter: AUTO sends its plan itself (D-139), no shadow mode. */
    declare controlOn: boolean;
    declare selected: PlannedHour | undefined;

    constructor() {
        super();
        this.auto = undefined;
        this.timeZone = undefined;
        this.controlOn = false;
        this.selected = undefined;
    }

    private sameDay(a: string, b: string): boolean {
        const day = dateFormat({
            timeZone: this.timeZone,
            dateStyle: "short",
        });
        return day.format(new Date(a)) === day.format(new Date(b));
    }

    private time(iso: string, withDay = false): string {
        return dateFormat({
            timeZone: this.timeZone,
            ...(withDay ? { weekday: "short", day: "2-digit", month: "2-digit" } : {}),
            hour: "2-digit",
            minute: "2-digit",
        }).format(new Date(iso));
    }

    private dayOf(iso: string): string {
        return dateFormat({
            timeZone: this.timeZone,
            weekday: "long",
            day: "numeric",
            month: "long",
        }).format(new Date(iso));
    }

    /**
     * The plan's money over its real range (20.12 review: the label said "until the end of
     * tomorrow" whatever the horizon) and its gain over plain self-use, both from the fitted
     * schedule replayed by one model. Plans adopted before 20.12 have only the planner's cost.
     */
    private renderValue(plan: AutoPlan) {
        const cost = plan.fitted_cost ?? plan.cost;
        const costText = plan.horizon_end
            ? t("schedule.auto.cost", { cost: num(cost), end: this.time(plan.horizon_end, true) })
            : t("schedule.auto.cost_legacy", { cost: num(cost) });
        const gain = plan.vs_baseline_pln;
        return html`<p class="cost">${costText}</p>
            ${
                gain == null
                    ? nothing
                    : html`<p class=${`meta ${gain > 0 ? "good" : ""}`}>
                              ${t("schedule.auto.vs_baseline", {
                                  value: formatMoney(gain, { sign: "both" }),
                              })}
                          </p>
                          <p class="meta">${t("schedule.auto.vs_baseline_hint")}</p>`
            }`;
    }

    private renderSummary(auto: AutoResponse) {
        const plan = auto.plan;
        const adopt = plan
            ? t(`schedule.auto.reason_adopt.${plan.reason}`, { gain: num(plan.gain_pln) })
            : "";
        return html`<voltems-card heading=${t("schedule.auto.title")}>
            ${
                this.controlOn
                    ? html`<p class="note">${t("schedule.auto.control_on")}</p>`
                    : html`<p class="note warn">${t("schedule.auto.shadow")}</p>`
            }
            ${
                auto.error
                    ? html`<p class="note error">
                          ${tOr(`schedule.auto.error.${auto.error}`, "schedule.auto.error.unknown")}
                      </p>`
                    : nothing
            }
            ${
                auto.error && plan && auto.checked_at
                    ? html`<p class="note warn">
                          ${t("schedule.auto.stale_plan", {
                              checked: this.time(auto.checked_at, true),
                              created: this.time(plan.created, true),
                          })}
                      </p>`
                    : nothing
            }
            ${
                plan
                    ? html`${this.renderValue(plan)}
                          <p class="meta">
                              ${t("schedule.auto.strategy", { strategy: t(`settings.auto.strategy.${plan.strategy}`) })}${
                                  plan.arbitrage && plan.arbitrage !== "off"
                                      ? html` · ${t("schedule.auto.arbitrage_on", {
                                            mode: t(
                                                `settings.auto.arbitrage_mode.${plan.arbitrage === true ? "full" : plan.arbitrage}`,
                                            ),
                                        })}`
                                      : nothing
                              }
                              · ${t("schedule.auto.updated", { time: this.time(plan.created, true) })} (${adopt})
                          </p>
                          ${
                              plan.merges
                                  ? html`<p class="meta">
                                        ${t("schedule.auto.merges", { count: plan.merges, loss: num(plan.loss_pln) })}
                                    </p>`
                                  : nothing
                          }
                          ${plan.notes.map((n) => html`<p class="meta">• ${t(`schedule.auto.note.${n}`)}</p>`)}
                          ${
                              this.controlOn
                                  ? nothing
                                  : html`<button
                              type="button"
                              class="btn primary wide"
                              ?disabled=${!auto.schedule?.instruction}
                              @click=${() =>
                                  this.dispatchEvent(
                                      new CustomEvent("instruction", {
                                          bubbles: true,
                                          composed: true,
                                      }),
                                  )}
                          >
                              ${t("schedule.auto.instruction")}
                          </button>`
                          }`
                    : html`<p class="meta">${t("schedule.auto.loading")}</p>`
            }
            <p class="meta">${t("schedule.auto.settings_link")}</p>
        </voltems-card>`;
    }

    private renderSoc(hour: PlannedHour) {
        const off = fittedOff(hour);
        return html`<span class="soc ${off ? "off" : ""}">
            ${Math.round(hour.soc_start)}→${Math.round(hour.soc_end)}%${
                off
                    ? html`<small>${t("plan.fitted_short", { soc: Math.round(hour.fitted_soc_end ?? 0) })}</small>`
                    : nothing
            }
        </span>`;
    }

    /**
     * What a screen reader says for an hour: the row shows it in columns and colours, so the
     * name spells out the day, hour, action, SOC and which price decides (docs/12, 4.2).
     */
    private hourName(hour: PlannedHour, day: string, offset: string | undefined): string {
        const notes = [
            hour.action === "grid_charge" ? t("schedule.auto.hour_name.buy_decides") : "",
            hour.action === "battery_sell" ? t("schedule.auto.hour_name.sell_decides") : "",
            hour.sell_estimated ? t("schedule.auto.hour_name.sell_estimated") : "",
            fittedOff(hour)
                ? t("schedule.auto.hour_name.fitted", {
                      soc: Math.round(hour.fitted_soc_end ?? 0),
                  })
                : "",
        ].filter(Boolean);
        return t("schedule.auto.hour_name.base", {
            day,
            time: offset ? `${this.time(hour.start)} ${offset}` : this.time(hour.start),
            action: t(`plan.action.${planActionKey(hour)}`),
            from: Math.round(hour.soc_start),
            to: Math.round(hour.soc_end),
            buy: formatPrice(hour.buy),
            sell: formatPrice(hour.sell),
            notes: notes.length ? ` ${notes.join(" ")}` : "",
        });
    }

    private renderHour(hour: PlannedHour, day: string, offset: string | undefined) {
        return html`<li>
            <button
                type="button"
                class="row"
                aria-label=${this.hourName(hour, day, offset)}
                @click=${() => {
                    this.selected = hour;
                }}
            >
                <span class="hour"
                    >${this.time(hour.start)}${offset ? html`<small class="tz">${offset}</small>` : nothing}</span
                >
                <span><span class="mode-chip ${MODE_CLASS[hour.action]}">${t(`plan.action.${planActionKey(hour)}`)}</span></span>
                ${this.renderSoc(hour)}
                ${priceCell("buy", hour.buy, hour.action === "grid_charge")}
                ${priceCell("sell", hour.sell, hour.action === "battery_sell", hour.sell_estimated)}
            </button>
        </li>`;
    }

    /** One list of native buttons per day, under the day's name. */
    private renderHours(hours: PlannedHour[]) {
        // The autumn clock change repeats 02:00: those rows say which one (UTC+2, UTC+1).
        const offsets = repeatedHourOffsets(
            hours.map((h) => h.start),
            this.timeZone,
        );
        const days: { day: string; hours: PlannedHour[] }[] = [];
        for (const hour of hours) {
            const day = this.dayOf(hour.start);
            const last = days[days.length - 1];
            if (last?.day === day) last.hours.push(hour);
            else days.push({ day, hours: [hour] });
        }
        return html`<voltems-card heading=${t("schedule.auto.hours")}>
            <div class="hours">
            <div class="row head" aria-hidden="true">
                <span></span><span></span>
                ${headCell("soc")} ${headCell("buy")}
                ${headCell("sell")}
            </div>
            <div class="days">
                ${days.map(
                    (d) => html`<p class="day">${d.day}</p>
                        <ul class="day-hours" aria-label=${d.day}>
                            ${d.hours.map((hour) => this.renderHour(hour, d.day, offsets.get(hour.start)))}
                        </ul>`,
                )}
            </div>
            ${priceLegend(hours.some((h) => h.sell_estimated))}
            </div>
        </voltems-card>`;
    }

    /** " UTC+1" when the selected hour is one of a repeated pair (clock change), else "". */
    private offsetOf(hour: PlannedHour): string {
        const starts = this.auto?.plan?.hours.map((h) => h.start) ?? [];
        const offset = repeatedHourOffsets(starts, this.timeZone).get(hour.start);
        return offset ? ` ${offset}` : "";
    }

    override render() {
        const auto = this.auto;
        if (!auto) return html`<p class="meta">${t("schedule.auto.loading")}</p>`;
        const s = this.selected;
        return html`<div class="stack">
                ${this.renderSummary(auto)} ${auto.plan ? this.renderHours(auto.plan.hours) : nothing}
            </div>
            <voltems-overlay
                heading=${s ? `${this.time(s.start, true)}${this.offsetOf(s)} · ${t(`plan.action.${planActionKey(s)}`)}` : ""}
                .open=${s !== undefined}
                @closed=${() => {
                    this.selected = undefined;
                }}
            >
                ${
                    s
                        ? html`<p class="reason">${reasonText(s, (iso) => this.time(iso, !this.sameDay(iso, s.start)))}</p>
                              <ul class="details">
                                  <li>${t("plan.detail.soc", { from: Math.round(s.soc_start), to: Math.round(s.soc_end) })}</li>
                                  ${
                                      s.fitted_soc_start !== undefined &&
                                      s.fitted_soc_end !== undefined
                                          ? html`<li class=${fittedOff(s) ? "off" : ""}>
                                                ${t("plan.detail.fitted", {
                                                    from: Math.round(s.fitted_soc_start),
                                                    to: Math.round(s.fitted_soc_end),
                                                })}
                                            </li>`
                                          : nothing
                                  }
                                  <li>
                                      ${t("plan.detail.prices", { buy: num(s.buy), sell: num(s.sell) })}
                                      ${s.sell_estimated ? t("plan.detail.estimated") : nothing}
                                  </li>
                                  <li>${t("plan.detail.energy", { pv: num(s.pv, 1), load: num(s.load, 1) })}</li>
                                  <li>${t("plan.detail.grid", { imp: num(s.grid_import, 1), exp: num(s.grid_export, 1) })}</li>
                                  <li>${t("plan.detail.cost", { cost: num(s.cost) })}</li>
                              </ul>`
                        : nothing
                }
            </voltems-overlay>`;
    }

    static override styles = [
        controls,
        priceColumnStyles,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .stack {
                display: grid;
                grid-template-columns: minmax(0, 1fr);
                gap: var(--vem-space-3);
            }
            .cost {
                margin: var(--vem-space-2) 0 0;
                font-size: 18px;
                font-weight: 700;
            }
            .meta {
                margin: var(--vem-space-1) 0;
                font-size: 13px;
                color: var(--vem-text-2);
            }
            .meta.good {
                color: var(--vem-ok);
                font-weight: 600;
            }
            .wide {
                width: 100%;
                margin: var(--vem-space-3) 0 var(--vem-space-2);
            }
            .day {
                margin: var(--vem-space-3) 0 var(--vem-space-1);
                font-size: 12px;
                text-transform: uppercase;
                letter-spacing: 0.04em;
                color: var(--vem-text-3);
            }
            .day:first-child {
                margin-top: 0;
            }
            .hours {
                container-type: inline-size;
            }
            .day-hours {
                margin: 0;
                padding: 0;
                list-style: none;
            }
            .tz {
                display: block;
                font-size: 11px;
                color: var(--vem-text-3);
            }
            .row {
                display: grid;
                grid-template-columns: 52px minmax(0, 1fr) 76px 52px 52px;
                align-items: center;
                gap: var(--vem-space-2);
                width: 100%;
                min-height: 40px;
                padding: 0;
                border: 0;
                border-top: 1px solid var(--vem-border);
                background: none;
                color: inherit;
                font: inherit;
                font-variant-numeric: tabular-nums;
                text-align: left;
                cursor: pointer;
            }
            .hour {
                color: var(--vem-text-2);
            }
            .soc {
                text-align: right;
                white-space: nowrap;
            }
            .soc small {
                display: block;
                font-size: 11px;
            }
            .off {
                color: var(--vem-warning);
            }
            .row.head {
                min-height: 0;
                padding-bottom: var(--vem-space-1);
                border-top: 0;
                cursor: default;
                font-size: 11px;
                text-transform: uppercase;
                letter-spacing: 0.04em;
                color: var(--vem-text-3);
            }
            @container (max-width: 420px) {
                .row {
                    grid-template-columns: 44px minmax(0, 1fr) 64px 42px 46px;
                    gap: var(--vem-space-1);
                }
            }
            .mode-chip.hold {
                opacity: 0.75;
                border-style: dashed;
            }
            .reason {
                margin: 0 0 var(--vem-space-3);
                font-weight: 600;
            }
            .details {
                margin: 0;
                padding-left: 18px;
                line-height: 1.7;
                color: var(--vem-text-2);
            }
        `,
    ];
}

defineOnce("voltems-schedule-auto", VoltemsScheduleAuto);
