import { css, html, nothing } from "lit";
import { defineOnce } from "../define";
import { cheapZone, formatPln, hourLabel } from "../lib/prices";
import { RowsElement, selectHour, zoneLabel } from "./rows-element";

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

defineOnce("voltems-prices-ribbon", VoltemsPricesRibbon);
