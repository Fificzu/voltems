import { mdiChartBar, mdiChevronLeft, mdiChevronRight, mdiFormatListBulleted } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-icon";
import "../components/voltems-overlay";
import "../components/voltems-segmented";
import "../components/voltems-stats-chart";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatEnergy, formatMoney } from "../lib/format";
import { drillDown, periodTitle, rowLabel, type StatsUnit } from "../lib/stats";
import type { HomeAssistant } from "../types/hass";
import type { StatsPeriod, StatsResponse, VoltemsPayload } from "../types/payload";
import "./stats-cards";

type BucketsView = "chart" | "list";
const PERIODS: StatsPeriod[] = ["day", "week", "month", "year"];
const KEYS = {
    period: "voltems.stats.period",
    unit: "voltems.stats.unit",
    view: "voltems.stats.view",
};
/** Backfill and settlement bump the revision often; refetch at most this often. */
const REFETCH_MS = 15_000;

function stored<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
    try {
        const value = localStorage.getItem(key);
        return allowed.includes(value as T) ? (value as T) : fallback;
    } catch {
        return fallback;
    }
}

function remember(key: string, value: string): void {
    try {
        localStorage.setItem(key, value);
    } catch {
        // Private mode: the choice is just not remembered.
    }
}

/** Statistics screen (E7, D-079): period, navigation, tiles, chart or table, hour details. */
export class VoltemsViewStats extends LitElement {
    static override properties = {
        hass: { attribute: false },
        payload: { attribute: false },
        locale: {},
        period: { state: true },
        anchor: { state: true },
        unit: { state: true },
        view: { state: true },
        data: { state: true },
        failed: { state: true },
        selected: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare payload: VoltemsPayload | undefined;
    declare locale: string | undefined;
    declare period: StatsPeriod;
    declare anchor: string | undefined;
    declare unit: StatsUnit;
    declare view: BucketsView;
    declare data: StatsResponse | undefined;
    declare failed: boolean;
    declare selected: number;

    private fetchedKey = "";
    private fetchedRevision = -1;
    private fetchedAt = 0;

    constructor() {
        super();
        this.hass = undefined;
        this.payload = undefined;
        this.locale = undefined;
        this.period = stored(KEYS.period, PERIODS, "day");
        this.anchor = undefined;
        this.unit = stored<StatsUnit>(KEYS.unit, ["pln", "kwh"], "pln");
        this.view = stored<BucketsView>(KEYS.view, ["chart", "list"], "chart");
        this.data = undefined;
        this.failed = false;
        this.selected = -1;
    }

    private get timeZone(): string | undefined {
        return this.hass?.config?.time_zone;
    }

    protected override updated(): void {
        const p = this.payload;
        if (!this.hass || !p?.configured) return;
        const key = `${this.period}|${this.anchor ?? ""}`;
        const revision = p.stats?.revision ?? 0;
        const stale = revision !== this.fetchedRevision && Date.now() - this.fetchedAt > REFETCH_MS;
        if (key === this.fetchedKey && !stale) return;
        this.fetchedKey = key;
        this.fetchedRevision = revision;
        this.fetchedAt = Date.now();
        void this.fetch(key);
    }

    private async fetch(key: string): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        try {
            const data = await hass.connection.sendMessagePromise<StatsResponse>({
                type: "voltems/stats/get",
                period: this.period,
                ...(this.anchor ? { date: this.anchor } : {}),
            });
            if (key === this.fetchedKey) {
                this.data = data;
                this.failed = false;
            }
        } catch (err) {
            console.error("[voltems] stats/get failed", err);
            this.failed = true;
        }
    }

    private go(period: StatsPeriod, anchor: string | undefined): void {
        // Same range: keep the data (clearing it would wait for a fetch that never comes).
        if (period === this.period && anchor === this.anchor) return;
        this.period = period;
        this.anchor = anchor;
        this.data = undefined;
        this.selected = -1;
        remember(KEYS.period, period);
    }

    private onBucket(event: CustomEvent<{ index: number }>): void {
        const bucket = this.data?.buckets[event.detail.index];
        if (!bucket) return;
        const next = drillDown(this.period);
        if (next === null) {
            this.selected = event.detail.index;
            return;
        }
        if (bucket.hours === 0 && bucket.missing === 0) return; // the future: nothing to show
        this.go(next, bucket.start.slice(0, 10));
    }

    private renderNow(where: "wide" | "narrow") {
        if (!this.data?.next) return nothing;
        return html`<button class=${`now ${where}`} @click=${() => this.go(this.period, undefined)}>
            ${t(`stats.nav.current.${this.period}`)}
        </button>`;
    }

    private renderTop(data: StatsResponse | undefined) {
        const title = data ? periodTitle(this.period, data.first, data.end) : "";
        // "Back to now": in the period row on a wide screen, next to the title on a phone; the
        // arrows never move (17.11).
        return html`<div class="top">
            <div class="period-row">
            <voltems-segmented
                .label=${t("stats.period.label")}
                .options=${PERIODS.map((p) => ({ value: p, label: t(`stats.period.${p}`) }))}
                .value=${this.period}
                @value-changed=${(e: CustomEvent<{ value: StatsPeriod }>) => this.go(e.detail.value, this.anchor)}
            ></voltems-segmented>
            ${this.renderNow("wide")}
            </div>
            <div class="nav">
                <button
                    class="arrow"
                    aria-label=${t("stats.nav.prev")}
                    ?disabled=${!data?.prev}
                    @click=${() => data?.prev && this.go(this.period, data.prev)}
                >
                    <voltems-icon .path=${mdiChevronLeft}></voltems-icon>
                </button>
                <span class="title">${title} ${this.renderNow("narrow")}</span>
                <button
                    class="arrow"
                    aria-label=${t("stats.nav.next")}
                    ?disabled=${!data?.next}
                    @click=${() => data?.next && this.go(this.period, data.next)}
                >
                    <voltems-icon .path=${mdiChevronRight}></voltems-icon>
                </button>
            </div>
        </div>`;
    }

    private renderBanners(data: StatsResponse) {
        const fill = data.backfill;
        return html`${
            fill.running
                ? html`<div class="banner info" role="status">
                      ${t("stats.backfill.running", { done: fill.done, total: fill.total })}
                  </div>`
                : nothing
        }${
            data.totals.missing > 0
                ? html`<div class="banner" role="status">
                      ${t("stats.missing", { hours: data.totals.missing })}
                  </div>`
                : nothing
        }`;
    }

    private renderToggles() {
        return html`<div class="toggles">
            <voltems-segmented
                small
                .label=${t("stats.unit.label")}
                .options=${[
                    { value: "pln", label: t("stats.unit.pln") },
                    { value: "kwh", label: t("stats.unit.kwh") },
                ]}
                .value=${this.unit}
                @value-changed=${(e: CustomEvent<{ value: StatsUnit }>) => {
                    this.unit = e.detail.value;
                    remember(KEYS.unit, this.unit);
                }}
            ></voltems-segmented>
            <voltems-segmented
                small
                .label=${t("prices.view.label")}
                .options=${[
                    { value: "chart", label: t("prices.view.chart"), icon: mdiChartBar },
                    { value: "list", label: t("prices.view.list"), icon: mdiFormatListBulleted },
                ]}
                .value=${this.view}
                @value-changed=${(e: CustomEvent<{ value: BucketsView }>) => {
                    this.view = e.detail.value;
                    remember(KEYS.view, this.view);
                }}
            ></voltems-segmented>
        </div>`;
    }

    private renderBuckets(data: StatsResponse) {
        return html`<voltems-card heading=${t("stats.chart.title")} @bucket-select=${this.onBucket}>
            ${this.renderToggles()}
            ${
                this.view === "chart"
                    ? html`<voltems-stats-chart
                              .buckets=${data.buckets}
                              .period=${this.period}
                              .unit=${this.unit}
                              .selected=${this.selected}
                              .timeZone=${this.timeZone}
                              .locale=${this.locale}
                          ></voltems-stats-chart>
                          <div class="legend">
                              <span><i class="sold"></i>${t("stats.legend.sold")}</span>
                              <span><i class="bought"></i>${t("stats.legend.bought")}</span>
                              ${
                                  this.period !== "day"
                                      ? html`<span class="hint">${t("stats.legend.drill")}</span>`
                                      : nothing
                              }
                          </div>`
                    : html`<voltems-stats-table
                          .buckets=${data.buckets}
                          .period=${this.period}
                          .selected=${this.selected}
                          .timeZone=${this.timeZone}
                          .locale=${this.locale}
                      ></voltems-stats-table>`
            }
            ${data.backfilled ? html`<p class="note">${t("stats.backfilled")}</p>` : nothing}
        </voltems-card>`;
    }

    private renderHour(data: StatsResponse | undefined) {
        const b = this.selected >= 0 ? data?.buckets[this.selected] : undefined;
        const l = this.locale;
        return html`<voltems-overlay
            heading=${b ? rowLabel(b, "day", this.timeZone) : ""}
            .open=${b !== undefined}
            @closed=${() => {
                this.selected = -1;
            }}
        >
            ${
                b
                    ? html`<ul class="details">
                          <li>
                              ${t("stats.hour.sold", { pln: formatMoney(b.sold_pln, { locale: l }), kwh: formatEnergy(b.sold_kwh, l) })}
                          </li>
                          <li>
                              ${t("stats.hour.bought", { pln: formatMoney(b.bought_pln, { locale: l }), kwh: formatEnergy(b.bought_kwh, l) })}
                          </li>
                          <li>
                              ${t("stats.hour.energy", { pv: formatEnergy(b.pv_kwh, l), load: formatEnergy(b.load_kwh, l) })}
                          </li>
                          <li>
                              ${t("stats.hour.battery", { chg: formatEnergy(b.charge_kwh, l), dis: formatEnergy(b.discharge_kwh, l) })}
                          </li>
                          ${b.missing > 0 ? html`<li class="warn">${t("stats.hour.missing")}</li>` : nothing}
                      </ul>`
                    : nothing
            }
        </voltems-overlay>`;
    }

    override render() {
        const p = this.payload;
        if (!p?.configured) {
            return html`<voltems-card><p class="center">${t(p ? "status.not_configured.body" : "status.connecting")}</p></voltems-card>`;
        }
        const data = this.data;
        return html`
            ${this.renderTop(data)}
            ${this.failed ? html`<div class="banner error" role="alert">${t("stats.error")}</div>` : nothing}
            ${
                !data
                    ? html`<voltems-card><p class="center">${t("stats.loading")}</p></voltems-card>`
                    : html`${this.renderBanners(data)}
                          <div class="stack">
                              <voltems-stats-tiles .totals=${data.totals} .locale=${this.locale}></voltems-stats-tiles>
                              ${this.renderBuckets(data)}
                          </div>`
            }
            ${this.renderHour(data)}
        `;
    }

    static override styles = css`
        :host {
            display: block;
        }
        .top {
            display: grid;
            gap: var(--vem-space-2);
            margin-bottom: var(--vem-space-3);
        }
        .period-row {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: var(--vem-space-2);
        }
        .nav {
            display: flex;
            align-items: center;
            gap: var(--vem-space-1);
        }
        .title {
            flex: 1;
            text-align: center;
            font-weight: 600;
            font-size: 15px;
        }
        button {
            font: inherit;
            color: var(--vem-text);
            background: var(--vem-surface-2);
            border: 1px solid var(--vem-border);
            border-radius: var(--vem-radius-pill);
            cursor: pointer;
        }
        button:disabled {
            opacity: 0.35;
            cursor: default;
        }
        .arrow {
            position: relative;
            display: grid;
            place-items: center;
            width: 36px;
            height: 36px;
            padding: 0;
        }
        /* 44 px to tap, the arrow still looks 36 px. */
        .arrow::before {
            content: "";
            position: absolute;
            inset: -4px;
            border-radius: 50%;
        }
        .arrow voltems-icon {
            --vem-icon-size: 28px;
        }
        .now {
            position: relative;
            padding: 6px 12px;
            font-size: 13px;
        }
        /* 44 px to tap, the pill keeps its size. */
        .now::before {
            content: "";
            position: absolute;
            inset: -8px 0;
        }
        .now.narrow::before {
            inset: -12px 0;
        }
        .now.narrow {
            display: none;
            padding: 2px 10px;
            font-size: 12px;
            font-weight: 500;
            vertical-align: 1px;
        }
        @media (max-width: 600px) {
            .now.wide {
                display: none;
            }
            .now.narrow {
                display: inline-block;
            }
        }
        .stack {
            display: grid;
            gap: var(--vem-space-3);
        }
        .toggles {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            gap: var(--vem-space-2);
            margin-bottom: var(--vem-space-2);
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
            width: 10px;
            height: 10px;
            border-radius: 3px;
            margin-right: 6px;
            vertical-align: -1px;
        }
        .legend i.sold {
            background: var(--vem-grid-export);
        }
        .legend i.bought {
            background: var(--vem-grid-import);
        }
        .hint {
            color: var(--vem-text-3);
        }
        .note {
            margin: var(--vem-space-2) 0 0;
            font-size: 12px;
            color: var(--vem-text-3);
        }
        .details {
            margin: 0;
            padding-left: 18px;
            display: grid;
            gap: 6px;
            font-size: 14px;
        }
        .warn {
            color: var(--vem-warning);
        }
    `;
}

defineOnce("voltems-view-stats", VoltemsViewStats);
