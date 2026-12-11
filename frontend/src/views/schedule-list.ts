import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatPercent, formatPower, MISSING } from "../lib/format";
import { HOURS, hourLabel, isReserveTopUp, modeKey, rangeOfHour, socByHour } from "../lib/schedule";
import { controls } from "../styles/controls";
import type { HourSetting, ScheduleView } from "../types/schedule";
import { headCell, priceCell, priceColumnStyles, priceLegend } from "./price-columns";

function formatPrice(value: number | null, locale: string | undefined): string {
    if (value == null) return MISSING;
    return `${new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value)} zł`;
}

/** Price threshold that matters for the hour (selling, or exporting PV by price). */
function priceOf(hour: HourSetting): number | null {
    if (hour.mode === "sell") return hour.min_sell_price;
    return hour.pv_export === "by_price" ? hour.min_sell_price : null;
}

/**
 * 24 h strip (one cell per hour, coloured by mode, gaps between ToU ranges) and the hour rows
 * (table, compact on a phone). Fires `hour-open` with `{hour}` and `hour-toggle` with
 * `{hour, shift}` (Shift selects a run, like in a spreadsheet).
 */
export class VoltemsScheduleList extends LitElement {
    static override properties = {
        view: { attribute: false },
        selection: { attribute: false },
        locale: {},
        timeZone: { attribute: false },
    };

    declare view: ScheduleView | undefined;
    declare timeZone: string | undefined;
    declare selection: ReadonlySet<number>;
    declare locale: string | undefined;

    constructor() {
        super();
        this.view = undefined;
        this.selection = new Set();
        this.locale = undefined;
        this.timeZone = undefined;
    }

    /** Expected SOC at the start of each hour (the draft's estimate), for "Eksport PV". */
    private socStart = new Map<number, number>();

    protected override willUpdate(changed: Map<string, unknown>): void {
        if (changed.has("view") || changed.has("timeZone")) {
            const soc = socByHour(this.view?.estimate, this.timeZone);
            this.socStart = new Map([...soc].map(([hour, s]) => [hour, s.start]));
        }
    }

    private topUp(view: ScheduleView, hour: HourSetting): boolean {
        return isReserveTopUp(hour, view.reserve_soc, view.limits.soc_min);
    }

    /** Mode chip; a reserve top-up is dimmed with an (i) pointing to the footnote (D-100). */
    /** Mode chip; a Sell hour at the slot SOC reads "Eksport PV" (D-136). */
    private renderChip(hour: HourSetting, blocked: boolean, topUp: boolean, socStart?: number) {
        const label = t(`schedule.mode_short.${modeKey(hour, socStart)}`);
        if (!topUp) {
            return html`<span class="mode-chip m-${hour.mode} ${blocked ? "blocked" : ""}">${label}</span>`;
        }
        return html`<span class="mode-chip m-${hour.mode} topup" aria-label=${t("schedule.topup.aria")}
            >${label}<span class="info" aria-hidden="true">i</span></span
        >`;
    }

    private renderFootnote(view: ScheduleView) {
        if (!view.draft.some((h) => this.topUp(view, h))) return nothing;
        return html`<p class="footnote">
            <span class="info" aria-hidden="true">i</span>
            ${t("schedule.topup.footnote", { soc: Math.max(view.reserve_soc, view.limits.soc_min) })}
        </p>`;
    }

    private fire(name: "hour-open" | "hour-toggle", hour: number, shift = false): void {
        this.dispatchEvent(
            new CustomEvent(name, { detail: { hour, shift }, bubbles: true, composed: true }),
        );
    }

    private renderStrip(view: ScheduleView) {
        const ranges = view.validation.ranges;
        return html`<div class="strip" aria-hidden="true">
                ${view.draft.map((hour, index) => {
                    const range = rangeOfHour(ranges, index);
                    const startsRange = index === 0 || rangeOfHour(ranges, index - 1) !== range;
                    return html`<span class="cell m-${hour.mode} ${startsRange ? "gap" : ""}"></span>`;
                })}
            </div>
            <div class="ticks" aria-hidden="true">
                ${[0, 6, 12, 18, 24].map((h) => html`<span style="left:${(h / HOURS) * 100}%">${h}</span>`)}
            </div>`;
    }

    private renderRow(view: ScheduleView, hour: HourSetting, index: number) {
        const selected = this.selection.has(index);
        const ranges = view.validation.ranges;
        const range = rangeOfHour(ranges, index);
        const startsRange = index === 0 || rangeOfHour(ranges, index - 1) !== range;
        const info = view.instruction?.hours[index];
        const blocked = hour.mode === "sell" && info?.sell_blocked;
        return html`<div
            class="row ${selected ? "selected" : ""} ${startsRange ? "range-start" : ""}"
            role="listitem"
        >
            <button
                type="button"
                class="check"
                role="checkbox"
                aria-checked=${selected ? "true" : "false"}
                aria-label=${t("schedule.list.select_hour", { hour: hourLabel(index) })}
                @click=${(e: MouseEvent) => this.fire("hour-toggle", index, e.shiftKey)}
            >
                <span class="box"></span>
            </button>
            <button type="button" class="open" @click=${() => this.fire("hour-open", index)}>
                <span class="hour">${hourLabel(index)}</span>
                <span class="mode"
                    >${this.renderChip(
                        hour,
                        Boolean(blocked),
                        this.topUp(view, hour),
                        this.socStart.get(index),
                    )}</span
                >
                <span class="soc">${formatPercent(hour.tou_soc, this.locale)}</span>
                <span class="power">${formatPower(hour.export_limit_w, this.locale)}</span>
                <span class="min-price">${formatPrice(priceOf(hour), this.locale)}</span>
                ${priceCell("buy", view.prices?.[index]?.buy, hour.mode === "charge", false, this.locale, view.prices?.[index]?.tomorrow)}
                ${priceCell("sell", view.prices?.[index]?.sell, hour.mode === "sell", false, this.locale, view.prices?.[index]?.tomorrow)}
            </button>
        </div>`;
    }

    override render() {
        const view = this.view;
        if (!view) return nothing;
        return html`${this.renderStrip(view)}
            <div class="head" aria-hidden="true">
                <span></span>
                <span>${t("schedule.list.hour")}</span>
                <span>${t("schedule.list.mode")}</span>
                ${headCell("soc")}
                <span class="power">${t("schedule.list.power")}</span>
                <span class="min-price">${t("schedule.list.price")}</span>
                ${headCell("buy")} ${headCell("sell")}
            </div>
            <div role="list">${view.draft.map((hour, index) => this.renderRow(view, hour, index))}</div>
            ${priceLegend(false, view.prices?.some((p) => p.tomorrow) ?? false)}
            ${this.renderFootnote(view)}`;
    }

    static override styles = [
        controls,
        priceColumnStyles,
        css`
            :host {
                display: block;
                container-type: inline-size;
            }
            .strip {
                display: grid;
                grid-template-columns: repeat(24, 1fr);
                height: 14px;
                gap: 1px;
            }
            .cell {
                background: color-mix(in srgb, var(--mode-color) 70%, transparent);
            }
            .cell.gap {
                margin-left: 3px;
            }
            .cell:first-child {
                margin-left: 0;
                border-radius: 4px 0 0 4px;
            }
            .cell:last-child {
                border-radius: 0 4px 4px 0;
            }
            .ticks {
                position: relative;
                height: 16px;
                margin-bottom: var(--vem-space-2);
                font-size: 11px;
                color: var(--vem-text-3);
            }
            .ticks span {
                position: absolute;
                transform: translateX(-50%);
                top: 2px;
            }
            .ticks span:first-child {
                transform: none;
            }
            .ticks span:last-child {
                transform: translateX(-100%);
            }
            .head,
            .open {
                display: grid;
                grid-template-columns: 52px minmax(0, 1fr) 52px 64px 70px 52px 52px;
                align-items: center;
                gap: var(--vem-space-2);
            }
            .head {
                grid-template-columns: 36px 52px minmax(0, 1fr) 52px 64px 70px 52px 52px;
                padding: 0 0 var(--vem-space-1);
                font-size: 11px;
                text-transform: uppercase;
                letter-spacing: 0.04em;
                color: var(--vem-text-3);
            }
            .row {
                /* Shift+click selects a run of hours, not text. */
                user-select: none;
                display: grid;
                grid-template-columns: 36px minmax(0, 1fr);
                align-items: center;
                border-top: 1px solid var(--vem-border);
            }
            .row.range-start {
                border-top: 1px solid var(--vem-text-3);
            }
            .row.range-start:first-child {
                border-top-color: transparent;
            }
            .row.selected {
                background: color-mix(in srgb, var(--vem-accent) 10%, transparent);
            }
            .check,
            .open {
                border: 0;
                background: none;
                color: inherit;
                font: inherit;
                cursor: pointer;
                min-height: 40px;
                padding: 0;
            }
            .open {
                text-align: left;
                font-size: 14px;
                font-variant-numeric: tabular-nums;
            }
            .check:focus-visible,
            .open:focus-visible {
                outline: 2px solid var(--vem-accent);
                outline-offset: -2px;
            }
            .box {
                display: inline-block;
                width: 18px;
                height: 18px;
                border-radius: 5px;
                border: 1.5px solid var(--vem-text-3);
                vertical-align: middle;
            }
            .check[aria-checked="true"] .box {
                border-color: var(--vem-accent);
                background: var(--vem-accent)
                    url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath fill='%2305271c' d='M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z'/%3E%3C/svg%3E")
                    center / 14px no-repeat;
            }
            .hour {
                color: var(--vem-text-2);
            }
            .soc,
            .power,
            .min-price {
                text-align: right;
                white-space: nowrap;
            }
            .info {
                display: inline-grid;
                place-items: center;
                width: 13px;
                height: 13px;
                margin-left: 4px;
                border-radius: 50%;
                border: 1px solid currentColor;
                font-size: 9px;
                font-style: italic;
                font-weight: 700;
                line-height: 1;
                vertical-align: 1px;
            }
            .mode-chip.topup {
                opacity: 0.6;
                border-style: dashed;
            }
            .footnote {
                display: flex;
                gap: 6px;
                align-items: baseline;
                margin: var(--vem-space-3) 0 0;
                font-size: 12px;
                color: var(--vem-text-2);
            }
            .footnote .info {
                flex: none;
                margin-left: 0;
            }
            .mode-chip.blocked {
                opacity: 0.55;
                text-decoration: line-through;
            }
            @container (max-width: 420px) {
                .head,
                .open {
                    grid-template-columns: 42px minmax(0, 1fr) 46px 40px 40px;
                    gap: var(--vem-space-1);
                }
                .head {
                    grid-template-columns: 32px 42px minmax(0, 1fr) 46px 40px 40px;
                }
                .row {
                    grid-template-columns: 32px minmax(0, 1fr);
                }
                /* Phone: the market prices instead of the export limit and the sell threshold. */
                .power,
                .min-price {
                    display: none;
                }
            }
        `,
    ];
}

defineOnce("voltems-schedule-list", VoltemsScheduleList);
