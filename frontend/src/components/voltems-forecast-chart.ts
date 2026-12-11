import { css, html, LitElement, nothing, svg } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { forecastScale } from "../lib/forecast";
import { MISSING } from "../lib/format";
import { HourPointer } from "../lib/hour-pointer";
import { formatPln, hourOf, hourRange } from "../lib/prices";
import type { ForecastRow } from "../types/payload";

const HEIGHT = 190;
const PAD = { top: 10, right: 6, bottom: 22, left: 30 };

/**
 * Hourly PV forecast (D-044, own SVG): p10-p90 band, p50 line, actual production as bars,
 * expected consumption as a dashed line, the current hour highlighted.
 * Readout above the chart (17.11, as on the prices chart): forecast p50 with p10-p90, actual
 * production (past and current hours) and consumption (actual for past hours, forecast
 * otherwise) of the hour under the mouse or a finger dragged sideways; the current hour
 * otherwise. No taps.
 */
export class VoltemsForecastChart extends LitElement {
    static override properties = {
        rows: { attribute: false },
        current: { type: Number },
        timeZone: { attribute: false },
        locale: {},
        width: { state: true },
    };

    declare rows: ForecastRow[];
    declare current: number;
    declare timeZone: string | undefined;
    declare locale: string | undefined;
    declare width: number;

    private readonly pointer = new HourPointer(this, () => ({
        left: PAD.left,
        width: this.width - PAD.left - PAD.right,
        hours: this.rows.length,
    }));

    private readonly resize = new ResizeObserver((entries) => {
        const w = Math.round(entries[0]?.contentRect.width ?? 0);
        if (w && w !== this.width) this.width = w;
    });

    constructor() {
        super();
        this.rows = [];
        this.current = -1;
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

    /** Polyline through the hour centres; gaps where the value is unknown. */
    private line(values: (number | null)[], x: (i: number) => number, y: (v: number) => number) {
        let d = "";
        let pen = false;
        values.forEach((v, i) => {
            if (v === null) {
                pen = false;
                return;
            }
            d += `${pen ? "L" : "M"}${x(i)},${y(v)}`;
            pen = true;
        });
        return d;
    }

    /** Closed area between p10 and p90 for each continuous run of known hours. */
    private band(x: (i: number) => number, y: (v: number) => number): string {
        let d = "";
        let run: number[] = [];
        const flush = () => {
            if (run.length > 1) {
                const top = run.map((i) => `${x(i)},${y(this.rows[i]?.pv_p90 ?? 0)}`);
                const bottom = run
                    .slice()
                    .reverse()
                    .map((i) => `${x(i)},${y(this.rows[i]?.pv_p10 ?? 0)}`);
                d += `M${top.join("L")}L${bottom.join("L")}Z`;
            }
            run = [];
        };
        this.rows.forEach((r, i) => {
            if (r.pv_p10 !== null && r.pv_p90 !== null) run.push(i);
            else flush();
        });
        flush();
        return d;
    }

    /** One line above the chart: hour, forecast (p10-p90), production, consumption (kWh). */
    private renderReadout(index: number) {
        const r = index >= 0 ? this.rows[index] : undefined;
        if (!r)
            return html`<div class="readout"><span class="hint">${t("forecast.readout.hint")}</span></div>`;
        const n = (v: number) => formatPln(v, this.locale, 2);
        const past = this.current >= 0 && index < this.current;
        const reached = this.current >= 0 && index <= this.current;
        const load = past && r.load_actual !== null ? r.load_actual : r.load;
        const loadIsForecast = !(past && r.load_actual !== null);
        const actual = reached ? r.pv_actual : null;
        return html`<div class="readout" aria-live="polite">
            <span class="when">${hourRange(r.start, this.timeZone)}<span class="unit-m"> · kWh</span></span>
            <span class="vals">
                <span class="item pv">
                    <span class="k">${t("forecast.legend.p50")}</span>
                    <span><b>${r.pv_p50 === null ? MISSING : n(r.pv_p50)}</b>${
                        r.pv_p10 !== null && r.pv_p90 !== null
                            ? html` <small class="range">(${n(r.pv_p10)}-${n(r.pv_p90)})</small>`
                            : nothing
                    }</span>
                </span>
                <span class="item pv">
                    <span class="k">${t("forecast.legend.actual")}</span>
                    <b>${actual === null ? MISSING : n(actual)}</b>
                </span>
                <span class="item home">
                    <span class="k">${t("forecast.readout.load")}</span>
                    <span><b>${load === null ? MISSING : n(load)}</b>${
                        load !== null && loadIsForecast
                            ? html` <small>${t("forecast.readout.forecast")}</small>`
                            : nothing
                    }</span>
                </span>
                <span class="unit">kWh</span>
            </span>
        </div>`;
    }

    override render() {
        const rows = this.rows;
        const w = this.width;
        if (!w || rows.length === 0) return html`<div class="placeholder"></div>`;

        const scale = forecastScale(rows);
        const plotW = w - PAD.left - PAD.right;
        const plotH = HEIGHT - PAD.top - PAD.bottom;
        const slot = plotW / rows.length;
        const xc = (i: number) => PAD.left + (i + 0.5) * slot;
        const x0 = (i: number) => PAD.left + i * slot;
        const y = (v: number) => PAD.top + ((scale.max - v) / (scale.max - scale.min)) * plotH;
        const labelEvery = w < 420 ? 6 : 3;
        const barW = Math.max(2, slot * 0.45);
        const step = scale.ticks.length > 1 ? (scale.ticks[1] ?? 0) - (scale.ticks[0] ?? 0) : 1;

        const hover = this.pointer.index;
        const guide = hover >= 0 ? xc(hover) : null;
        const dot = (cls: string, v: number | null | undefined) =>
            guide === null || v === null || v === undefined
                ? nothing
                : svg`<circle class=${`dot ${cls}`} cx=${guide} cy=${y(v)} r="4"></circle>`;

        return html`${this.renderReadout(hover >= 0 ? hover : this.current)}<svg
            width=${w}
            height=${HEIGHT}
            role="img"
            aria-label=${t("forecast.chart.aria")}
            @pointerdown=${this.pointer.down}
            @pointermove=${this.pointer.move}
            @pointerleave=${this.pointer.leave}
        >
            ${scale.ticks.map(
                (
                    v,
                ) => svg`<line class=${v === 0 ? "zero" : "grid"} x1=${PAD.left} x2=${w - PAD.right} y1=${y(v)} y2=${y(v)}></line>
                    <text class="tick" x=${PAD.left - 6} y=${y(v) + 4} text-anchor="end">${formatPln(v, this.locale, step < 0.5 ? 2 : 1)}</text>`,
            )}
            ${
                this.current >= 0
                    ? svg`<rect class="now" x=${x0(this.current)} y=${PAD.top} width=${slot} height=${plotH} rx="3"></rect>`
                    : nothing
            }
            <path class="band" d=${this.band(xc, y)}></path>
            ${rows.map((r, i) =>
                r.pv_actual === null
                    ? nothing
                    : svg`<rect class="actual" x=${xc(i) - barW / 2} y=${y(r.pv_actual)} width=${barW} height=${Math.max(0, y(0) - y(r.pv_actual))} rx=${Math.min(2, barW / 2)}></rect>`,
            )}
            <path class="p50" d=${this.line(
                rows.map((r) => r.pv_p50),
                xc,
                y,
            )}></path>
            <path class="load" d=${this.line(
                rows.map((r) => r.load),
                xc,
                y,
            )}></path>
            ${
                guide === null
                    ? nothing
                    : svg`<line class="guide" x1=${guide} x2=${guide} y1=${PAD.top} y2=${PAD.top + plotH}></line>
                        ${dot("p50-dot", rows[hover]?.pv_p50)}
                        ${dot("load-dot", rows[hover]?.load)}`
            }
            ${rows.map((r, i) => {
                const hour = hourOf(r.start, this.timeZone);
                const prev = i > 0 ? hourOf(rows[i - 1]?.start ?? r.start, this.timeZone) : -1;
                if (hour % labelEvery !== 0 || hour === prev) return nothing;
                return svg`<text class="hour" x=${x0(i)} y=${HEIGHT - 6}>${String(hour).padStart(2, "0")}</text>`;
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
            -webkit-tap-highlight-color: transparent;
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
        .readout .unit,
        .readout small {
            color: var(--vem-text-2);
        }
        .readout small {
            font-size: 12px;
        }
        .readout .vals {
            display: flex;
            flex-wrap: wrap;
            align-items: baseline;
            gap: 2px var(--vem-space-3);
        }
        .readout .unit {
            margin-left: calc(-1 * var(--vem-space-2));
        }
        .item {
            display: inline-flex;
            align-items: baseline;
            gap: 4px;
        }
        .unit-m {
            display: none;
        }
        /* Phone: three fixed columns, label above value, so the line never changes height. */
        @media (max-width: 600px) {
            .readout .vals {
                display: grid;
                /* Consumption is wider: "(prognoza)" stays on the value's line. */
                grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.4fr);
                column-gap: var(--vem-space-2);
                width: 100%;
            }
            .item {
                display: grid;
                gap: 0;
            }
            .item .k {
                font-size: 12px;
            }
            .item small {
                white-space: nowrap;
                font-size: 11px;
            }
            .range,
            .readout .unit {
                display: none;
            }
            .unit-m {
                display: inline;
            }
        }
        .readout b {
            font-size: 15px;
            font-weight: 700;
        }
        .readout .hint {
            color: var(--vem-text-3);
        }
        .pv {
            color: var(--vem-pv);
        }
        .home {
            color: var(--vem-home);
        }
        .guide {
            stroke: var(--vem-text-2);
            stroke-width: 1;
            stroke-dasharray: 3 3;
            pointer-events: none;
        }
        .dot {
            stroke: var(--vem-surface-1);
            stroke-width: 2;
            pointer-events: none;
        }
        .p50-dot {
            fill: var(--vem-pv);
        }
        .load-dot {
            fill: var(--vem-home);
        }
        .grid {
            stroke: var(--vem-border);
        }
        .zero {
            stroke: var(--vem-text-3);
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
        .band {
            fill: var(--vem-pv);
            opacity: 0.18;
        }
        .actual {
            fill: var(--vem-pv);
            opacity: 0.85;
        }
        .p50 {
            fill: none;
            stroke: var(--vem-pv);
            stroke-width: 2;
            stroke-linejoin: round;
        }
        .load {
            fill: none;
            stroke: var(--vem-home);
            stroke-width: 1.5;
            stroke-dasharray: 4 3;
        }
    `;
}

defineOnce("voltems-forecast-chart", VoltemsForecastChart);
