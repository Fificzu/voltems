import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatPln, level } from "../lib/prices";
import { shared } from "../styles/tokens";

/**
 * Where the current price sits between today's min and max: a track with a marker,
 * min and max under it. Renders nothing without a value or a range.
 */
export class VoltemsPriceGauge extends LitElement {
    static override properties = {
        value: { type: Number },
        min: { type: Number },
        max: { type: Number },
        tone: { reflect: true },
        locale: {},
    };

    declare value: number | null;
    declare min: number | null;
    declare max: number | null;
    declare tone: "grid_import" | "grid_export";
    declare locale: string | undefined;

    constructor() {
        super();
        this.value = null;
        this.min = null;
        this.max = null;
        this.tone = "grid_import";
        this.locale = undefined;
    }

    override render() {
        if (this.min === null || this.max === null) return nothing;
        const position = level(this.value, this.min, this.max);
        if (position === null) return nothing;
        const pct = `${(position * 100).toFixed(1)}%`;
        return html`<div
                class="track"
                role="img"
                aria-label=${t("now.gauge_aria", {
                    min: formatPln(this.min, this.locale),
                    max: formatPln(this.max, this.locale),
                })}
            >
                <span class="fill" style=${`width:${pct}`}></span>
                <span class="marker" style=${`left:${pct}`}></span>
            </div>
            <div class="ends label">
                <span>${formatPln(this.min, this.locale)}</span>
                <span>${formatPln(this.max, this.locale)}</span>
            </div>`;
    }

    static override styles = [
        shared,
        css`
            :host {
                display: block;
                --tone: var(--vem-grid-import);
            }
            :host([tone="grid_export"]) {
                --tone: var(--vem-grid-export);
            }
            .track {
                position: relative;
                height: 6px;
                margin: 6px 5px 0;
                border-radius: 3px;
                background: var(--vem-surface-3);
            }
            .fill {
                position: absolute;
                inset: 0 auto 0 0;
                border-radius: 3px;
                background: color-mix(in srgb, var(--tone) 45%, transparent);
            }
            .marker {
                position: absolute;
                top: 50%;
                width: 10px;
                height: 10px;
                margin: -5px 0 0 -5px;
                border-radius: 50%;
                background: var(--tone);
                box-shadow: 0 0 0 2px var(--vem-surface-1);
            }
            .ends {
                display: flex;
                justify-content: space-between;
                margin-top: 4px;
                font-size: 11px;
                font-variant-numeric: tabular-nums;
            }
        `,
    ];
}

defineOnce("voltems-price-gauge", VoltemsPriceGauge);
