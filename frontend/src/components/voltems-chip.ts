import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import "./voltems-icon";

export type ChipTone = "ok" | "warning" | "error" | "neutral" | "accent";

/** Status chip. Renders as a button when `interactive` (fires a normal click). */
export class VoltemsChip extends LitElement {
    static override properties = {
        tone: { reflect: true },
        icon: {},
        interactive: { type: Boolean },
    };

    declare tone: ChipTone;
    declare icon: string | undefined;
    declare interactive: boolean;

    constructor() {
        super();
        this.tone = "neutral";
        this.icon = undefined;
        this.interactive = false;
    }

    override render() {
        const content = html`<span class="dot" aria-hidden="true"></span>
            ${this.icon ? html`<voltems-icon .path=${this.icon}></voltems-icon>` : nothing}
            <slot></slot>`;
        return this.interactive
            ? html`<button type="button" class="chip">${content}</button>`
            : html`<span class="chip">${content}</span>`;
    }

    static override styles = css`
        :host {
            display: inline-flex;
            --chip-color: var(--vem-text-2);
            --vem-icon-size: 14px;
        }
        :host([tone="ok"]) {
            --chip-color: var(--vem-ok);
        }
        :host([tone="warning"]) {
            --chip-color: var(--vem-warning);
        }
        :host([tone="error"]) {
            --chip-color: var(--vem-error);
        }
        :host([tone="accent"]) {
            --chip-color: var(--vem-accent);
        }
        .chip {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            min-height: 28px;
            padding: 0 10px;
            border-radius: var(--vem-radius-pill);
            border: 1px solid var(--vem-border);
            background: var(--vem-surface-2);
            color: var(--vem-text);
            font: inherit;
            font-size: 12px;
            font-weight: 500;
            white-space: nowrap;
        }
        button.chip {
            cursor: pointer;
        }
        button.chip:focus-visible {
            outline: 2px solid var(--vem-accent);
            outline-offset: 2px;
        }
        .dot {
            width: 7px;
            height: 7px;
            border-radius: 50%;
            background: var(--chip-color);
        }
    `;
}

defineOnce("voltems-chip", VoltemsChip);
