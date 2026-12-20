import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { probeResultText } from "../lib/probe";
import { controls } from "../styles/controls";
import type { ProbeResult } from "../types/schedule";

/** Outcome of the last test write in words: as expected, or standing out when it went wrong. */
export class VoltemsProbeResult extends LitElement {
    static override properties = {
        result: { attribute: false },
    };

    declare result: ProbeResult | undefined;

    constructor() {
        super();
        this.result = undefined;
    }

    override render() {
        const r = this.result;
        if (!r) return nothing;
        const bad = !["restored", "holding"].includes(r.status);
        return html`<p class="note ${bad ? "warn" : "ok"}" role="status">${probeResultText(r)}</p>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .note.ok {
                color: var(--vem-accent);
            }
            .note.warn {
                color: var(--vem-warning);
            }
        `,
    ];
}

defineOnce("voltems-probe-result", VoltemsProbeResult);
