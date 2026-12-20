/** Cards of the Prices view: summary tiles, hour table, hour list, breakdown. */
import {
    mdiCashMinus,
    mdiCashPlus,
    mdiChartLine,
    mdiTransmissionTower,
    mdiTransmissionTowerExport,
} from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-stat-tile";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatPrice } from "../lib/format";
import {
    cheapZone,
    dayStats,
    formatPln,
    hourLabel,
    hourRange,
    hourRanges,
    level,
} from "../lib/prices";
import { shared } from "../styles/tokens";
import type { PriceRow, PricesResponse } from "../types/payload";

export type PricesDay = "today" | "tomorrow";

function zoneLabel(zone: string | null): string {
    return zone ? t(`prices.zone.${zone}`) : "";
}

function selectHour(el: HTMLElement, index: number): void {
    el.dispatchEvent(
        new CustomEvent("hour-select", { detail: { index }, bubbles: true, composed: true }),
    );
}

/** Mouse over an hour (-1: left the list): the side panel follows it on desktop. */
function hoverHour(el: HTMLElement, index: number): void {
    el.dispatchEvent(
        new CustomEvent("hour-hover", { detail: { index }, bubbles: true, composed: true }),
    );
}

abstract class RowsElement extends LitElement {
    static override properties = {
        rows: { attribute: false },
        current: { type: Number },
        timeZone: { attribute: false },
        locale: {},
    };

    declare rows: PriceRow[];
    declare current: number;
    declare timeZone: string | undefined;
    declare locale: string | undefined;

    constructor() {
        super();
        this.rows = [];
        this.current = -1;
        this.timeZone = undefined;
        this.locale = undefined;
    }
}

/** 2x2 KPI tiles; "now" for today, buy extremes for tomorrow. */
export class VoltemsPricesSummary extends RowsElement {
    static override properties = { ...RowsElement.properties, day: {} };

    declare day: PricesDay;

    override render() {
        const rows = this.rows;
        const stats = dayStats(rows);
        const now = this.current >= 0 ? rows[this.current] : undefined;
        const at = (key: string, index: number | undefined) =>
            index === undefined
                ? t(`${key}_label`)
                : t(key, { hour: hourLabel(rows[index]?.start ?? "", this.timeZone) });
        const tiles =
            this.day === "today"
                ? [
                      {
                          icon: mdiTransmissionTower,
                          tone: "grid_import",
                          value: formatPrice(now?.buy_final_pln_kwh, this.locale),
                          label: `${t("prices.tiles.now_buy")}${now?.zone ? ` · ${zoneLabel(now.zone)}` : ""}`,
                      },
                      {
                          icon: mdiTransmissionTowerExport,
                          tone: "grid_export",
                          value: formatPrice(now?.sell_final_pln_kwh, this.locale),
                          label: t("prices.tiles.now_sell"),
                      },
                  ]
                : [
                      {
                          icon: mdiCashMinus,
                          tone: "grid_import",
                          value: formatPrice(stats.buyMin?.value, this.locale),
                          label: at("prices.tiles.buy_min", stats.buyMin?.index),
                      },
                      {
                          icon: mdiCashPlus,
                          tone: "grid_import",
                          value: formatPrice(stats.buyMax?.value, this.locale),
                          label: at("prices.tiles.buy_max", stats.buyMax?.index),
                      },
                  ];
        tiles.push(
            {
                icon: mdiCashPlus,
                tone: "grid_export",
                value: formatPrice(stats.sellMax?.value, this.locale),
                label: at("prices.tiles.best_sell", stats.sellMax?.index),
            },
            {
                icon: mdiChartLine,
                tone: "grid_export",
                value: formatPrice(stats.sellAvg, this.locale),
                label: t("prices.tiles.avg_sell"),
            },
        );
        return html`<div class="tiles">
            ${tiles.map(
                (tile) =>
                    html`<voltems-stat-tile
                        .icon=${tile.icon}
                        .tone=${tile.tone}
                        .value=${tile.value}
                        .label=${tile.label}
                    ></voltems-stat-tile>`,
            )}
        </div>`;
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

/** Chart view's hour table; current hour highlighted, sell coloured by level. */
export class VoltemsPricesTable extends RowsElement {
    override render() {
        const rows = this.rows;
        const stats = dayStats(rows);
        const cheap = cheapZone(rows);
        return html`<table>
            <thead>
                <tr>
                    <th>${t("prices.table.hour")}</th>
                    <th>${t("prices.table.zone")}</th>
                    <th class="num">${t("prices.table.buy")}</th>
                    <th class="num">${t("prices.table.sell")}</th>
                </tr>
            </thead>
            <tbody @mouseleave=${() => hoverHour(this, -1)}>
                ${rows.map((r, i) => {
                    const lvl = level(
                        r.sell_final_pln_kwh,
                        stats.sellMin?.value ?? 0,
                        stats.sellMax?.value ?? 0,
                    );
                    return html`<tr
                        class=${`${i === this.current ? "now" : ""} ${this.current >= 0 && i < this.current ? "past" : ""}`}
                        tabindex="0"
                        @click=${() => selectHour(this, i)}
                        @mouseenter=${() => hoverHour(this, i)}
                        @keydown=${(e: KeyboardEvent) => {
                            if (e.key === "Enter" || e.key === " ") selectHour(this, i);
                        }}
                    >
                        <td class="hour">${hourLabel(r.start, this.timeZone)}</td>
                        <td>
                            ${r.zone ? html`<span class=${`zone ${r.zone === cheap ? "cheap" : ""}`}>${zoneLabel(r.zone)}</span>` : nothing}
                        </td>
                        <td class="num">${formatPln(r.buy_final_pln_kwh, this.locale)}</td>
                        <td class="num sell" style=${lvl === null ? "" : `--lvl:${Math.round(lvl * 100)}%`}>
                            ${formatPln(r.sell_final_pln_kwh, this.locale)}
                        </td>
                    </tr>`;
                })}
            </tbody>
        </table>`;
    }

    static override styles = [
        shared,
        css`
            table {
                width: 100%;
                border-collapse: collapse;
                font-size: 14px;
                font-variant-numeric: tabular-nums;
            }
            th {
                text-align: left;
                font-size: 12px;
                font-weight: 500;
                color: var(--vem-text-3);
                padding: 0 8px 6px;
            }
            td {
                padding: 7px 8px;
                border-top: 1px solid var(--vem-border);
            }
            .num {
                text-align: right;
            }
            tr {
                cursor: pointer;
            }
            tr:focus-visible {
                outline: 2px solid var(--vem-accent);
                outline-offset: -2px;
            }
            tr.past td {
                color: var(--vem-text-3);
            }
            tr.now td {
                background: color-mix(in srgb, var(--vem-accent) 12%, transparent);
                font-weight: 700;
            }
            tr.now td:first-child {
                box-shadow: inset 3px 0 0 var(--vem-accent);
            }
            .zone {
                font-size: 12px;
                color: var(--vem-text-2);
            }
            .zone.cheap {
                color: var(--vem-grid-export);
            }
            .sell {
                background: color-mix(
                    in srgb,
                    var(--vem-grid-export) calc(var(--lvl, 0%) * 0.32),
                    transparent
                );
                border-radius: 4px;
            }
        `,
    ];
}

/** List view: one line per hour with BUY and SELL bars on a shared scale; dot = cheaper zone. */
export class VoltemsPricesRibbon extends RowsElement {
    override render() {
        const rows = this.rows;
        const max = Math.max(
            0.01,
            ...rows.flatMap((r) => [r.buy_final_pln_kwh ?? 0, r.sell_final_pln_kwh ?? 0]),
        );
        const pct = (v: number | null) => (v === null ? 0 : Math.max(0, (v / max) * 100));
        const cheap = cheapZone(rows);
        return html`<ol>
            ${rows.map(
                (r, i) => html`<li
                    class=${`${i === this.current ? "now" : ""} ${this.current >= 0 && i < this.current ? "past" : ""}`}
                    tabindex="0"
                    @click=${() => selectHour(this, i)}
                >
                    <span class="hour">
                        ${hourLabel(r.start, this.timeZone)}${
                            cheap && r.zone === cheap
                                ? html`<i class="dot" title=${zoneLabel(r.zone)}></i>`
                                : nothing
                        }
                    </span>
                    <span class="bars">
                        <span class="bar buy" style=${`width:${pct(r.buy_final_pln_kwh)}%`}></span>
                        <span class="bar sell" style=${`width:${pct(r.sell_final_pln_kwh)}%`}></span>
                    </span>
                    <span class="vals">
                        <span class="buy-v">${formatPln(r.buy_final_pln_kwh, this.locale)}</span>
                        <span class="sell-v">${formatPln(r.sell_final_pln_kwh, this.locale)}</span>
                    </span>
                </li>`,
            )}
        </ol>`;
    }

    static override styles = css`
        ol {
            list-style: none;
            margin: 0;
            padding: 0;
            font-variant-numeric: tabular-nums;
        }
        li {
            display: grid;
            grid-template-columns: 44px 1fr 56px;
            align-items: center;
            gap: var(--vem-space-2);
            padding: 5px 6px;
            border-radius: 8px;
            cursor: pointer;
        }
        li.past {
            opacity: 0.45;
        }
        li.now {
            background: color-mix(in srgb, var(--vem-accent) 12%, transparent);
            box-shadow: inset 3px 0 0 var(--vem-accent);
        }
        .hour {
            position: relative;
            font-size: 13px;
            color: var(--vem-text-2);
        }
        .dot {
            position: absolute;
            right: -2px;
            top: 50%;
            width: 6px;
            height: 6px;
            margin-top: -3px;
            border-radius: 50%;
            background: var(--vem-grid-export);
        }
        .bars {
            display: grid;
            gap: 3px;
        }
        .bar {
            display: block;
            height: 6px;
            border-radius: 3px;
            min-width: 2px;
        }
        .bar.buy {
            background: var(--vem-grid-import);
        }
        .bar.sell {
            background: var(--vem-grid-export);
        }
        .vals {
            display: grid;
            text-align: right;
            font-size: 12px;
            line-height: 1.25;
        }
        .buy-v {
            color: var(--vem-grid-import);
        }
        .sell-v {
            color: var(--vem-grid-export);
            font-weight: 600;
        }
    `;
}

/**
 * Desktop side panel (17.11): the 3 best SELL hours and the cheapest BUY hours (merged into
 * ranges, a zone tariff has many equal hours) over the next 24 h (today's tab, with tomorrow's
 * hours once known; each clock hour appears once), or the whole day (tomorrow's tab), plus the
 * mean BUY and the SELL spread. Clicking one of today's hours shows its price breakdown.
 */
export class VoltemsPricesBest extends RowsElement {
    static override properties = { ...RowsElement.properties, next: { attribute: false } };

    /** Tomorrow's rows (today's tab only): the window runs 24 h from the current hour. */
    declare next: PriceRow[];

    constructor() {
        super();
        this.next = [];
    }

    override render() {
        const from = Math.max(0, this.current);
        // i: index in today's rows (clickable), -1 for tomorrow's hours.
        const today = this.rows.map((r, i) => ({ r, i })).filter(({ i }) => i >= from);
        const tomorrow =
            this.current >= 0 ? this.next.slice(0, from).map((r) => ({ r, i: -1 })) : [];
        const ahead = [...today, ...tomorrow];
        const sells = ahead
            .map((e, k) => ({ ...e, k }))
            .filter(({ r }) => r.sell_final_pln_kwh !== null)
            .sort(
                (a, b) =>
                    (b.r.sell_final_pln_kwh ?? 0) - (a.r.sell_final_pln_kwh ?? 0) || a.k - b.k,
            )
            .slice(0, 3);
        const buys = ahead
            .map((e, k) => ({ ...e, k }))
            .filter(({ r }) => r.buy_final_pln_kwh !== null);
        const buyMin = buys.length
            ? Math.min(...buys.map(({ r }) => r.buy_final_pln_kwh ?? 0))
            : null;
        const cheapest =
            buyMin === null
                ? []
                : buys.filter(({ r }) => r.buy_final_pln_kwh === buyMin).map(({ k }) => k);
        const buyAvg = buys.length
            ? buys.reduce((sum, { r }) => sum + (r.buy_final_pln_kwh ?? 0), 0) / buys.length
            : null;
        const sellValues = ahead
            .map(({ r }) => r.sell_final_pln_kwh)
            .filter((v): v is number => v !== null);
        const spread = sellValues.length ? Math.max(...sellValues) - Math.min(...sellValues) : null;
        if (!sells.length && buyMin === null)
            return html`<p class="label">${t("prices.best.none")}</p>`;
        const scope =
            this.current < 0
                ? "prices.best.whole_day"
                : tomorrow.length
                  ? "prices.best.next_24h"
                  : "prices.best.from_now";
        return html`
            <p class="label scope">${t(scope)}</p>
            <h3 class="tone-grid_export">${t("prices.best.sell")}</h3>
            <ol>
                ${sells.map(({ r, i }) =>
                    i >= 0
                        ? html`<li class="pick" tabindex="0" @click=${() => selectHour(this, i)}
                              @keydown=${(e: KeyboardEvent) => {
                                  if (e.key === "Enter" || e.key === " ") selectHour(this, i);
                              }}>
                              <span>${hourRange(r.start, this.timeZone)}</span>
                              <b class="tone-grid_export">${formatPrice(r.sell_final_pln_kwh, this.locale)}</b>
                          </li>`
                        : html`<li>
                              <span>${hourRange(r.start, this.timeZone)} <span class="label">${t("prices.best.tomorrow")}</span></span>
                              <b class="tone-grid_export">${formatPrice(r.sell_final_pln_kwh, this.locale)}</b>
                          </li>`,
                )}
            </ol>
            <h3 class="tone-grid_import">${t("prices.best.buy")}</h3>
            ${
                buyMin === null
                    ? html`<p class="label">${t("prices.best.none")}</p>`
                    : html`<div class="cheap">
                          <span>${hourRanges(
                              ahead.map(({ r }) => r),
                              cheapest,
                              this.timeZone,
                          ).join(", ")}</span>
                          <b class="tone-grid_import">${formatPrice(buyMin, this.locale)}</b>
                      </div>`
            }
            <dl>
                <dt>${t("prices.best.avg_buy")}</dt>
                <dd>${formatPrice(buyAvg, this.locale)}</dd>
                <dt>${t("prices.best.spread")}</dt>
                <dd>${formatPrice(spread, this.locale)}</dd>
            </dl>
        `;
    }

    static override styles = [
        shared,
        css`
            :host {
                display: block;
                font-size: 14px;
                font-variant-numeric: tabular-nums;
            }
            .scope {
                margin: -4px 0 var(--vem-space-2);
            }
            h3 {
                margin: var(--vem-space-3) 0 var(--vem-space-1);
                font-size: 13px;
                font-weight: 600;
            }
            ol {
                list-style: none;
                margin: 0;
                padding: 0;
            }
            li,
            .cheap {
                display: flex;
                justify-content: space-between;
                gap: var(--vem-space-3);
                padding: 5px 6px;
                margin: 0 -6px;
                border-radius: 8px;
            }
            li.pick {
                cursor: pointer;
            }
            li.pick:hover,
            li.pick:focus-visible {
                background: var(--vem-surface-3);
                outline: none;
            }
            dl {
                display: grid;
                grid-template-columns: 1fr auto;
                gap: 6px var(--vem-space-3);
                margin: var(--vem-space-3) 0 0;
                padding-top: var(--vem-space-3);
                border-top: 1px solid var(--vem-border);
            }
            dt {
                color: var(--vem-text-2);
            }
            dd {
                margin: 0;
                text-align: right;
                font-weight: 600;
            }
        `,
    ];
}

/** Breakdown of one hour (shown in the bottom sheet). */
export class VoltemsPriceBreakdown extends LitElement {
    static override properties = {
        row: { attribute: false },
        prices: { attribute: false },
        timeZone: { attribute: false },
        locale: {},
    };

    declare row: PriceRow | undefined;
    declare prices: PricesResponse | undefined;
    declare timeZone: string | undefined;
    declare locale: string | undefined;

    constructor() {
        super();
        this.row = undefined;
        this.prices = undefined;
        this.timeZone = undefined;
        this.locale = undefined;
    }

    override render() {
        const r = this.row;
        const p = this.prices;
        if (!r || !p) return nothing;
        const vat = p.vat_rate;
        const vatAmount =
            r.buy_net_pln_kwh !== null && r.buy_final_pln_kwh !== null
                ? r.buy_final_pln_kwh - r.buy_net_pln_kwh
                : null;
        const negative = r.rce_pln_kwh !== null && r.rce_pln_kwh < 0;
        return html`
            <p class="sub">${hourRange(r.start, this.timeZone)}${r.zone ? ` · ${zoneLabel(r.zone)}` : ""}</p>
            <h3 class="tone-grid_import">${t("prices.breakdown.buy")}</h3>
            ${
                r.buy_final_pln_kwh === null
                    ? html`<p class="muted">${t(p.tariff ? "prices.breakdown.buy_unknown" : "prices.no_tariff.body")}</p>`
                    : html`<dl>
                          ${r.buy_components.map(
                              (c) =>
                                  html`<dt>${t(`prices.component.${c.id}`)}</dt><dd>${formatPln(c.pln_kwh, this.locale, 4)}</dd>`,
                          )}
                          <dt class="sum">${t("prices.breakdown.net")}</dt>
                          <dd class="sum">${formatPln(r.buy_net_pln_kwh, this.locale, 4)}</dd>
                          <dt>${t("prices.breakdown.vat", { rate: Math.round((vat ?? 0) * 100) })}</dt>
                          <dd>${formatPln(vatAmount, this.locale, 4)}</dd>
                          <dt class="total">${t("prices.breakdown.gross")}</dt>
                          <dd class="total">${formatPrice(r.buy_final_pln_kwh, this.locale, 4)}</dd>
                      </dl>`
            }
            <h3 class="tone-grid_export">${t("prices.breakdown.sell")}</h3>
            ${
                r.sell_final_pln_kwh === null
                    ? html`<p class="muted">${t("prices.rce_pending")}</p>`
                    : html`<dl>
                          <dt>${t("prices.breakdown.rce")}</dt>
                          <dd>${formatPln(r.rce_pln_kwh, this.locale, 4)}</dd>
                          <dt>${t("prices.breakdown.multiplier")}</dt>
                          <dd>× ${formatPln(p.sell.multiplier, this.locale, 2)}</dd>
                          <dt class="total">${t("prices.breakdown.value")}</dt>
                          <dd class="total">${formatPrice(r.sell_final_pln_kwh, this.locale, 4)}</dd>
                      </dl>
                      ${negative && p.sell.negative_as_zero ? html`<p class="muted">${t("prices.breakdown.negative_zero")}</p>` : nothing}`
            }
            <p class="note">${t("prices.breakdown.note")}</p>
        `;
    }

    static override styles = [
        shared,
        css`
            .sub {
                margin: -4px 0 var(--vem-space-3);
                color: var(--vem-text-2);
                font-size: 14px;
            }
            h3 {
                margin: var(--vem-space-3) 0 var(--vem-space-2);
                font-size: 14px;
                font-weight: 600;
            }
            dl {
                display: grid;
                grid-template-columns: 1fr auto;
                gap: 6px 0;
                margin: 0;
                font-size: 14px;
            }
            dt {
                color: var(--vem-text-2);
            }
            dd {
                margin: 0;
                padding-left: var(--vem-space-3);
                text-align: right;
                font-variant-numeric: tabular-nums;
            }
            .sum {
                border-top: 1px solid var(--vem-border);
                padding-top: 6px;
            }
            .total {
                font-weight: 700;
                color: var(--vem-text);
            }
            .note {
                margin: var(--vem-space-4) 0 0;
                font-size: 12px;
                color: var(--vem-text-3);
            }
            p.muted {
                margin: 0;
                font-size: 14px;
            }
        `,
    ];
}

defineOnce("voltems-prices-summary", VoltemsPricesSummary);
defineOnce("voltems-prices-table", VoltemsPricesTable);
defineOnce("voltems-prices-ribbon", VoltemsPricesRibbon);
defineOnce("voltems-price-breakdown", VoltemsPriceBreakdown);
defineOnce("voltems-prices-best", VoltemsPricesBest);
