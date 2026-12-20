import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-overlay";
import "../components/voltems-price-chart";
import "../components/voltems-segmented";
import { mdiChartBar, mdiFormatListBulleted } from "@mdi/js";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { currentIndex } from "../lib/prices";
import type { HomeAssistant } from "../types/hass";
import type { PricesResponse, VoltemsPayload } from "../types/payload";
import "./price-breakdown";
import "./prices-best";
import "./prices-ribbon";
import "./prices-summary";
import "./prices-table";
import type { PricesDay } from "./rows-element";

/** Hours as a chart + table (default) or as a bar list; remembered per browser (D-050). */
type HoursView = "chart" | "list";
const VIEW_KEY = "voltems.prices.view";

function storedView(): HoursView {
    try {
        return localStorage.getItem(VIEW_KEY) === "list" ? "list" : "chart";
    } catch {
        return "chart";
    }
}

/** Same breakpoint as the side panel in the styles below. */
const WIDE = "(min-width: 870px)";

/**
 * Prices screen (docs/06-ui.md): today/tomorrow, tiles, chart + table, breakdown sheet.
 * Desktop (>= 870 px, 17.11): the hours card takes 3/5, a side panel 2/5 with the breakdown of
 * the best hours (next 24 h) and the breakdown of the hovered, clicked or current hour; a click pins an hour instead of
 * opening the sheet.
 */
export class VoltemsViewPrices extends LitElement {
    static override properties = {
        hass: { attribute: false },
        payload: { attribute: false },
        locale: {},
        day: { state: true },
        data: { state: true },
        failed: { state: true },
        selected: { state: true },
        hoursView: { state: true },
        hovered: { state: true },
        pinned: { state: true },
        next: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare payload: VoltemsPayload | undefined;
    declare locale: string | undefined;
    declare day: PricesDay;
    declare data: PricesResponse | undefined;
    declare failed: boolean;
    declare selected: number;
    declare hoursView: HoursView;
    /** Hour under the mouse (chart or table), -1 when none. */
    declare hovered: number;
    /** Hour clicked on desktop: shown in the side panel until another click or a day change. */
    declare pinned: number;
    /** Tomorrow's prices on today's tab, for the best hours over the next 24 h. */
    declare next: PricesResponse | undefined;

    /** What the last request was for; a change triggers a refetch. */
    private fetchedKey = "";

    constructor() {
        super();
        this.hass = undefined;
        this.payload = undefined;
        this.locale = undefined;
        this.day = "today";
        this.data = undefined;
        this.failed = false;
        this.selected = -1;
        this.hoursView = storedView();
        this.hovered = -1;
        this.pinned = -1;
        this.next = undefined;
    }

    private get timeZone(): string | undefined {
        return this.hass?.config?.time_zone;
    }

    protected override updated(): void {
        const p = this.payload;
        if (!this.hass || !p?.configured) return;
        // Refetch on a new day tab, new prices (revision) or a new hour (current row moves).
        const key = `${this.day}|${p.prices?.revision ?? 0}|${p.prices?.now?.start ?? ""}`;
        if (key === this.fetchedKey) return;
        this.fetchedKey = key;
        void this.fetch();
        if (this.day === "today") void this.fetchNext();
    }

    /** Tomorrow's rows for the side panel; a failure just leaves the window at today's hours. */
    private async fetchNext(): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        try {
            this.next = await hass.connection.sendMessagePromise<PricesResponse>({
                type: "voltems/prices/get",
                day: "tomorrow",
            });
        } catch (err) {
            console.error("[voltems] prices/get (tomorrow) failed", err);
            this.next = undefined;
        }
    }

    private async fetch(): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        const day = this.day;
        try {
            const data = await hass.connection.sendMessagePromise<PricesResponse>({
                type: "voltems/prices/get",
                day,
            });
            if (day === this.day) {
                this.data = data;
                this.failed = false;
            }
        } catch (err) {
            console.error("[voltems] prices/get failed", err);
            this.failed = true;
        }
    }

    private setDay(day: PricesDay): void {
        if (day === this.day) return;
        this.day = day;
        this.data = undefined;
        this.selected = -1;
        this.pinned = -1;
        this.hovered = -1;
    }

    private setHoursView(view: HoursView): void {
        this.hoursView = view;
        try {
            localStorage.setItem(VIEW_KEY, view);
        } catch {
            // Private mode: the choice is just not remembered.
        }
    }

    /** Phone: the breakdown sheet. Desktop: the side panel shows the hour (no sheet). */
    private onHour(event: CustomEvent<{ index: number }>): void {
        if (window.matchMedia(WIDE).matches) this.pinned = event.detail.index;
        else this.selected = event.detail.index;
    }

    private onHover(event: CustomEvent<{ index: number }>): void {
        this.hovered = event.detail.index;
    }

    private renderTop() {
        const tariff = this.data?.tariff;
        return html`<div class="top">
            <voltems-segmented
                .label=${t("prices.day.label")}
                .options=${[
                    { value: "today", label: t("prices.day.today") },
                    { value: "tomorrow", label: t("prices.day.tomorrow") },
                ]}
                .value=${this.day}
                @value-changed=${(e: CustomEvent<{ value: PricesDay }>) => this.setDay(e.detail.value)}
            ></voltems-segmented>
            ${
                tariff
                    ? html`<span class="tariff" title=${`${tariff.osd} · ${tariff.seller}`}>
                          ${tariff.tariff} · ${tariff.dynamic_entity ? t("prices.dynamic") : tariff.product}${
                              tariff.verified
                                  ? nothing
                                  : html` <em>(${t("prices.unverified")})</em>`
                          }
                      </span>`
                    : nothing
            }
        </div>`;
    }

    override render() {
        const p = this.payload;
        if (!p?.configured) {
            return html`<voltems-card><p class="center">${t(p ? "status.not_configured.body" : "status.connecting")}</p></voltems-card>`;
        }
        const data = this.data;
        const rows = data?.rows ?? [];
        const current = this.day === "today" ? currentIndex(rows, new Date()) : -1;
        const tz = this.timeZone;
        const selectedRow = this.selected >= 0 ? rows[this.selected] : undefined;

        return html`
            ${this.renderTop()}
            ${
                data && !data.tariff
                    ? html`<div class="banner" role="status"><strong>${t("prices.no_tariff.title")}</strong> ${t("prices.no_tariff.body")}</div>`
                    : nothing
            }
            ${
                data && !data.rce_complete
                    ? html`<div class="banner info" role="status">${t(this.day === "tomorrow" ? "prices.rce_pending" : "prices.rce_incomplete")}</div>`
                    : nothing
            }
            ${this.failed ? html`<div class="banner error" role="alert">${t("prices.error")}</div>` : nothing}
            ${
                !data
                    ? html`<voltems-card><p class="center">${t("prices.loading")}</p></voltems-card>`
                    : html`<div class="stack" @hour-select=${this.onHour} @hour-hover=${this.onHover}>
                          <voltems-prices-summary
                              .rows=${rows}
                              .current=${current}
                              .day=${this.day}
                              .timeZone=${tz}
                              .locale=${this.locale}
                          ></voltems-prices-summary>
                          ${
                              this.hoursView === "chart"
                                  ? this.renderChart(rows, current)
                                  : this.renderList(rows, current)
                          }
                      </div>`
            }
            <voltems-overlay
                heading=${t("prices.breakdown.title")}
                .open=${selectedRow !== undefined}
                @closed=${() => {
                    this.selected = -1;
                }}
            >
                <voltems-price-breakdown
                    .row=${selectedRow}
                    .prices=${data}
                    .timeZone=${tz}
                    .locale=${this.locale}
                ></voltems-price-breakdown>
            </voltems-overlay>
        `;
    }

    private renderViewToggle() {
        return html`<voltems-segmented
            slot="action"
            small
            .label=${t("prices.view.label")}
            .options=${[
                { value: "chart", label: t("prices.view.chart"), icon: mdiChartBar },
                { value: "list", label: t("prices.view.list"), icon: mdiFormatListBulleted },
            ]}
            .value=${this.hoursView}
            @value-changed=${(e: CustomEvent<{ value: HoursView }>) => this.setHoursView(e.detail.value)}
        ></voltems-segmented>`;
    }

    private renderChart(rows: PricesResponse["rows"], current: number) {
        return html`<voltems-card heading=${t("prices.chart.title")}>
                ${this.renderViewToggle()}
                <voltems-price-chart
                    .rows=${rows}
                    .current=${current}
                    .selected=${this.selected >= 0 ? this.selected : this.pinned}
                    .timeZone=${this.timeZone}
                    .locale=${this.locale}
                ></voltems-price-chart>
                <div class="legend">
                    <span><i class="buy"></i>${t("prices.legend.buy")}</span>
                    <span><i class="sell"></i>${t("prices.legend.sell")}</span>
                    <span><i class="cheap"></i>${t("prices.legend.cheap")}</span>
                </div>
            </voltems-card>
            <div class="hours">
                <voltems-card heading=${t("prices.table.title")}>
                    <voltems-prices-table
                        .rows=${rows}
                        .current=${current}
                        .timeZone=${this.timeZone}
                        .locale=${this.locale}
                    ></voltems-prices-table>
                </voltems-card>
                ${this.renderAside(rows, current)}
            </div>`;
    }

    /** Desktop side panel: the best hours, then the breakdown of the hovered, pinned or current hour. */
    private renderAside(rows: PricesResponse["rows"], current: number) {
        const shown =
            [this.hovered, this.pinned, current, 0].find((i) => i >= 0 && i < rows.length) ?? -1;
        return html`<aside class="side">
            <voltems-card heading=${t("prices.best.title")}>
                <voltems-prices-best
                    .rows=${rows}
                    .next=${this.day === "today" ? (this.next?.rows ?? []) : []}
                    .current=${current}
                    .timeZone=${this.timeZone}
                    .locale=${this.locale}
                ></voltems-prices-best>
            </voltems-card>
            <voltems-card heading=${t("prices.breakdown.title")}>
                <voltems-price-breakdown
                    .row=${rows[shown]}
                    .prices=${this.data}
                    .timeZone=${this.timeZone}
                    .locale=${this.locale}
                ></voltems-price-breakdown>
            </voltems-card>
        </aside>`;
    }

    private renderList(rows: PricesResponse["rows"], current: number) {
        return html`<div class="hours"><voltems-card heading=${t("prices.table.title")}>
            ${this.renderViewToggle()}
            <div class="legend top-legend">
                <span><i class="buy"></i>${t("prices.legend.buy")}</span>
                <span><i class="sell"></i>${t("prices.legend.sell")}</span>
                <span><i class="dot"></i>${t("prices.legend.cheap")}</span>
            </div>
            <voltems-prices-ribbon
                .rows=${rows}
                .current=${current}
                .timeZone=${this.timeZone}
                .locale=${this.locale}
            ></voltems-prices-ribbon>
        </voltems-card>
        ${this.renderAside(rows, current)}</div>`;
    }

    static override styles = css`
        :host {
            display: block;
        }
        .top {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: var(--vem-space-2);
            margin-bottom: var(--vem-space-3);
        }
        .tariff {
            font-size: 13px;
            color: var(--vem-text-2);
        }
        .tariff em {
            color: var(--vem-warning);
            font-style: normal;
        }
        .stack {
            display: grid;
            gap: var(--vem-space-3);
        }
        /* Phone: hours only. Desktop: hours 3/5, side panel 2/5 that stays in view. */
        .hours {
            display: grid;
            gap: var(--vem-space-3);
            align-items: start;
        }
        .side {
            display: none;
        }
        @media (min-width: 870px) {
            .hours {
                grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
            }
            .side {
                display: grid;
                gap: var(--vem-space-3);
                position: sticky;
                top: calc(var(--vem-header-height) + var(--vem-space-3));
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
        .top-legend {
            margin: 0 0 var(--vem-space-2);
        }
        .legend i {
            display: inline-block;
            width: 10px;
            height: 10px;
            border-radius: 3px;
            margin-right: 6px;
            vertical-align: -1px;
        }
        .legend i.buy {
            height: 3px;
            vertical-align: 2px;
            background: var(--vem-grid-import);
        }
        .legend i.sell {
            background: var(--vem-grid-export);
        }
        .legend i.dot {
            width: 6px;
            height: 6px;
            border-radius: 50%;
            vertical-align: 1px;
            background: var(--vem-grid-export);
        }
        .legend i.cheap {
            background: var(--vem-surface-3);
            border: 1px solid var(--vem-border);
        }
    `;
}

defineOnce("voltems-view-prices", VoltemsViewPrices);
