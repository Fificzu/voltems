import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatPrice } from "../lib/format";
import { formatPln, hourRange } from "../lib/prices";
import { shared } from "../styles/tokens";
import type { PriceRow, PricesResponse } from "../types/payload";
import { zoneLabel } from "./rows-element";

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

defineOnce("voltems-price-breakdown", VoltemsPriceBreakdown);
