import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { shared } from "../styles/tokens";
import "./voltems-icon";

/** Split "7,30 kWh" into number and unit so the unit can be rendered small (06a). */
export function splitUnit(formatted: string): [string, string] {
    const index = formatted.lastIndexOf(" ");
    return index < 0 ? [formatted, ""] : [formatted.slice(0, index), formatted.slice(index + 1)];
}

/** KPI tile: big value, small unit, label; a big faint icon cut by the bottom right edge over a soft tint. */
export class VoltemsStatTile extends LitElement {
    static override properties = {
        icon: {},
        value: {},
        label: {},
        hint: {},
        tone: { reflect: true },
        accent: { type: Boolean, reflect: true },
    };

    declare icon: string;
    declare value: string;
    declare label: string;
    /** Optional small line under the label (e.g. what a percentage is made of). */
    declare hint: string;
    declare tone: string;
    /** The value in the tile's colour (e.g. a balance). */
    declare accent: boolean;

    constructor() {
        super();
        this.icon = "";
        this.value = "";
        this.label = "";
        this.hint = "";
        this.tone = "";
        this.accent = false;
    }

    override render() {
        const [num, unit] = splitUnit(this.value);
        return html`<div class="tile">
            <voltems-icon class=${`tone-${this.tone}`} .path=${this.icon}></voltems-icon>
            <div>
                <span class="value-sm">${num}</span>
                <span class="unit">${unit}</span>
            </div>
            <div class="caption" title=${this.hint ? `${this.label} (${this.hint})` : nothing}>
                <span class="label">${this.label}</span>
                ${this.hint ? html`<span class="hint">${this.hint}</span>` : nothing}
            </div>
        </div>`;
    }

    static override styles = [
        shared,
        css`
            /* Tiles in one grid row are as tall as the tallest one (e.g. with a hint). */
            :host {
                display: block;
            }
            .tile {
                position: relative;
                overflow: hidden;
                box-sizing: border-box;
                height: 100%;
                display: grid;
                align-content: start;
                gap: 4px;
                padding: var(--vem-space-3);
                border-radius: var(--vem-radius-inner);
                background:
                    radial-gradient(
                        circle at 100% 100%,
                        color-mix(in srgb, var(--tone, transparent) 14%, transparent),
                        transparent 70%
                    ),
                    var(--vem-surface-2);
                border: 1px solid var(--vem-border);
                min-width: 0;
            }
            /* Decoration, out of the flow: the value starts at the top of the tile (V2, 17.11). */
            voltems-icon {
                position: absolute;
                right: -10px;
                bottom: -12px;
                --vem-icon-size: 72px;
                opacity: 0.13;
            }
            .tile > div {
                position: relative;
            }
            :host([accent]) .value-sm {
                color: var(--tone, inherit);
            }
            :host([tone="pv"]) {
                --tone: var(--vem-pv);
            }
            :host([tone="home"]) {
                --tone: var(--vem-home);
            }
            :host([tone="grid_import"]) {
                --tone: var(--vem-grid-import);
            }
            :host([tone="grid_export"]) {
                --tone: var(--vem-grid-export);
            }
            :host([tone="battery"]) {
                --tone: var(--vem-battery);
            }
            .unit {
                font-size: 13px;
                color: var(--vem-text-2);
                margin-left: 2px;
            }
            /* Phone: the hint is a second line. */
            .caption {
                display: grid;
                gap: 4px;
                min-width: 0;
            }
            .label,
            .hint {
                overflow: hidden;
                text-overflow: ellipsis;
                white-space: nowrap;
            }
            .hint {
                font-size: 12px;
                color: var(--vem-text-2);
            }
            /* Four tiles in a row (desktop): the hint in brackets next to the label. */
            @media (min-width: 870px) {
                .caption {
                    display: block;
                    overflow: hidden;
                    text-overflow: ellipsis;
                    white-space: nowrap;
                }
                .label,
                .hint {
                    display: inline;
                }
                .hint::before {
                    content: " (";
                }
                .hint::after {
                    content: ")";
                }
            }
        `,
    ];
}

defineOnce("voltems-stat-tile", VoltemsStatTile);
