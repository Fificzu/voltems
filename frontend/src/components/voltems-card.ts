import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";

/**
 * Card surface. `hero` adds the soft accent glow used behind the main element (06a).
 * Content of `slot="action"` sits on the right of the heading.
 * `fill`: the card fills the height its parent gives it and the slotted `.fill-body` takes the
 * rest under the heading, scrolling when longer.
 */
export class VoltemsCard extends LitElement {
    static override properties = {
        heading: {},
        hero: { type: Boolean, reflect: true },
        fill: { type: Boolean, reflect: true },
    };

    declare heading: string | undefined;
    declare hero: boolean;
    declare fill: boolean;

    constructor() {
        super();
        this.heading = undefined;
        this.hero = false;
        this.fill = false;
    }

    override render() {
        return html`<section aria-label=${this.heading ?? nothing}>
            ${
                this.heading
                    ? html`<div class="head">
                          <h2>${this.heading}</h2>
                          <slot name="action"></slot>
                      </div>`
                    : nothing
            }
            <slot></slot>
        </section>`;
    }

    static override styles = css`
        :host {
            display: block;
        }
        section {
            position: relative;
            overflow: hidden;
            padding: var(--vem-space-4);
            border-radius: var(--vem-radius-card);
            border: 1px solid var(--vem-border);
            background: linear-gradient(180deg, var(--vem-surface-2), var(--vem-surface-1) 60%);
        }
        /* The hero fills its grid cell (Start: as tall as the cards beside it), content centred. */
        :host([hero]) {
            height: 100%;
        }
        :host([hero]) section {
            box-sizing: border-box;
            height: 100%;
            display: grid;
            align-content: center;
        }
        :host([fill]) section {
            box-sizing: border-box;
            height: 100%;
            display: flex;
            flex-direction: column;
        }
        :host([fill]) ::slotted(.fill-body) {
            flex: 1;
            min-height: 0;
            overflow-y: auto;
        }
        :host([hero]) section::before {
            content: "";
            position: absolute;
            inset: -30% -10% auto;
            height: 80%;
            background: radial-gradient(closest-side, var(--vem-glow), transparent);
            pointer-events: none;
        }
        /* Top-aligned: a heading with a control on the right sits as high as one without. */
        .head {
            position: relative;
            display: flex;
            align-items: flex-start;
            justify-content: space-between;
            gap: var(--vem-space-2);
            margin: 0 0 var(--vem-space-3);
        }
        h2 {
            position: relative;
            margin: 0;
            font-size: 15px;
            font-weight: 600;
            color: var(--vem-text);
        }
    `;
}

defineOnce("voltems-card", VoltemsCard);
