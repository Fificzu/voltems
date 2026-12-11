/**
 * Price columns of the hour lists (AUTO plan and Manual draft, D-111): buy and sell price per
 * hour, the one that decides the hour highlighted in its mode's colour (buy when charging from
 * the grid, sell when selling), "≈" for an estimated sell price, italics for tomorrow's price
 * of an hour already gone today (D-114).
 *
 * Column heads: full words when there is room, short words on a phone (V2, chosen
 * on 16.11 over icons with a legend).
 */
import { css, html, nothing } from "lit";
import { t } from "../i18n/i18n";
import { formatPln } from "../lib/prices";

export type ColumnKind = "soc" | "buy" | "sell";

/** Head of a numeric column: the word, a short one on a phone. */
export function headCell(kind: ColumnKind) {
    const full = t(`schedule.columns.${kind}`);
    return html`<span class="col-head ${kind}" title=${full}
        ><span class="h-full">${full}</span
        ><span class="h-narrow">${t(`schedule.columns.${kind}_short`)}</span></span
    >`;
}

/** A price, highlighted when it decides the hour; "≈" when estimated. */
export function priceCell(
    kind: "buy" | "sell",
    value: number | null | undefined,
    decides: boolean,
    estimated = false,
    locale?: string,
    nextDay = false,
) {
    return html`<span class="price ${kind} ${decides ? "decides" : ""} ${nextDay ? "next-day" : ""}"
        >${estimated && value != null ? "≈" : ""}${formatPln(value, locale)}</span
    >`;
}

/** Line under a list: the unit, what "≈" and the italics mean. */
export function priceLegend(estimated = false, nextDay = false) {
    return html`<p class="price-legend">
        ${t("schedule.columns.unit")} ${estimated ? t("schedule.columns.estimated") : nothing}
        ${nextDay ? t("schedule.columns.next_day") : nothing}
    </p>`;
}

/** Styles for the above; the host must be an inline-size container. */
export const priceColumnStyles = css`
    .col-head {
        text-align: right;
    }
    .h-narrow {
        display: none;
    }
    .price {
        text-align: right;
        font-variant-numeric: tabular-nums;
    }
    .price.decides {
        font-weight: 600;
    }
    .price.next-day {
        font-style: italic;
    }
    .price.buy.decides {
        color: var(--vem-pv);
    }
    .price.sell.decides {
        color: var(--vem-grid-export);
    }
    .price-legend {
        margin: var(--vem-space-2) 0 0;
        font-size: 12px;
        color: var(--vem-text-2);
    }
    @container (max-width: 420px) {
        .h-full {
            display: none;
        }
        .h-narrow {
            display: inline;
        }
    }
`;
