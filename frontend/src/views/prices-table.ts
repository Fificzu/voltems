import { css, html, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { cheapZone, dayStats, formatPln, hourLabel, level } from "../lib/prices";
import { shared } from "../styles/tokens";
import { hoverHour, RowsElement, selectHour, zoneLabel } from "./rows-element";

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

defineOnce("voltems-prices-table", VoltemsPricesTable);
