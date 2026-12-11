import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-forecast-chart";
import "../components/voltems-segmented";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { hasPv } from "../lib/forecast";
import { currentIndex } from "../lib/prices";
import type { HomeAssistant } from "../types/hass";
import type { ForecastResponse, VoltemsPayload } from "../types/payload";
import "./forecast-cards";
import type { ForecastDay } from "./forecast-cards";

/** Forecast screen (docs/06-ui.md): PV p10-p90 band, p50, actual, consumption forecast. */
export class VoltemsViewForecast extends LitElement {
    static override properties = {
        hass: { attribute: false },
        payload: { attribute: false },
        locale: {},
        day: { state: true },
        data: { state: true },
        failed: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare payload: VoltemsPayload | undefined;
    declare locale: string | undefined;
    declare day: ForecastDay;
    declare data: ForecastResponse | undefined;
    declare failed: boolean;

    private fetchedKey = "";

    constructor() {
        super();
        this.hass = undefined;
        this.payload = undefined;
        this.locale = undefined;
        this.day = "today";
        this.data = undefined;
        this.failed = false;
    }

    private get timeZone(): string | undefined {
        return this.hass?.config?.time_zone;
    }

    protected override updated(): void {
        const p = this.payload;
        if (!this.hass || !p?.configured) return;
        // Refetch on a new day tab, a new forecast (revision) or a new hour.
        const hour = p.prices?.now?.start ?? "";
        const key = `${this.day}|${p.forecast?.revision ?? 0}|${hour}`;
        if (key === this.fetchedKey) return;
        this.fetchedKey = key;
        void this.fetch();
    }

    private async fetch(): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        const day = this.day;
        try {
            const data = await hass.connection.sendMessagePromise<ForecastResponse>({
                type: "voltems/forecast/get",
                day,
            });
            if (day === this.day) {
                this.data = data;
                this.failed = false;
            }
        } catch (err) {
            console.error("[voltems] forecast/get failed", err);
            this.failed = true;
        }
    }

    private setDay(day: ForecastDay): void {
        if (day === this.day) return;
        this.day = day;
        this.data = undefined;
    }

    private renderBanners(data: ForecastResponse | undefined) {
        if (!data) return nothing;
        const banners = [];
        if (!data.solcast) {
            banners.push(html`<div class="banner" role="status">
                <strong>${t("forecast.no_solcast.title")}</strong> ${t("forecast.no_solcast.body")}
            </div>`);
        } else if (data.solcast.status !== "ok") {
            banners.push(
                html`<div class=${`banner ${data.solcast.status === "waiting" ? "info" : "error"}`} role="status">
                    ${t(`forecast.status.${data.solcast.status}`)}
                </div>`,
            );
        }
        if (data.solcast && !data.summary.pv_complete && data.summary.pv_p50 !== null) {
            banners.push(
                html`<div class="banner info" role="status">${t("forecast.partial_note")}</div>`,
            );
        }
        if (data.consumption.learning) {
            banners.push(
                html`<div class="banner info" role="status">
                    ${t("forecast.learning", { days: data.consumption.history_days })}
                </div>`,
            );
        }
        return banners;
    }

    override render() {
        const p = this.payload;
        if (!p?.configured) {
            return html`<voltems-card><p class="center">${t(p ? "status.not_configured.body" : "status.connecting")}</p></voltems-card>`;
        }
        const data = this.data;
        const rows = data?.rows ?? [];
        const current = this.day === "today" ? currentIndex(rows, new Date()) : -1;
        return html`
            <div class="top">
                <voltems-segmented
                    .label=${t("prices.day.label")}
                    .options=${[
                        { value: "today", label: t("prices.day.today") },
                        { value: "tomorrow", label: t("prices.day.tomorrow") },
                    ]}
                    .value=${this.day}
                    @value-changed=${(e: CustomEvent<{ value: ForecastDay }>) => this.setDay(e.detail.value)}
                ></voltems-segmented>
            </div>
            ${this.renderBanners(data)}
            ${this.failed ? html`<div class="banner error" role="alert">${t("forecast.error")}</div>` : nothing}
            ${
                !data
                    ? html`<voltems-card><p class="center">${t("forecast.loading")}</p></voltems-card>`
                    : html`<div class="stack">
                          <voltems-forecast-summary
                              .data=${data}
                              .day=${this.day}
                              .locale=${this.locale}
                          ></voltems-forecast-summary>
                          <div class="split">
                          ${
                              hasPv(rows) || rows.some((r) => r.load !== null)
                                  ? html`<voltems-card heading=${t("forecast.chart.title")}>
                                        <voltems-forecast-chart
                                            .rows=${rows}
                                            .current=${current}
                                            .timeZone=${this.timeZone}
                                            .locale=${this.locale}
                                        ></voltems-forecast-chart>
                                        <div class="legend">
                                            <span><i class="p50"></i>${t("forecast.legend.p50")}</span>
                                            <span><i class="band"></i>${t("forecast.legend.band")}</span>
                                            <span><i class="actual"></i>${t("forecast.legend.actual")}</span>
                                            <span><i class="load"></i>${t("forecast.legend.load")}</span>
                                        </div>
                                    </voltems-card>`
                                  : nothing
                          }
                          <voltems-forecast-source
                              .data=${data}
                              .timeZone=${this.timeZone}
                              .locale=${this.locale}
                          ></voltems-forecast-source>
                          </div>
                      </div>`
            }
        `;
    }

    static override styles = css`
        :host {
            display: block;
        }
        .top {
            margin-bottom: var(--vem-space-3);
        }
        .stack {
            display: grid;
            gap: var(--vem-space-3);
        }
        /* Desktop (17.11): chart 3/5, forecast source 2/5 (as tall as its content). */
        .split {
            display: grid;
            gap: var(--vem-space-3);
            align-items: start;
        }
        @media (min-width: 870px) {
            .split {
                grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
            }
            .split > :only-child {
                grid-column: 1 / -1;
            }
        }
        .banner {
            margin-bottom: var(--vem-space-3);
            padding: var(--vem-space-3) var(--vem-space-4);
            border-radius: var(--vem-radius-inner);
            font-size: 14px;
            border: 1px solid var(--vem-border);
            background: var(--vem-surface-2);
            border-left: 4px solid var(--vem-warning);
        }
        .banner.info {
            border-left-color: var(--vem-grid-import);
        }
        .banner.error {
            border-left-color: var(--vem-error);
        }
        .center {
            text-align: center;
            color: var(--vem-text-2);
        }
        .legend {
            display: flex;
            flex-wrap: wrap;
            gap: var(--vem-space-3);
            margin-top: var(--vem-space-2);
            font-size: 12px;
            color: var(--vem-text-2);
        }
        .legend i {
            display: inline-block;
            width: 12px;
            height: 10px;
            border-radius: 3px;
            margin-right: 6px;
            vertical-align: -1px;
        }
        .legend i.p50 {
            height: 3px;
            vertical-align: 2px;
            background: var(--vem-pv);
        }
        .legend i.band {
            background: color-mix(in srgb, var(--vem-pv) 25%, transparent);
        }
        .legend i.actual {
            width: 6px;
            background: var(--vem-pv);
        }
        .legend i.load {
            height: 0;
            border-top: 2px dashed var(--vem-home);
            border-radius: 0;
            vertical-align: 3px;
        }
    `;
}

defineOnce("voltems-view-forecast", VoltemsViewForecast);
