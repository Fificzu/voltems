import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-tou-table";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { ActionErrors } from "../lib/action-errors";
import { dateFormat } from "../lib/format";
import { controls } from "../styles/controls";
import type { HomeAssistant } from "../types/hass";
import type {
    ControlValue,
    InverterSnapshot,
    Slot,
    SlotChargeValue,
    SnapshotList,
} from "../types/schedule";
import { controlText } from "./schedule-instruction";

const SLOTS = 6;

/** The 6 ToU slots of a copy; null when any of their fields was unreadable. */
export function snapshotSlots(values: Record<string, ControlValue | null>): Slot[] | null {
    const slots: Slot[] = [];
    for (let n = 1; n <= SLOTS; n++) {
        const start = values[`prog${n}_time`];
        const soc = values[`prog${n}_capacity`];
        const power = values[`prog${n}_power`];
        const charge = values[`prog${n}_charge`];
        if (typeof start !== "string" || typeof soc !== "number" || typeof power !== "number")
            return null;
        if (typeof charge !== "string") return null;
        slots.push({ start, soc, power_w: power, charge: charge as SlotChargeValue });
    }
    return slots;
}

/**
 * Copies of the inverter settings (D-094), read only: taken before VoltEMS takes over from
 * another controller, to look up or restore its settings later.
 */
export class VoltemsScheduleSnapshots extends LitElement {
    static override properties = {
        hass: { attribute: false },
        locale: {},
        timeZone: {},
        list: { state: true },
        label: { state: true },
        busy: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare locale: string | undefined;
    declare timeZone: string | undefined;
    declare list: InverterSnapshot[] | undefined;
    declare label: string;
    declare busy: boolean;
    /** Loading the list and saving a copy: each error next to it, with a retry. */
    private readonly errors = new ActionErrors<"load" | "save">(this);

    constructor() {
        super();
        this.hass = undefined;
        this.locale = undefined;
        this.timeZone = undefined;
        this.list = undefined;
        this.label = "";
        this.busy = false;
    }

    protected override updated(): void {
        if (this.hass && this.list === undefined && !this.busy) {
            void this.errors.run("load", () => this.call({ type: "voltems/tou/snapshots" }));
        }
    }

    /** Send and take the returned list; false when it failed (the list stays as it was). */
    private async call(message: { type: string; label?: string }): Promise<boolean> {
        const hass = this.hass;
        if (!hass) return false;
        this.busy = true;
        try {
            const result = await hass.connection.sendMessagePromise<SnapshotList>(message);
            this.list = result.snapshots;
            return true;
        } catch (err) {
            console.error("[voltems] inverter snapshot failed", err);
            this.list ??= [];
            return false;
        } finally {
            this.busy = false;
        }
    }

    /** A failed save keeps the label and says nothing was saved (it used to report success). */
    private save(): void {
        void this.errors.run("save", async () => {
            const saved = await this.call({
                type: "voltems/tou/snapshot",
                label: this.label.trim(),
            });
            if (!saved) return false;
            this.label = "";
            // The control checklist counts a fresh copy (D-105).
            this.dispatchEvent(
                new CustomEvent("snapshot-saved", { bubbles: true, composed: true }),
            );
            return true;
        });
    }

    private when(iso: string): string {
        return dateFormat({
            timeZone: this.timeZone,
            day: "2-digit",
            month: "2-digit",
            year: "numeric",
            hour: "2-digit",
            minute: "2-digit",
        }).format(new Date(iso));
    }

    private renderCopy(copy: InverterSnapshot) {
        const slots = snapshotSlots(copy.values);
        const globals = Object.entries(copy.values).filter(([name]) => !name.startsWith("prog"));
        return html`<li>
            <details>
                <summary>
                    <span>${this.when(copy.created)}${copy.label ? html` · <strong>${copy.label}</strong>` : nothing}</span>
                    <span class=${copy.complete ? "ok" : "warn"}
                        >${t(copy.complete ? "schedule.snapshots.complete" : "schedule.snapshots.partial")}</span
                    >
                </summary>
                ${slots ? html`<voltems-tou-table .slots=${slots}></voltems-tou-table>` : nothing}
                <dl>
                    ${globals.map(
                        ([name, value]) => html`<dt>${t(`schedule.control.${name}`)}</dt>
                            <dd>${controlText(name, value, this.locale)}</dd>`,
                    )}
                </dl>
            </details>
        </li>`;
    }

    override render() {
        return html`<voltems-card heading=${t("schedule.snapshots.title")}>
            <p class="small muted">${t("schedule.snapshots.intro")}</p>
            <div class="save">
                <input
                    type="text"
                    maxlength="60"
                    placeholder=${t("schedule.snapshots.label")}
                    .value=${this.label}
                    @input=${(e: Event) => {
                        this.label = (e.target as HTMLInputElement).value;
                    }}
                />
                <button class="btn primary" ?disabled=${this.busy || !this.hass} @click=${this.save}>
                    ${t("schedule.snapshots.save")}
                </button>
            </div>
            ${this.errors.render("save", { busy: this.busy })}
            ${this.errors.render("load", { busy: this.busy, message: t("common.load_failed") })}
            ${
                this.list?.length
                    ? html`<ul>
                          ${this.list.map((c) => this.renderCopy(c))}
                      </ul>`
                    : html`<p class="small muted">${t("schedule.snapshots.none")}</p>`
            }
        </voltems-card>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .small {
                font-size: 12px;
            }
            .muted {
                color: var(--vem-text-2);
            }
            .save {
                display: flex;
                gap: var(--vem-space-2);
                margin: var(--vem-space-3) 0;
            }
            .save input {
                flex: 1;
                min-width: 0;
                min-height: 36px;
                padding: 0 var(--vem-space-2);
                border-radius: var(--vem-radius-inner);
                border: 1px solid var(--vem-border);
                background: var(--vem-surface-2);
                color: var(--vem-text);
                font: inherit;
            }
            ul {
                list-style: none;
                margin: 0;
                padding: 0;
            }
            li {
                padding: var(--vem-space-2) 0;
                border-bottom: 1px solid var(--vem-border);
            }
            li:last-child {
                border-bottom: 0;
            }
            summary {
                display: flex;
                justify-content: space-between;
                gap: var(--vem-space-2);
                cursor: pointer;
            }
            .ok {
                color: var(--vem-accent);
                font-size: 12px;
            }
            .warn {
                color: var(--vem-warning);
                font-size: 12px;
            }
            dl {
                display: grid;
                grid-template-columns: 1fr auto;
                gap: 4px var(--vem-space-3);
                margin: var(--vem-space-2) 0 0;
                font-size: 13px;
            }
            dt {
                color: var(--vem-text-2);
            }
            dd {
                margin: 0;
                text-align: right;
            }
        `,
    ];
}

defineOnce("voltems-schedule-snapshots", VoltemsScheduleSnapshots);
