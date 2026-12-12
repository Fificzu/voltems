import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { controls } from "../styles/controls";

/** One entity the picker offers; `suggested` ones are listed in their own group first. */
export interface EntityOption {
    entity_id: string;
    name: string;
    suggested?: boolean;
}

/** Below this many options the list is short enough without a search box. */
export const SEARCH_FROM = 10;

/** Lower case without Polish diacritics, so "ostrzez" finds "Ostrzeżenie". */
export function fold(text: string): string {
    return text
        .toLowerCase()
        .replaceAll("ł", "l")
        .normalize("NFD")
        .replace(/\p{Diacritic}/gu, "");
}

/** Options whose name or entity id contains every word of the query. */
export function filterOptions(options: readonly EntityOption[], query: string): EntityOption[] {
    const words = fold(query).split(/\s+/).filter(Boolean);
    if (words.length === 0) return [...options];
    return options.filter((o) => {
        const text = fold(`${o.name} ${o.entity_id}`);
        return words.every((w) => text.includes(w));
    });
}

/**
 * Select of HA entities with a search box above it (long lists: every on/off entity of a home).
 * `value` null = the "off" option. Fires `change` with `detail.value` (string or null).
 */
export class VoltemsEntityPicker extends LitElement {
    static override properties = {
        options: { attribute: false },
        value: {},
        label: {},
        offLabel: {},
        query: { state: true },
    };

    declare options: EntityOption[];
    declare value: string | null;
    /** Accessible name of the select; the visible label belongs to the parent. */
    declare label: string;
    declare offLabel: string;
    declare query: string;

    constructor() {
        super();
        this.options = [];
        this.value = null;
        this.label = "";
        this.offLabel = "";
        this.query = "";
    }

    private choose(e: Event): void {
        const value = (e.target as HTMLSelectElement).value || null;
        this.value = value;
        this.dispatchEvent(
            new CustomEvent("change", { detail: { value }, bubbles: true, composed: true }),
        );
    }

    private renderOption(o: EntityOption) {
        return html`<option value=${o.entity_id} ?selected=${o.entity_id === this.value}>
            ${o.name} (${o.entity_id})
        </option>`;
    }

    /** The chosen entity stays in the select even when the query hides it or HA no longer has it. */
    private renderChosen(shown: readonly EntityOption[]) {
        if (this.value === null || shown.some((o) => o.entity_id === this.value)) return nothing;
        const known = this.options.find((o) => o.entity_id === this.value);
        return known
            ? this.renderOption(known)
            : html`<option value=${this.value} selected>${this.value}</option>`;
    }

    private renderGroups(shown: readonly EntityOption[]) {
        const suggested = shown.filter((o) => o.suggested);
        if (suggested.length === 0) return shown.map((o) => this.renderOption(o));
        const others = shown.filter((o) => !o.suggested);
        return html`<optgroup label=${t("entity_picker.suggested")}>
                ${suggested.map((o) => this.renderOption(o))}
            </optgroup>
            ${
                others.length > 0
                    ? html`<optgroup label=${t("entity_picker.others")}>
                          ${others.map((o) => this.renderOption(o))}
                      </optgroup>`
                    : nothing
            }`;
    }

    private renderSearch(shown: number) {
        const total = this.options.length;
        return html`<input
                type="search"
                .value=${this.query}
                placeholder=${t("entity_picker.search")}
                aria-label=${t("entity_picker.search")}
                @input=${(e: Event) => {
                    this.query = (e.target as HTMLInputElement).value;
                }}
            />
            ${
                this.query.trim()
                    ? html`<span class="count" role="status"
                          >${shown === 0 ? t("entity_picker.none") : t("entity_picker.count", { shown, total })}</span
                      >`
                    : nothing
            }`;
    }

    override render() {
        const shown = filterOptions(this.options, this.query);
        return html`${this.options.length >= SEARCH_FROM ? this.renderSearch(shown.length) : nothing}
            <select aria-label=${this.label} @change=${this.choose}>
                <option value="" ?selected=${this.value === null}>${this.offLabel}</option>
                ${this.renderChosen(shown)} ${this.renderGroups(shown)}
            </select>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: grid;
                gap: 6px;
                min-width: 0;
            }
            input {
                min-height: 40px;
                box-sizing: border-box;
                width: 100%;
                padding: 0 var(--vem-space-3);
                border-radius: var(--vem-radius-inner);
                border: 1px solid var(--vem-border);
                background: var(--vem-surface-2);
                color: var(--vem-text);
                font: inherit;
            }
            input:focus-visible {
                outline: 2px solid var(--vem-accent);
                outline-offset: 1px;
            }
            select {
                width: 100%;
                min-width: 0;
                text-overflow: ellipsis;
            }
            .count {
                font-size: 12px;
                color: var(--vem-text-3);
            }
        `,
    ];
}

defineOnce("voltems-entity-picker", VoltemsEntityPicker);
