import { css, html, LitElement, svg } from "lit";
import { defineOnce } from "../define";

/** Inline MDI path icon (tree-shaken from @mdi/js). Decorative unless `label` is set. */
export class VoltemsIcon extends LitElement {
    static override properties = { path: {}, label: {} };

    declare path: string;
    declare label: string | undefined;

    constructor() {
        super();
        this.path = "";
        this.label = undefined;
    }

    override render() {
        return html`<svg
            viewBox="0 0 24 24"
            role=${this.label ? "img" : "presentation"}
            aria-label=${this.label ?? ""}
            aria-hidden=${this.label ? "false" : "true"}
        >
            ${svg`<path d=${this.path}></path>`}
        </svg>`;
    }

    static override styles = css`
        :host {
            display: inline-flex;
            width: var(--vem-icon-size, 24px);
            height: var(--vem-icon-size, 24px);
        }
        svg {
            width: 100%;
            height: 100%;
            fill: currentColor;
        }
    `;
}

defineOnce("voltems-icon", VoltemsIcon);
