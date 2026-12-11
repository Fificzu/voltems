import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { type TouCell, touRows } from "../lib/schedule";
import type { Slot } from "../types/schedule";

/**
 * The 6 ToU programs laid out like the inverter's "System Work Mode" screen: grid charge, time
 * from - to (the end is the next start, the last closes the day), power, battery SOC. Cells that
 * differ from `other` are highlighted, with the other value below (`otherLabel`).
 */
export class VoltemsTouTable extends LitElement {
    static override properties = {
        slots: { attribute: false },
        other: { attribute: false },
        otherLabel: {},
    };

    declare slots: Slot[] | null;
    declare other: Slot[] | null;
    declare otherLabel: string;

    constructor() {
        super();
        this.slots = null;
        this.other = null;
        this.otherLabel = "";
    }

    private cell<T>(c: TouCell<T>, text: (v: T) => string) {
        const changed = c.other !== undefined;
        return html`<td class=${changed ? "changed" : ""}>
            <span class="box">${text(c.value)}</span>
            ${
                changed
                    ? html`<span class="other">${this.otherLabel} ${text(c.other as T)}</span>`
                    : nothing
            }
        </td>`;
    }

    override render() {
        const slots = this.slots;
        if (!slots?.length) return html`<p class="empty">—</p>`;
        const check = (on: boolean) => (on ? "✓" : "");
        return html`<table>
            <colgroup>
                <col class="prog" /><col class="grid" /><col /><col /><col /><col class="soc" />
            </colgroup>
            <thead>
                <tr>
                    <th>${t("schedule.tou.program")}</th>
                    <th class="c">${t("schedule.tou.grid")}</th>
                    <th colspan="2" class="c">${t("schedule.tou.time")}</th>
                    <th class="r">${t("schedule.tou.power")}</th>
                    <th class="r">${t("schedule.tou.soc")}</th>
                </tr>
            </thead>
            <tbody>
                ${touRows(slots, this.other).map(
                    (row) => html`<tr>
                        <td class="prog">${row.program}</td>
                        ${this.cell(row.grid, check)}
                        ${this.cell(row.from, (v) => v)}
                        ${this.cell(row.to, (v) => v)}
                        ${this.cell(row.power, (v) => String(v))}
                        ${this.cell(row.soc, (v) => `${v}%`)}
                    </tr>`,
                )}
            </tbody>
        </table>`;
    }

    static override styles = css`
        :host {
            display: block;
        }
        table {
            width: calc(100% + 8px);
            table-layout: fixed;
            border-collapse: separate;
            border-spacing: 4px 6px;
            font-variant-numeric: tabular-nums;
            margin: 0 -4px;
        }
        col.prog {
            width: 26px;
        }
        col.grid {
            width: 38px;
        }
        col.soc {
            width: 48px;
        }
        th {
            text-align: left;
            font-size: 11px;
            font-weight: 500;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: var(--vem-text-3);
        }
        th.c {
            text-align: center;
        }
        th.r {
            text-align: right;
        }
        td {
            vertical-align: top;
            text-align: center;
            font-size: 14px;
        }
        td.prog {
            text-align: left;
            padding-top: 7px;
            color: var(--vem-text-3);
            font-size: 12px;
        }
        .box {
            display: block;
            min-height: 20px;
            padding: 6px 4px;
            border-radius: 8px;
            border: 1px solid var(--vem-border);
            background: var(--vem-surface-2);
            white-space: nowrap;
            overflow: hidden;
            text-overflow: clip;
        }
        td:nth-child(2) .box {
            color: var(--vem-accent);
            font-weight: 700;
        }
        td.changed .box {
            border-color: var(--vem-warning);
            color: var(--vem-warning);
            font-weight: 600;
        }
        .other {
            display: block;
            margin-top: 2px;
            font-size: 10px;
            line-height: 1.2;
            color: var(--vem-text-3);
        }
        .empty {
            color: var(--vem-text-3);
        }
    `;
}

defineOnce("voltems-tou-table", VoltemsTouTable);
