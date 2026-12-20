import { mdiChevronLeft, mdiChevronRight } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-icon";
import { defineOnce } from "../define";
import { t, uiLocale } from "../i18n/i18n";
import { formatMoney, formatNumber } from "../lib/format";
import { planActionKey } from "../lib/schedule";
import { controls } from "../styles/controls";
import type { AutoHistory, HistoryHour, PlanAction } from "../types/admin";
import type { HomeAssistant } from "../types/hass";

const MODE_CLASS: Record<PlanAction, string> = {
    self_use: "m-normal",
    hold: "m-normal hold",
    grid_charge: "m-charge",
    battery_sell: "m-sell",
};

function num(value: number | null | undefined, digits = 2, signed = false): string {
    if (value == null) return "—";
    const text = formatNumber(Math.abs(value), digits);
    if (value < 0) return `−${text}`;
    return signed && value > 0 ? `+${text}` : text;
}

/**
 * Plan vs reality (D-092): the AUTO plan in force each hour against Statistics, for a day of
 * the last week. Fetches `voltems/auto/history` itself; `revision` (AUTO) triggers a refresh.
 */
export class VoltemsScheduleActual extends LitElement {
    static override properties = {
        hass: { attribute: false },
        timeZone: {},
        revision: { type: Number },
        history: { state: true },
        day: { state: true },
        failed: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare timeZone: string | undefined;
    declare revision: number;
    declare history: AutoHistory | undefined;
    /** Shown day (ISO); undefined = today. */
    declare day: string | undefined;
    declare failed: boolean;
    private fetched = "";

    constructor() {
        super();
        this.hass = undefined;
        this.timeZone = undefined;
        this.revision = 0;
        this.history = undefined;
        this.day = undefined;
        this.failed = false;
    }

    protected override updated(): void {
        const key = `${this.day ?? ""}|${this.revision}`;
        if (!this.hass || key === this.fetched) return;
        this.fetched = key;
        void this.load();
    }

    private async load(): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        try {
            this.history = await hass.connection.sendMessagePromise<AutoHistory>({
                type: "voltems/auto/history",
                ...(this.day ? { date: this.day } : {}),
            });
            this.failed = false;
        } catch (err) {
            console.error("[voltems] plan history failed", err);
            this.failed = true;
        }
    }

    private hour(iso: string): string {
        return new Intl.DateTimeFormat(uiLocale(), {
            hour: "2-digit",
            minute: "2-digit",
            timeZone: this.timeZone,
        }).format(new Date(iso));
    }

    private dayLabel(h: AutoHistory): string {
        if (!h.next) return t("schedule.actual.today");
        const [y, m, d] = h.date.split("-");
        return `${d}.${m}.${y}`;
    }

    private renderNav(h: AutoHistory) {
        return html`<div class="nav">
            <button
                class="arrow"
                ?disabled=${!h.prev}
                aria-label=${t("schedule.actual.prev")}
                @click=${() => {
                    this.day = h.prev ?? undefined;
                }}
            >
                <voltems-icon .path=${mdiChevronLeft}></voltems-icon>
            </button>
            <strong>${this.dayLabel(h)}</strong>
            <button
                class="arrow"
                ?disabled=${!h.next}
                aria-label=${t("schedule.actual.next")}
                @click=${() => {
                    this.day = h.next ?? undefined;
                }}
            >
                <voltems-icon .path=${mdiChevronRight}></voltems-icon>
            </button>
        </div>`;
    }

    private renderTotals(h: AutoHistory) {
        const s = h.totals;
        if (!s.hours) return html`<p class="muted">${t("schedule.actual.empty")}</p>`;
        const worse = s.difference_pln > 0.005;
        return html`<div class="totals">
            <div>
                <span class="muted">${t("schedule.actual.plan")}</span>
                <strong>${formatMoney(s.planned_pln)}</strong>
            </div>
            <div>
                <span class="muted">${t("schedule.actual.reality")}</span>
                <strong>${formatMoney(s.actual_pln)}</strong>
            </div>
            <div>
                <span class="muted">${t("schedule.actual.difference")}</span>
                <strong class=${worse ? "worse" : "better"}>${formatMoney(s.difference_pln, { sign: "both" })}</strong>
            </div>
        </div>
        <p class="small muted">${t("schedule.actual.hours", { hours: s.hours })}</p>`;
    }

    private renderRow(row: HistoryHour) {
        const p = row.planned;
        const a = row.actual;
        // Future hours are on the Plan tab; here only hours that started.
        if ((!p && !a) || new Date(row.start).getTime() > Date.now()) return nothing;
        return html`<li>
            <div class="line">
                <span class="time">${this.hour(row.start)}</span>
                ${
                    p
                        ? html`<span class="mode-chip ${MODE_CLASS[p.action]}">${t(`plan.action.${planActionKey(p)}`)}</span>`
                        : html`<span class="muted small">${t("schedule.actual.no_plan")}</span>`
                }
                <span class="cost">${formatMoney(a?.cost, { unit: false })} / ${formatMoney(p?.cost)}</span>
            </div>
            <div class="detail muted">
                ${t("schedule.actual.grid", { actual: num(a?.net_kwh, 1, true), plan: num(p?.net_kwh, 1, true) })}
                ${
                    p
                        ? html` · ${t("schedule.actual.soc", {
                              actual: row.soc_actual == null ? "—" : Math.round(row.soc_actual),
                              plan: Math.round(p.soc_start),
                          })}`
                        : nothing
                }
            </div>
        </li>`;
    }

    override render() {
        const h = this.history;
        return html`<voltems-card .heading=${t("schedule.actual.title")}>
            <p class="small muted">${t("schedule.actual.intro")}</p>
            ${this.failed ? html`<p class="note error" role="alert">${t("schedule.error")}</p>` : nothing}
            ${
                !h
                    ? html`<p class="muted">${t("schedule.loading")}</p>`
                    : html`${this.renderNav(h)} ${this.renderTotals(h)}
                          <p class="small muted legend">${t("schedule.actual.legend")}</p>
                          <ul>
                              ${h.hours.map((row) => this.renderRow(row))}
                          </ul>`
            }
        </voltems-card>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .muted {
                color: var(--vem-text-2);
            }
            .small {
                font-size: 12px;
            }
            .nav {
                display: flex;
                align-items: center;
                justify-content: space-between;
                margin: var(--vem-space-2) 0;
            }
            .arrow {
                position: relative;
                display: grid;
                place-items: center;
                width: 36px;
                height: 36px;
                padding: 0;
                color: var(--vem-text);
                background: var(--vem-surface-2);
                border: 1px solid var(--vem-border);
                border-radius: var(--vem-radius-pill);
                cursor: pointer;
            }
            .arrow:disabled {
                opacity: 0.35;
                cursor: default;
            }
            /* 44 px to tap, the arrow still looks 36 px. */
            .arrow::before {
                content: "";
                position: absolute;
                inset: -4px;
                border-radius: 50%;
            }
            .arrow voltems-icon {
                --vem-icon-size: 28px;
            }
            .totals {
                display: grid;
                grid-template-columns: repeat(3, 1fr);
                gap: var(--vem-space-2);
            }
            .totals div {
                display: grid;
                gap: 2px;
            }
            .totals .muted {
                font-size: 12px;
            }
            .worse {
                color: var(--vem-warning);
            }
            .better {
                color: var(--vem-accent);
            }
            .legend {
                margin-top: var(--vem-space-3);
            }
            ul {
                list-style: none;
                margin: 0;
                padding: 0;
            }
            li {
                padding: var(--vem-space-2) 0;
                border-bottom: 1px solid var(--vem-border);
            }
            li:last-child {
                border-bottom: 0;
            }
            .line {
                display: flex;
                align-items: center;
                gap: var(--vem-space-2);
            }
            .time {
                font-variant-numeric: tabular-nums;
                min-width: 44px;
            }
            .cost {
                margin-left: auto;
                font-variant-numeric: tabular-nums;
            }
            .detail {
                margin-top: 2px;
                font-size: 12px;
            }
            .mode-chip.hold {
                border-style: dashed;
            }
        `,
    ];
}

defineOnce("voltems-schedule-actual", VoltemsScheduleActual);
