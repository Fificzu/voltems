import { css, html, LitElement, nothing, svg } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatPrice } from "../lib/format";
import { HourPointer } from "../lib/hour-pointer";
import { cheapZone, formatPln, hourOf, hourRange, priceScale } from "../lib/prices";
import type { PriceRow } from "../types/payload";

const HEIGHT = 190;
const PAD = { top: 10, right: 6, bottom: 22, left: 34 };

/**
 * Hourly prices (D-044, own SVG): SELL as bars, BUY as a step line, the cheaper tariff zone as a
 * shaded band, the current hour highlighted. Tapping an hour fires `hour-select` with its index
 * (a scroll gesture over the chart does not).
 * Readout above the chart (17.11): the hour under the mouse, or under a finger dragged sideways
 * (vertical drags still scroll the page), with a guide line; otherwise the current hour. Every
 * change fires `hour-hover` with the index (-1 when the mouse leaves).
 * Rendered at the measured pixel width so text never stretches.
 */
export class VoltemsPriceChart extends LitElement {
    static override properties = {
        rows: { attribute: false },
        current: { type: Number },
        selected: { type: Number },
        timeZone: { attribute: false },
        locale: {},
        width: { state: true },
    };

    declare rows: PriceRow[];
    declare current: number;
    declare selected: number;
    declare timeZone: string | undefined;
    declare locale: string | undefined;
    declare width: number;
    private readonly pointer = new HourPointer(this, () => ({
        left: PAD.left,
        width: this.width - PAD.left - PAD.right,
        hours: this.rows.length,
    }));

    /** Hour under the pointer, -1 when none. */
    private get hover(): number {
        return this.pointer.index;
    }

    private readonly resize = new ResizeObserver((entries) => {
        const w = Math.round(entries[0]?.contentRect.width ?? 0);
        if (w && w !== this.width) this.width = w;
    });

    constructor() {
        super();
        this.rows = [];
        this.current = -1;
        this.selected = -1;
        this.timeZone = undefined;
        this.locale = undefined;
        this.width = 0;
    }

    override connectedCallback(): void {
        super.connectedCallback();
        this.resize.observe(this);
    }

    override disconnectedCallback(): void {
        this.resize.disconnect();
        super.disconnectedCallback();
    }

    /** `click`, not `pointerdown`: browsers skip click when the finger scrolled the page. */
    private pick(event: MouseEvent): void {
        if (!this.pointer.takeClick()) return;
        const index = this.pointer.indexAt(event);
        if (index < 0 || index >= this.rows.length) return;
        this.dispatchEvent(
            new CustomEvent("hour-select", { detail: { index }, bubbles: true, composed: true }),
        );
    }

    /** One line above the chart: hour (and zone), BUY and SELL of the shown hour. */
    private renderReadout(index: number) {
        const r = index >= 0 ? this.rows[index] : undefined;
        if (!r)
            return html`<div class="readout"><span class="hint">${t("prices.readout.hint")}</span></div>`;
        const zone = r.zone ? ` · ${t(`prices.zone.${r.zone}`)}` : "";
        return html`<div class="readout" aria-live="polite">
            <span class="when">${hourRange(r.start, this.timeZone)}${zone}</span>
            <span class="vals">
                <span class="buy-v">${t("prices.legend.buy")} <b>${formatPln(r.buy_final_pln_kwh, this.locale)}</b></span>
                <span class="sell-v">${t("prices.legend.sell")} <b>${formatPrice(r.sell_final_pln_kwh, this.locale)}</b></span>
            </span>
        </div>`;
    }

    override render() {
        const rows = this.rows;
        const w = this.width;
        if (!w || rows.length === 0) return html`<div class="placeholder"></div>`;

        const scale = priceScale(rows);
        const plotW = w - PAD.left - PAD.right;
        const plotH = HEIGHT - PAD.top - PAD.bottom;
        const slot = plotW / rows.length;
        const x = (i: number) => PAD.left + i * slot;
        const y = (v: number) => PAD.top + ((scale.max - v) / (scale.max - scale.min)) * plotH;
        const zero = y(0);
        const cheap = cheapZone(rows);
        const step = scale.ticks.length > 1 ? (scale.ticks[1] ?? 0) - (scale.ticks[0] ?? 0) : 1;
        const tickDigits = step < 0.5 ? 2 : 1;
        const labelEvery = w < 420 ? 6 : 3;
        const barW = Math.max(2, slot * 0.62);

        // BUY as a step line; gaps where the price is unknown.
        let buyPath = "";
        let pen = false;
        rows.forEach((r, i) => {
            const v = r.buy_final_pln_kwh;
            if (v === null) {
                pen = false;
                return;
            }
            buyPath += `${pen ? "L" : "M"}${x(i)},${y(v)}H${x(i + 1)}`;
            pen = true;
        });

        const shown = this.hover >= 0 ? this.hover : this.current;
        const guideX = this.hover >= 0 ? x(this.hover) + slot / 2 : null;

        return html`${this.renderReadout(shown)}<svg
            width=${w}
            height=${HEIGHT}
            role="img"
            aria-label=${t("prices.chart.aria")}
            @click=${this.pick}
            @pointerdown=${this.pointer.down}
            @pointermove=${this.pointer.move}
            @pointerleave=${this.pointer.leave}
        >
            ${rows.map((r, i) =>
                cheap && r.zone === cheap
                    ? svg`<rect class="band" x=${x(i)} y=${PAD.top} width=${slot + 0.5} height=${plotH}></rect>`
                    : nothing,
            )}
            ${scale.ticks.map(
                (
                    v,
                ) => svg`<line class=${v === 0 ? "zero" : "grid"} x1=${PAD.left} x2=${w - PAD.right} y1=${y(v)} y2=${y(v)}></line>
                    <text class="tick" x=${PAD.left - 6} y=${y(v) + 4} text-anchor="end">${formatPln(v, this.locale, tickDigits)}</text>`,
            )}
            ${
                this.current >= 0
                    ? svg`<rect class="now" x=${x(this.current)} y=${PAD.top} width=${slot} height=${plotH} rx="3"></rect>`
                    : nothing
            }
            ${rows.map((r, i) => {
                const v = r.sell_final_pln_kwh;
                if (v === null) return nothing;
                const top = Math.min(y(v), zero);
                const height = Math.max(1, Math.abs(y(v) - zero));
                const cls = [
                    "sell",
                    this.current >= 0 && i < this.current ? "past" : "",
                    i === this.current ? "current" : "",
                    i === this.selected ? "selected" : "",
                    i === this.hover ? "hover" : "",
                    v < 0 ? "negative" : "",
                ].join(" ");
                return svg`<rect class=${cls} x=${x(i) + (slot - barW) / 2} y=${top} width=${barW} height=${height} rx=${Math.min(3, barW / 2)}></rect>`;
            })}
            <path class="buy" d=${buyPath}></path>
            ${
                guideX === null
                    ? nothing
                    : svg`<line class="guide" x1=${guideX} x2=${guideX} y1=${PAD.top} y2=${PAD.top + plotH}></line>
                        ${(() => {
                            const v = rows[this.hover]?.buy_final_pln_kwh;
                            return v === null || v === undefined
                                ? nothing
                                : svg`<circle class="buy-dot" cx=${guideX} cy=${y(v)} r="4"></circle>`;
                        })()}`
            }
            ${rows.map((r, i) => {
                const hour = hourOf(r.start, this.timeZone);
                const prev = i > 0 ? hourOf(rows[i - 1]?.start ?? r.start, this.timeZone) : -1;
                // Label every Nth hour once (the repeated autumn DST hour is not labelled twice).
                if (hour % labelEvery !== 0 || hour === prev) return nothing;
                return svg`<text class="hour" x=${x(i)} y=${HEIGHT - 6} text-anchor="start">${String(hour).padStart(2, "0")}</text>`;
            })}
        </svg>`;
    }

    static override styles = css`
        :host {
            display: block;
            min-width: 0;
        }
        .placeholder {
            height: ${HEIGHT + 28}px;
        }
        svg {
            display: block;
            touch-action: pan-y;
            cursor: pointer;
            -webkit-tap-highlight-color: transparent;
        }
        .band {
            fill: var(--vem-surface-3);
            opacity: 0.55;
        }
        .grid {
            stroke: var(--vem-border);
            stroke-width: 1;
        }
        .zero {
            stroke: var(--vem-text-3);
            stroke-width: 1;
        }
        .tick,
        .hour {
            fill: var(--vem-text-3);
            font-size: 10px;
            font-variant-numeric: tabular-nums;
        }
        .now {
            fill: var(--vem-accent);
            opacity: 0.14;
        }
        .sell.current {
            fill: var(--vem-accent);
        }
        .sell {
            fill: var(--vem-grid-export);
        }
        .sell.past {
            opacity: 0.4;
        }
        .sell.negative {
            fill: var(--vem-error);
        }
        .sell.selected {
            fill: var(--vem-accent);
            opacity: 1;
        }
        .readout {
            display: flex;
            flex-wrap: wrap;
            align-items: baseline;
            justify-content: space-between;
            gap: 2px var(--vem-space-3);
            min-height: 20px;
            margin-bottom: var(--vem-space-2);
            font-size: 13px;
            font-variant-numeric: tabular-nums;
        }
        .readout .when {
            color: var(--vem-text-2);
        }
        .readout .vals {
            display: flex;
            gap: var(--vem-space-3);
        }
        .readout b {
            font-size: 15px;
            font-weight: 700;
        }
        .readout .hint {
            color: var(--vem-text-3);
        }
        .buy-v {
            color: var(--vem-grid-import);
        }
        .sell-v {
            color: var(--vem-grid-export);
        }
        .guide {
            stroke: var(--vem-text-2);
            stroke-width: 1;
            stroke-dasharray: 3 3;
            pointer-events: none;
        }
        .buy-dot {
            fill: var(--vem-grid-import);
            stroke: var(--vem-surface-1);
            stroke-width: 2;
            pointer-events: none;
        }
        .sell.hover {
            opacity: 1;
            filter: brightness(1.25);
        }
        .buy {
            fill: none;
            stroke: var(--vem-grid-import);
            stroke-width: 2;
            stroke-linejoin: round;
        }
    `;
}

defineOnce("voltems-price-chart", VoltemsPriceChart);
