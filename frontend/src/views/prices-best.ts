import { css, html } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatPrice } from "../lib/format";
import { hourRange, hourRanges } from "../lib/prices";
import { shared } from "../styles/tokens";
import type { PriceRow } from "../types/payload";
import { RowsElement, selectHour } from "./rows-element";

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

defineOnce("voltems-prices-best", VoltemsPricesBest);
