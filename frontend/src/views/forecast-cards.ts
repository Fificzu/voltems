/** Cards of the Forecast view: summary tiles and the forecast source (Solcast, consumption). */
import {
    mdiArrowExpandHorizontal,
    mdiHomeOutline,
    mdiPercentOutline,
    mdiScaleBalance,
    mdiSolarPower,
    mdiSolarPowerVariantOutline,
    mdiTimerSandComplete,
} from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-stat-tile";
import { defineOnce } from "../define";
import { t, uiLocale } from "../i18n/i18n";
import { dayBalance } from "../lib/forecast";
import { formatEnergy, formatPercent, MISSING } from "../lib/format";
import type { ConsumptionStatus, ForecastResponse } from "../types/payload";

export type ForecastDay = "today" | "tomorrow";

function formatRange(lo: number | null, hi: number | null, locale?: string): string {
    if (lo === null || hi === null) return MISSING;
    const [a] = formatEnergy(lo, locale).split(" ");
    return `${a}-${formatEnergy(hi, locale)}`;
}

/** 2x2 tiles: today's progress, or tomorrow's totals and balance. */
export class VoltemsForecastSummary extends LitElement {
    static override properties = { data: { attribute: false }, day: {}, locale: {} };

    declare data: ForecastResponse;
    declare day: ForecastDay;
    declare locale: string | undefined;

    override render() {
        const s = this.data.summary;
        const complete = s.pv_complete;
        // A partial day (e.g. configured at noon) still shows the known hours, marked "partial".
        const total = s.pv_p50;
        const partial = !complete && total !== null ? ` · ${t("forecast.partial")}` : "";
        const tiles =
            this.day === "today"
                ? [
                      {
                          icon: mdiSolarPower,
                          tone: "pv",
                          value: formatEnergy(total, this.locale),
                          label: `${t("forecast.tiles.today")}${partial}`,
                      },
                      {
                          icon: mdiSolarPowerVariantOutline,
                          tone: "pv",
                          value: formatEnergy(s.produced, this.locale),
                          label: t("forecast.tiles.produced"),
                      },
                      {
                          icon: mdiTimerSandComplete,
                          tone: "pv",
                          value: formatEnergy(s.remaining, this.locale),
                          label: t("forecast.tiles.remaining"),
                          hint: s.remaining === null ? "" : t("forecast.tiles.remaining_hint"),
                      },
                      {
                          icon: mdiPercentOutline,
                          tone: "pv",
                          value: formatPercent(
                              s.realization === null ? null : s.realization * 100,
                              this.locale,
                          ),
                          label: t("forecast.tiles.realization"),
                          hint: this.realizationHint(),
                      },
                  ]
                : [
                      {
                          icon: mdiSolarPower,
                          tone: "pv",
                          value: formatEnergy(total, this.locale),
                          label: `${t("forecast.tiles.tomorrow")}${partial}`,
                      },
                      {
                          icon: mdiArrowExpandHorizontal,
                          tone: "pv",
                          value: complete ? formatRange(s.pv_p10, s.pv_p90, this.locale) : MISSING,
                          label: t("forecast.tiles.range"),
                      },
                      {
                          icon: mdiHomeOutline,
                          tone: "home",
                          value: formatEnergy(s.load, this.locale),
                          label: t("forecast.tiles.load"),
                      },
                      {
                          icon: mdiScaleBalance,
                          tone: "battery",
                          value: this.balance(),
                          label: t("forecast.tiles.balance"),
                      },
                  ];
        return html`<div class="tiles">
            ${tiles.map(
                (tile) =>
                    html`<voltems-stat-tile
                        .icon=${tile.icon}
                        .tone=${tile.tone}
                        .value=${tile.value}
                        .label=${tile.label}
                        .hint=${"hint" in tile ? (tile.hint ?? "") : ""}
                    ></voltems-stat-tile>`,
            )}
        </div>`;
    }

    /** "0,1 z 0,48 kWh" (produced of the forecast until now); "za wcześnie: ..." before a ratio. */
    private realizationHint(): string {
        const s = this.data.summary;
        const expected = s.expected_so_far ?? null;
        if (s.produced === null || expected === null) return "";
        const [produced] = formatEnergy(s.produced, this.locale).split(" ");
        const params = { produced: produced ?? "", expected: formatEnergy(expected, this.locale) };
        return t(
            s.realization === null ? "forecast.tiles.too_early" : "forecast.tiles.realization_of",
            params,
        );
    }

    private balance(): string {
        const b = dayBalance(this.data.summary);
        if (b === null) return MISSING;
        const sign = b > 0 ? "+" : b < 0 ? "−" : "";
        return `${sign}${formatEnergy(Math.abs(b), this.locale)}`;
    }

    static override styles = css`
        .tiles {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: var(--vem-space-2);
        }
        @media (min-width: 870px) {
            .tiles {
                grid-template-columns: repeat(4, minmax(0, 1fr));
            }
        }
    `;
}

/** Where the forecast comes from: Solcast sites, requests, next update, accuracy. */
/**
 * "22:58" today, "jutro 00:58" / "wczoraj 22:58" next to today, else "16.11 22:58". Days in HA's
 * time zone (18.11: anything not today used to read "jutro", also a fetch from yesterday).
 */
export function dayTime(iso: string, now: Date, timeZone?: string): string {
    const date = new Date(iso);
    const dayOf = (d: Date) => new Intl.DateTimeFormat("en-CA", { timeZone }).format(d);
    const shift = (days: number) => dayOf(new Date(now.getTime() + days * 86_400_000));
    const hm = new Intl.DateTimeFormat(uiLocale(), {
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
        timeZone,
    }).format(date);
    const day = dayOf(date);
    if (day === dayOf(now)) return hm;
    if (day === shift(1)) return t("forecast.source.tomorrow_at", { time: hm });
    if (day === shift(-1)) return t("forecast.source.yesterday_at", { time: hm });
    const dm = new Intl.DateTimeFormat(uiLocale(), {
        day: "2-digit",
        month: "2-digit",
        timeZone,
    }).format(date);
    return `${dm} ${hm}`;
}

export class VoltemsForecastSource extends LitElement {
    static override properties = {
        data: { attribute: false },
        timeZone: { attribute: false },
        locale: {},
    };

    declare data: ForecastResponse;
    declare timeZone: string | undefined;
    declare locale: string | undefined;

    override render() {
        const solcast = this.data.solcast;
        const consumption = this.data.consumption;
        const accuracy = this.data.accuracy;
        return html`<voltems-card heading=${t("forecast.source.title")}>
            <dl>
                ${
                    solcast
                        ? html`
                              <dt>${t("forecast.source.sites")}</dt>
                              <dd>${solcast.sites.join(", ")}</dd>
                              <dt>${t("forecast.source.requests")}</dt>
                              <dd>${solcast.used_today} / ${solcast.daily_budget}</dd>
                              <dt>${t("forecast.source.last_fetch")}</dt>
                              <dd>${solcast.last_fetch ? this.time(solcast.last_fetch) : MISSING}</dd>
                              <dt>${t("forecast.source.next_update")}</dt>
                              <dd>${solcast.next_update ? this.time(solcast.next_update) : MISSING}</dd>
                              <dt>${t("forecast.source.accuracy")}</dt>
                              <dd>${accuracy === null ? MISSING : formatPercent(accuracy * 100, this.locale)}</dd>
                          `
                        : nothing
                }
                ${this.renderConsumption(consumption)}
            </dl>
            ${accuracy !== null ? html`<p class="note">${t("forecast.source.accuracy_note")}</p>` : nothing}
            ${this.renderLearningNote(consumption)}
            ${consumption.open_meteo ? html`<p class="note">${t("forecast.source.open_meteo")}</p>` : nothing}
        </voltems-card>`;
    }

    /** Consumption forecast: model, history, temperature learning, accuracy (D-133). */
    private renderConsumption(c: ConsumptionStatus) {
        const v3 = c.model === "v3";
        const source = c.learning
            ? t("forecast.source.learning", { days: c.history_days })
            : t(v3 ? "forecast.source.history_temperature" : "forecast.source.history", {
                  days: c.history_days,
              });
        return html`<dt>${t("forecast.source.consumption")}</dt>
            <dd>${source}</dd>
            ${
                c.heating
                    ? html`<dt>${t("forecast.source.temperature")}</dt>
                          <dd>
                              ${
                                  v3
                                      ? t("forecast.source.temperature_days", {
                                            days: c.temperature_days ?? 0,
                                        })
                                      : t("forecast.source.temperature_learning", {
                                            days: c.temperature_days ?? 0,
                                            needed: c.temperature_needed ?? 14,
                                        })
                              }
                          </dd>`
                    : nothing
            }
            ${
                c.accuracy !== undefined && c.accuracy !== null
                    ? html`<dt>${t("forecast.source.consumption_accuracy")}</dt>
                          <dd>${formatPercent(c.accuracy * 100, this.locale)}</dd>`
                    : nothing
            }`;
    }

    /** Until it has learned in full: how long full adaptation takes. */
    private renderLearningNote(c: ConsumptionStatus) {
        const full = c.full_days ?? 28;
        const waitingTemperature = c.heating === true && c.model !== "v3";
        if (c.history_days >= full && !waitingTemperature) return nothing;
        return html`<p class="note">
            ${t("forecast.source.adaptation", { full, needed: c.temperature_needed ?? 14 })}
        </p>`;
    }

    private time(iso: string): string {
        return dayTime(iso, new Date(), this.timeZone);
    }

    static override styles = css`
        :host {
            display: block;
        }
        dl {
            display: grid;
            grid-template-columns: auto 1fr;
            gap: 6px var(--vem-space-3);
            margin: 0;
            font-size: 14px;
        }
        dt {
            color: var(--vem-text-2);
        }
        dd {
            margin: 0;
            text-align: right;
            font-variant-numeric: tabular-nums;
        }
        .note {
            margin: var(--vem-space-3) 0 0;
            font-size: 12px;
            color: var(--vem-text-3);
        }
    `;
}

defineOnce("voltems-forecast-summary", VoltemsForecastSummary);
defineOnce("voltems-forecast-source", VoltemsForecastSource);
