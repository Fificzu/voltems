import {
    mdiCashMinus,
    mdiCashPlus,
    mdiChartLine,
    mdiTransmissionTower,
    mdiTransmissionTowerExport,
} from "@mdi/js";
import { css, html } from "lit";
import "../components/voltems-stat-tile";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatPrice } from "../lib/format";
import { dayStats, hourLabel } from "../lib/prices";
import { type PricesDay, RowsElement, zoneLabel } from "./rows-element";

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

defineOnce("voltems-prices-summary", VoltemsPricesSummary);
