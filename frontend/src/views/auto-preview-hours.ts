import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { type AutoPreview, hh, plannerText, settingText } from "../lib/auto-preview";
import { hourOf } from "../lib/prices";
import { socByHour } from "../lib/schedule";
import { controls } from "../styles/controls";
import type { HourSetting } from "../types/schedule";

const HOURS = 24;

/**
 * Every AUTO hour from now in the AUTO preview (D-125): slot, grid current, expected SOC and
 * what the planner wanted before fitting; hours that differ from the draft are marked.
 */
export class VoltemsAutoPreviewHours extends LitElement {
    static override properties = {
        preview: { attribute: false },
        draft: { attribute: false },
        timeZone: { attribute: false },
    };

    declare preview: AutoPreview | undefined;
    declare draft: readonly HourSetting[];
    declare timeZone: string | undefined;

    constructor() {
        super();
        this.preview = undefined;
        this.draft = [];
        this.timeZone = undefined;
    }

    override render() {
        const p = this.preview;
        if (!p) return nothing;
        const auto = p.schedule ?? [];
        const soc = socByHour(p.estimate, this.timeZone);
        const now = new Date().toISOString();
        const first = hourOf(now, this.timeZone);
        const order = Array.from({ length: HOURS }, (_, k) => (first + k) % HOURS);
        const planned = new Map<number, NonNullable<AutoPreview["plan_hours"]>[number]>();
        for (const ph of p.plan_hours ?? []) {
            const hour = hourOf(ph.start, this.timeZone);
            if (!planned.has(hour)) planned.set(hour, ph);
        }
        return html`<h3>${t("schedule.preview.hours")}</h3>
            <table class="hours">
                <thead>
                    <tr>
                        <th>${t("schedule.preview.col_hour")}</th>
                        <th>${t("schedule.preview.col_slot")}</th>
                        <th class="num">${t("schedule.preview.col_soc")}</th>
                        <th class="num">${t("schedule.preview.col_planner")}</th>
                    </tr>
                </thead>
                <tbody>
                    ${order.map((h) => {
                        const a = auto[h];
                        if (!a) return nothing;
                        const d = this.draft[h];
                        const differs = d && (d.mode !== a.mode || d.tou_soc !== a.tou_soc);
                        const s = soc.get(h);
                        return html`<tr class=${differs ? "differs" : ""}>
                            <td class="when">${hh(h)}</td>
                            <td><span class=${`mode-chip m-${a.mode}`}>${settingText(a, s?.start)}</span></td>
                            <td class="num">
                                ${s ? `${Math.round(s.start)} → ${Math.round(s.end)} %` : "—"}
                            </td>
                            <td class="num planner">${plannerText(planned.get(h))}</td>
                        </tr>`;
                    })}
                </tbody>
            </table>
            <p class="hint">${t("schedule.preview.hours_hint")}</p>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
            }
            p {
                margin: 0;
            }
            .hint {
                margin: var(--vem-space-1) 0 var(--vem-space-3);
                font-size: 12px;
                color: var(--vem-text-3);
            }
            .when {
                font-variant-numeric: tabular-nums;
                color: var(--vem-text-2);
            }
            h3 {
                margin: var(--vem-space-4) 0 var(--vem-space-2);
                font-size: 14px;
                font-weight: 600;
            }
            table.hours {
                width: 100%;
                border-collapse: collapse;
                font-size: 13px;
                font-variant-numeric: tabular-nums;
            }
            table.hours th {
                text-align: left;
                font-size: 12px;
                font-weight: 500;
                color: var(--vem-text-3);
                padding: 0 6px 4px;
            }
            table.hours td {
                padding: 4px 6px;
                border-top: 1px solid var(--vem-border);
            }
            table.hours .num {
                text-align: right;
                white-space: nowrap;
            }
            .planner {
                color: var(--vem-text-2);
            }
            tr.differs td:first-child {
                box-shadow: inset 3px 0 0 var(--vem-accent);
                font-weight: 600;
            }
        `,
    ];
}

defineOnce("voltems-auto-preview-hours", VoltemsAutoPreviewHours);
