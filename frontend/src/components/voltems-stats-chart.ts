import { css, html, LitElement, nothing, svg } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatEnergy, MISSING } from "../lib/format";
import { HourPointer } from "../lib/hour-pointer";
import { formatPln } from "../lib/prices";
import {
    axisLabel,
    boughtValue,
    rowLabel,
    type StatsUnit,
    soldValue,
    statsScale,
} from "../lib/stats";
import type { StatsBucket, StatsPeriod } from "../types/payload";

const HEIGHT = 200;
const PAD = { top: 10, right: 6, bottom: 22, left: 40 };

/**
 * Sold (up) and bought (down) per bucket (D-079, own SVG like the price chart). Tapping a bar
 * fires `bucket-select` with its index; a scroll gesture over the chart does not.
 * Readout above the chart (17.11, as on prices and forecast): sold, bought and balance of the
 * bucket under the mouse or a finger dragged sideways, in the chosen unit; otherwise the last
 * bucket with data.
 */
export class VoltemsStatsChart extends LitElement {
    static override properties = {
        buckets: { attribute: false },
        period: {},
        unit: {},
        selected: { type: Number },
        timeZone: { attribute: false },
        locale: {},
        width: { state: true },
    };

    declare buckets: StatsBucket[];
    declare period: StatsPeriod;
    declare unit: StatsUnit;
    declare selected: number;
    declare timeZone: string | undefined;
    declare locale: string | undefined;
    declare width: number;

    private readonly pointer = new HourPointer(this, () => ({
        left: PAD.left,
        width: this.width - PAD.left - PAD.right,
        hours: this.buckets.length,
    }));

    private readonly resize = new ResizeObserver((entries) => {
        const w = Math.round(entries[0]?.contentRect.width ?? 0);
        if (w && w !== this.width) this.width = w;
    });

    constructor() {
        super();
        this.buckets = [];
        this.period = "day";
        this.unit = "pln";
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

    private pick(event: MouseEvent): void {
        if (!this.pointer.takeClick()) return;
        const index = this.pointer.indexAt(event);
        if (index < 0 || index >= this.buckets.length) return;
        this.dispatchEvent(
            new CustomEvent("bucket-select", { detail: { index }, bubbles: true, composed: true }),
        );
    }

    /** Label every Nth bar so labels never overlap at 380 px. */
    private labelEvery(): number {
        const n = this.buckets.length;
        const room = (this.width - PAD.left - PAD.right) / Math.max(n, 1);
        if (this.period === "week" || this.period === "year") return room < 22 ? 2 : 1;
        if (this.period === "month") return room < 14 ? 5 : room < 22 ? 2 : 1;
        return room < 14 ? 6 : 3;
    }

    /** One line above the chart: bucket, sold, bought, balance in the chosen unit. */
    private renderReadout(index: number) {
        const b = index >= 0 ? this.buckets[index] : undefined;
        if (!b)
            return html`<div class="readout"><span class="hint">${t("stats.readout.hint")}</span></div>`;
        const l = this.locale;
        const empty = b.hours === 0;
        const kwh = this.unit === "kwh";
        const money = (v: number, signed = false) => {
            const sign = v < 0 ? "−" : signed && v > 0 ? "+" : "";
            return `${sign}${formatPln(Math.abs(v), l)} zł`;
        };
        const sold = empty ? MISSING : kwh ? formatEnergy(b.sold_kwh, l) : money(b.sold_pln);
        const bought = empty ? MISSING : kwh ? formatEnergy(b.bought_kwh, l) : money(b.bought_pln);
        const net = b.sold_kwh - b.bought_kwh;
        const balance = empty
            ? MISSING
            : kwh
              ? `${net > 0 ? "+" : net < 0 ? "−" : ""}${formatEnergy(Math.abs(net), l)}`
              : money(b.balance_pln, true);
        return html`<div class="readout" aria-live="polite">
            <span class="when">${rowLabel(b, this.period, this.timeZone)}</span>
            <span class="vals">
                <span class="item sold-v"><span class="k">${t("stats.legend.sold")}</span> <b>${sold}</b></span>
                <span class="item bought-v"><span class="k">${t("stats.legend.bought")}</span> <b>${bought}</b></span>
                <span class="item"><span class="k">${t("stats.tiles.balance")}</span> <b>${balance}</b></span>
            </span>
        </div>`;
    }

    override render() {
        const buckets = this.buckets;
        const w = this.width;
        if (!w || buckets.length === 0) return html`<div class="placeholder"></div>`;
        const unit = this.unit;
        const scale = statsScale(buckets, unit);
        const plotW = w - PAD.left - PAD.right;
        const plotH = HEIGHT - PAD.top - PAD.bottom;
        const slot = plotW / buckets.length;
        const x = (i: number) => PAD.left + i * slot;
        const y = (v: number) => PAD.top + ((scale.max - v) / (scale.max - scale.min)) * plotH;
        const zero = y(0);
        const barW = Math.max(2, Math.min(28, slot * 0.62));
        const step = scale.ticks.length > 1 ? (scale.ticks[1] ?? 0) - (scale.ticks[0] ?? 0) : 1;
        const digits = step < 1 ? 1 : 0;
        const every = this.labelEvery();

        const hover = this.pointer.index;
        const shown = hover >= 0 ? hover : buckets.findLastIndex((b) => b.hours > 0);
        const guide = hover >= 0 ? x(hover) + slot / 2 : null;

        return html`${this.renderReadout(shown)}<svg
            width=${w}
            height=${HEIGHT}
            role="img"
            aria-label=${t("stats.chart.aria")}
            @click=${this.pick}
            @pointerdown=${this.pointer.down}
            @pointermove=${this.pointer.move}
            @pointerleave=${this.pointer.leave}
        >
            ${scale.ticks.map(
                (v) =>
                    svg`<line class=${v === 0 ? "zero" : "grid"} x1=${PAD.left} x2=${w - PAD.right} y1=${y(v)} y2=${y(v)}></line>
                    <text class="tick" x=${PAD.left - 6} y=${y(v) + 4} text-anchor="end">${formatPln(Math.abs(v), this.locale, digits)}</text>`,
            )}
            ${
                this.selected >= 0
                    ? svg`<rect class="selected" x=${x(this.selected)} y=${PAD.top} width=${slot} height=${plotH} rx="3"></rect>`
                    : nothing
            }
            ${buckets.map((b, i) => {
                const sold = soldValue(b, unit);
                const bought = boughtValue(b, unit);
                const left = x(i) + (slot - barW) / 2;
                const r = Math.min(3, barW / 2);
                return svg`${
                    sold > 0
                        ? svg`<rect class="sold" x=${left} y=${y(sold)} width=${barW} height=${Math.max(1, zero - y(sold))} rx=${r}></rect>`
                        : nothing
                }${
                    bought > 0
                        ? svg`<rect class="bought" x=${left} y=${zero} width=${barW} height=${Math.max(1, y(-bought) - zero)} rx=${r}></rect>`
                        : nothing
                }${
                    b.missing > 0 && b.hours === 0
                        ? svg`<circle class="missing" cx=${x(i) + slot / 2} cy=${zero} r="1.8"></circle>`
                        : nothing
                }`;
            })}
            ${
                guide === null
                    ? nothing
                    : svg`<line class="guide" x1=${guide} x2=${guide} y1=${PAD.top} y2=${PAD.top + plotH}></line>`
            }
            ${buckets.map((b, i) =>
                i % every === 0
                    ? svg`<text class="axis" x=${x(i) + slot / 2} y=${HEIGHT - 6} text-anchor="middle">${axisLabel(b, this.period, this.timeZone)}</text>`
                    : nothing,
            )}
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
        .readout .when,
        .readout .k {
            color: var(--vem-text-2);
        }
        .readout .vals {
            display: flex;
            flex-wrap: wrap;
            gap: 2px var(--vem-space-3);
        }
        .readout b {
            font-size: 15px;
            font-weight: 700;
        }
        .readout .hint {
            color: var(--vem-text-3);
        }
        .sold-v b {
            color: var(--vem-grid-export);
        }
        .bought-v b {
            color: var(--vem-grid-import);
        }
        .guide {
            stroke: var(--vem-text-2);
            stroke-width: 1;
            stroke-dasharray: 3 3;
            pointer-events: none;
        }
        /* Phone: three fixed columns, label above value. */
        @media (max-width: 600px) {
            .readout .vals {
                display: grid;
                grid-template-columns: repeat(3, minmax(0, 1fr));
                column-gap: var(--vem-space-2);
                width: 100%;
            }
            .item {
                display: grid;
            }
            .item .k {
                font-size: 12px;
            }
        }
        svg {
            display: block;
            touch-action: pan-y;
            cursor: pointer;
            -webkit-tap-highlight-color: transparent;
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
        .axis {
            fill: var(--vem-text-3);
            font-size: 10px;
            font-variant-numeric: tabular-nums;
        }
        .sold {
            fill: var(--vem-grid-export);
        }
        .bought {
            fill: var(--vem-grid-import);
        }
        .selected {
            fill: var(--vem-accent);
            opacity: 0.14;
        }
        .missing {
            fill: var(--vem-warning);
        }
    `;
}

defineOnce("voltems-stats-chart", VoltemsStatsChart);
