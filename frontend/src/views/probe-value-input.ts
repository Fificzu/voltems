import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import type { ProbeValue } from "../lib/probe";
import type { ProbeField } from "../types/schedule";

/**
 * The new value of a test write, by the field's kind: on/off, a list, a time or a number.
 * Fires `value-changed` with `detail.value`.
 */
export class VoltemsProbeValueInput extends LitElement {
    static override properties = {
        field: { attribute: false },
        value: { attribute: false },
    };

    declare field: ProbeField | undefined;
    declare value: ProbeValue;

    constructor() {
        super();
        this.field = undefined;
        this.value = 0;
    }

    private set(value: ProbeValue): void {
        this.value = value;
        this.dispatchEvent(
            new CustomEvent("value-changed", { detail: { value }, bubbles: true, composed: true }),
        );
    }

    override render() {
        const f = this.field;
        if (!f) return nothing;
        if (f.domain === "switch") {
            return html`<div class="switch" role="radiogroup">
                ${[true, false].map(
                    (on) => html`<label>
                        <input
                            type="radio"
                            name="probe-switch"
                            .checked=${this.value === on}
                            @change=${() => this.set(on)}
                        />
                        ${t(on ? "control.probe.on" : "control.probe.off")}
                    </label>`,
                )}
            </div>`;
        }
        if (f.domain === "select") {
            return html`<select
                class="input"
                .value=${String(this.value)}
                @change=${(e: Event) => this.set((e.target as HTMLSelectElement).value)}
            >
                ${(f.options ?? []).map(
                    (o) => html`<option value=${o} ?selected=${o === this.value}>${o}</option>`,
                )}
            </select>`;
        }
        if (f.domain === "time") {
            return html`<input
                class="input"
                type="time"
                step="60"
                .value=${String(this.value)}
                @change=${(e: Event) => this.set((e.target as HTMLInputElement).value)}
            />`;
        }
        return html`<input
            class="input"
            type="number"
            inputmode="decimal"
            min=${f.min ?? nothing}
            max=${f.max ?? nothing}
            step=${f.step ?? nothing}
            .value=${String(this.value)}
            @change=${(e: Event) => this.set(Number((e.target as HTMLInputElement).value))}
        />`;
    }

    static override styles = css`
        :host {
            display: block;
        }
        .input {
            width: 100%;
            box-sizing: border-box;
            min-height: 40px;
            padding: 0 var(--vem-space-2);
            border-radius: var(--vem-radius-inner);
            border: 1px solid var(--vem-border);
            background: var(--vem-surface-2);
            color: var(--vem-text);
            font: inherit;
            font-size: 15px;
        }
        .input:focus-visible {
            outline: 2px solid var(--vem-accent);
            outline-offset: 1px;
        }
        .switch {
            display: flex;
            gap: var(--vem-space-4);
        }
    `;
}

defineOnce("voltems-probe-value-input", VoltemsProbeValueInput);
