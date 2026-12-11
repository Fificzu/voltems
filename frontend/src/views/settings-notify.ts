import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import "../components/voltems-save-status";
import type { SaveStatus } from "../components/voltems-save-status";
import { t } from "../i18n/i18n";
import { controls } from "../styles/controls";
import type { NotifySettings, NotifyView } from "../types/admin";

/** Notification target (any notify.* service, D-071), categories and summary hour. */
export class VoltemsSettingsNotify extends LitElement {
    static override properties = {
        view: { attribute: false },
        busy: { type: Boolean },
        status: {},
        draft: { state: true },
    };

    declare view: NotifyView | undefined;
    declare busy: boolean;
    /** Result of the last save, shown left of the buttons. */
    declare status: SaveStatus;
    declare draft: NotifySettings | undefined;

    constructor() {
        super();
        this.view = undefined;
        this.busy = false;
        this.status = "";
        this.draft = undefined;
    }

    protected override willUpdate(changed: Map<string, unknown>): void {
        if (changed.has("view") && this.view) this.draft = structuredClone(this.view.settings);
    }

    private patch(changes: Partial<NotifySettings>): void {
        if (this.draft) this.draft = { ...this.draft, ...changes };
    }

    private fire(name: "save" | "test" | "summary"): void {
        this.dispatchEvent(
            new CustomEvent(name, { detail: this.draft, bubbles: true, composed: true }),
        );
    }

    override render() {
        const view = this.view;
        const d = this.draft;
        if (!view || !d) return nothing;
        const changed = JSON.stringify(d) !== JSON.stringify(view.settings);
        return html`<label class="field column">
                <span>${t("settings.notify.target")}<span class="hint">${t("settings.notify.target_hint")}</span></span>
                <select
                    .value=${d.target ?? ""}
                    @change=${(e: Event) => {
                        const value = (e.target as HTMLSelectElement).value;
                        this.patch({ target: value === "" ? null : value });
                    }}
                >
                    <option value="" ?selected=${d.target === null}>${t("settings.notify.target_none")}</option>
                    ${view.targets.map(
                        (target) =>
                            html`<option value=${target} ?selected=${d.target === target}>notify.${target}</option>`,
                    )}
                </select>
            </label>
            <label class="field check">
                <span>${t("settings.notify.persistent")}</span>
                <input
                    type="checkbox"
                    .checked=${d.persistent}
                    @change=${(e: Event) => this.patch({ persistent: (e.target as HTMLInputElement).checked })}
                />
            </label>
            <p class="label">${t("settings.notify.categories")}</p>
            ${view.categories.map(
                (category) => html`<label class="field check">
                    <span>${t(`settings.notify.category.${category}`)}</span>
                    <input
                        type="checkbox"
                        .checked=${d.events[category] ?? true}
                        @change=${(e: Event) =>
                            this.patch({
                                events: {
                                    ...d.events,
                                    [category]: (e.target as HTMLInputElement).checked,
                                },
                            })}
                    />
                </label>`,
            )}
            <label class="field">
                <span>${t("settings.notify.summary_hour")}</span>
                <select
                    @change=${(e: Event) =>
                        this.patch({ summary_hour: Number((e.target as HTMLSelectElement).value) })}
                >
                    ${Array.from(
                        { length: 24 },
                        (_, h) =>
                            html`<option value=${h} ?selected=${d.summary_hour === h}>${h}:00</option>`,
                    )}
                </select>
            </label>
            <div class="actions end">
                <voltems-save-status .status=${this.status}></voltems-save-status>
                <button
                    type="button"
                    class="btn"
                    ?disabled=${this.busy || changed || (!d.target && !d.persistent)}
                    @click=${() => this.fire("test")}
                >
                    ${t("settings.notify.test")}
                </button>
                <button
                    type="button"
                    class="btn"
                    ?disabled=${this.busy || changed || (!d.target && !d.persistent)}
                    @click=${() => this.fire("summary")}
                >
                    ${t("settings.notify.summary_now")}
                </button>
                <button type="button" class="btn primary" ?disabled=${!changed || this.busy} @click=${() => this.fire("save")}>
                    ${t("settings.save")}
                </button>
            </div>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .actions {
                margin-top: var(--vem-space-4);
            }
            .field.column {
                flex-direction: column;
                align-items: stretch;
            }
            input[type="checkbox"] {
                width: 20px;
                height: 20px;
                accent-color: var(--vem-accent);
            }
            .label {
                margin: var(--vem-space-3) 0 0;
                font-size: 12px;
                text-transform: uppercase;
                letter-spacing: 0.04em;
                color: var(--vem-text-3);
            }
        `,
    ];
}

defineOnce("voltems-settings-notify", VoltemsSettingsNotify);
