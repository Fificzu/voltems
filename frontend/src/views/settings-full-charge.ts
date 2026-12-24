import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t, tp } from "../i18n/i18n";
import { dateFormat, formatUpTo } from "../lib/format";
import { controls } from "../styles/controls";
import type { AutoSettings, FullChargeStatus } from "../types/admin";

/** The backend's ranges and defaults (planner/full_charge.py). */
const DAYS = { min: 1, max: 90, fallback: 10 };
const HOURS = { min: 1, max: 12, fallback: 3 };

/** Settings of the periodic full charge, as edited here. */
export type FullChargePatch = Pick<AutoSettings, "full_enabled" | "full_days" | "full_hours">;

/**
 * Periodic full charge for cell balancing (D-168): on/off, how often, how long, and where it
 * stands with the saved settings. Fires `patch` with the changed fields of the AUTO draft.
 */
export class VoltemsSettingsFullCharge extends LitElement {
    static override properties = {
        draft: { attribute: false },
        saved: { attribute: false },
        status: { attribute: false },
        planned: { attribute: false },
        timeZone: {},
    };

    declare draft: AutoSettings | undefined;
    /** The status describes these settings, not the draft. */
    declare saved: AutoSettings | undefined;
    declare status: FullChargeStatus | null | undefined;
    /** Hold in the adopted AUTO plan: start and end (ISO). */
    declare planned: [string, string] | null | undefined;
    declare timeZone: string | undefined;

    constructor() {
        super();
        this.draft = undefined;
        this.saved = undefined;
        this.status = undefined;
        this.planned = undefined;
        this.timeZone = undefined;
    }

    private patch(changes: FullChargePatch): void {
        this.dispatchEvent(new CustomEvent("patch", { detail: changes }));
    }

    private when(iso: string): string {
        return dateFormat({
            timeZone: this.timeZone,
            day: "2-digit",
            month: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
        }).format(new Date(iso));
    }

    private statusLines(): string[] {
        const s = this.status;
        const same =
            this.saved?.full_enabled === true &&
            this.saved.full_days === this.draft?.full_days &&
            this.saved.full_hours === this.draft?.full_hours;
        if (!s || !same) return [];
        const lines: string[] = [];
        if (s.last_full && s.due) {
            const params = { last: this.when(s.last_full), due: this.when(s.due) };
            lines.push(t(`settings.auto.full_status.${s.overdue ? "overdue" : "last"}`, params));
        } else {
            lines.push(t("settings.auto.full_status.unknown"));
        }
        if (s.progress_h > 0) {
            lines.push(
                t("settings.auto.full_status.progress", { hours: formatUpTo(s.progress_h) }),
            );
        }
        if (this.planned) {
            const [from, to] = this.planned;
            lines.push(
                t("settings.auto.full_status.planned", {
                    from: this.when(from),
                    to: this.when(to),
                }),
            );
        }
        return lines;
    }

    private renderNumber(
        key: "full_days" | "full_hours",
        range: { min: number; max: number; fallback: number },
        unit: string,
        hint?: string,
    ) {
        const value = this.draft?.[key] ?? range.fallback;
        return html`<label class="field">
            <span
                >${t(`settings.auto.${key}`)}
                ${hint ? html`<span class="hint">${hint}</span>` : nothing}</span
            >
            <span class="num">
                <input
                    type="number"
                    min=${range.min}
                    max=${range.max}
                    step="1"
                    .value=${String(value)}
                    @change=${(e: Event) => {
                        const input = e.target as HTMLInputElement;
                        const n = Math.round(Number(input.value));
                        if (input.value !== "" && n >= range.min && n <= range.max) {
                            this.patch({ [key]: n });
                        } else {
                            input.value = String(value); // out of range: back to the last value
                        }
                    }}
                />
                <span class="unit">${unit}</span>
            </span>
        </label>`;
    }

    override render() {
        const d = this.draft;
        if (!d) return nothing;
        const days = d.full_days ?? DAYS.fallback;
        const lines = this.statusLines();
        return html`<label class="field">
                <span
                    >${t("settings.auto.full")}
                    <span class="hint">${t("settings.auto.full_hint")}</span></span
                >
                <input
                    type="checkbox"
                    .checked=${d.full_enabled ?? false}
                    @change=${(e: Event) =>
                        this.patch({ full_enabled: (e.target as HTMLInputElement).checked })}
                />
            </label>
            ${
                d.full_enabled
                    ? html`${this.renderNumber("full_days", DAYS, tp("settings.auto.full_days_unit", days))}
                      ${this.renderNumber(
                          "full_hours",
                          HOURS,
                          t("settings.auto.full_hours_unit"),
                          t("settings.auto.full_hours_hint"),
                      )}
                      ${
                          lines.length
                              ? html`<p class="status">${lines.map((line) => html`<span>${line}</span>`)}</p>`
                              : nothing
                      }`
                    : nothing
            }`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                border-bottom: 1px solid var(--vem-border);
            }
            input[type="checkbox"] {
                flex: none;
                width: 20px;
                height: 20px;
                accent-color: var(--vem-accent);
            }
            .status {
                display: grid;
                gap: 2px;
                margin: 0;
                padding: var(--vem-space-2) 0;
                font-size: 12px;
                color: var(--vem-text-2);
            }
        `,
    ];
}

defineOnce("voltems-settings-full-charge", VoltemsSettingsFullCharge);
