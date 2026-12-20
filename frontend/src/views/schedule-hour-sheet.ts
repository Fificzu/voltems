import { css, html, LitElement, nothing, type PropertyValues } from "lit";
import "../components/voltems-overlay";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { hourOf } from "../lib/prices";
import {
    formatHours,
    hourRangeLabel,
    spreadChargeCurrent,
    spreadHours,
    spreadStartSoc,
} from "../lib/schedule";
import { controls } from "../styles/controls";
import type { HourSetting, ScheduleView } from "../types/schedule";
import "./schedule-editor";

/** The hours being edited and their (unsaved) setting. */
export interface Editing {
    hours: number[];
    value: HourSetting;
}

/**
 * The sheet that edits one hour or the selected hours of the draft (D-060): the hour editor,
 * "Rozłóż ładowanie równo" for several charging hours, and the buttons. Fires
 * `editing-changed` with `{ editing }`, `edit-apply` and `edit-close`; `error` is the failed
 * save, under the buttons.
 */
export class VoltemsScheduleHourSheet extends LitElement {
    static override properties = {
        view: { attribute: false },
        editing: { attribute: false },
        busy: { type: Boolean },
        voltage: { type: Number },
        socNow: { attribute: false },
        timeZone: { attribute: false },
        locale: {},
        error: { attribute: false },
        spreadFrom: { state: true },
    };

    declare view: ScheduleView | undefined;
    declare editing: Editing | undefined;
    declare busy: boolean;
    /** Battery voltage for the charge current (nominal when unknown). */
    declare voltage: number;
    declare socNow: number | null | undefined;
    declare timeZone: string | undefined;
    declare locale: string | undefined;
    declare error: unknown;
    /** SOC the spread starts from, typed in; undefined: follows the selection (spreadStartSoc). */
    declare spreadFrom: number | undefined;

    constructor() {
        super();
        this.view = undefined;
        this.editing = undefined;
        this.busy = false;
        this.voltage = 0;
        this.socNow = undefined;
        this.timeZone = undefined;
        this.locale = undefined;
        this.error = nothing;
        this.spreadFrom = undefined;
    }

    protected override willUpdate(changed: PropertyValues<this>): void {
        // Other hours opened: the start SOC follows them again.
        if (changed.has("editing") && changed.get("editing")?.hours !== this.editing?.hours) {
            this.spreadFrom = undefined;
        }
    }

    private change(editing: Editing): void {
        this.dispatchEvent(
            new CustomEvent("editing-changed", {
                detail: { editing },
                bubbles: true,
                composed: true,
            }),
        );
    }

    private fire(name: string): void {
        this.dispatchEvent(new CustomEvent(name, { bubbles: true, composed: true }));
    }

    private renderSpread(view: ScheduleView, editing: Editing) {
        const value = editing.value;
        if (editing.hours.length < 2 || value.mode !== "charge" || !value.grid_charge)
            return nothing;
        const start = spreadStartSoc({
            hours: editing.hours,
            nowHour: hourOf(new Date().toISOString(), this.timeZone),
            socNow: this.socNow,
            reserveSoc: view.reserve_soc,
        });
        const fromSoc = this.spreadFrom ?? start.soc;
        // Charging that starts now has only the rest of the current hour (15.11: sent at 21:51).
        const hours = spreadHours(editing.hours, new Date(), this.timeZone);
        const amps = spreadChargeCurrent({
            capacityKwh: view.capacity_kwh,
            fromSoc,
            targetSoc: value.tou_soc,
            hours,
            voltageV: this.voltage,
            maxA: view.limits.grid_charge_current_max_a,
        });
        return html`<div class="spread">
            <strong>${t("schedule.editor.spread.title")}</strong>
            <label class="field">
                <span>${t("schedule.editor.spread.from_soc")}</span>
                <span class="num">
                    <input
                        type="number"
                        min="0"
                        max="100"
                        .value=${String(fromSoc)}
                        @change=${(e: Event) => {
                            const n = Number((e.target as HTMLInputElement).value);
                            if (Number.isFinite(n)) this.spreadFrom = n;
                        }}
                    />
                    <span class="unit">%</span>
                </span>
            </label>
            ${
                this.spreadFrom === undefined
                    ? html`<p class="spread-hint">${t(`schedule.editor.spread.from_${start.source}`)}</p>`
                    : nothing
            }
            <div class="spread-result">
                <span
                    >${
                        amps == null
                            ? t("schedule.editor.spread.nothing")
                            : t("schedule.editor.spread.result", {
                                  amps,
                                  hours: formatHours(hours, this.locale),
                              })
                    }</span
                >
                <button
                    type="button"
                    class="btn small"
                    ?disabled=${amps == null}
                    @click=${() => {
                        if (amps != null) {
                            this.change({
                                ...editing,
                                value: { ...editing.value, grid_charge_current_a: amps },
                            });
                        }
                    }}
                >
                    ${t("schedule.editor.spread.apply")}
                </button>
            </div>
        </div>`;
    }

    private renderBody(view: ScheduleView, editing: Editing) {
        return html`<p class="note">${t("schedule.editor.draft_note")}</p>
            <voltems-hour-editor
                .value=${editing.value}
                .profiles=${view.profiles}
                .limits=${view.limits}
                .reserveSoc=${view.reserve_soc}
                @value-changed=${(e: CustomEvent<{ value: HourSetting }>) =>
                    this.change({ ...editing, value: e.detail.value })}
            ></voltems-hour-editor>
            ${this.renderSpread(view, editing)}
            <div class="sheet-actions">
                <button
                    type="button"
                    class="btn small ghost profile"
                    @click=${() =>
                        this.change({
                            ...editing,
                            value: { ...view.profiles[editing.value.mode] },
                        })}
                >
                    ${t("schedule.editor.load_profile")}
                </button>
                <button type="button" class="btn" @click=${() => this.fire("edit-close")}>
                    ${t("schedule.editor.cancel")}
                </button>
                <button
                    type="button"
                    class="btn primary"
                    ?disabled=${this.busy}
                    @click=${() => this.fire("edit-apply")}
                >
                    ${t("schedule.editor.apply")}
                </button>
            </div>
            ${this.error}`;
    }

    override render() {
        const view = this.view;
        const editing = this.editing;
        const first = editing?.hours[0] ?? 0;
        const heading = !editing
            ? ""
            : editing.hours.length === 1
              ? t("schedule.editor.hour_title", { range: hourRangeLabel(first) })
              : t("schedule.editor.bulk_title", { count: editing.hours.length });
        return html`<voltems-overlay
            heading=${heading}
            .open=${editing !== undefined && view !== undefined}
            @closed=${() => this.fire("edit-close")}
        >
            ${view && editing ? this.renderBody(view, editing) : nothing}
        </voltems-overlay>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: contents;
            }
            .sheet-actions {
                display: grid;
                grid-template-columns: 1fr 1fr;
                gap: var(--vem-space-2);
                margin-top: var(--vem-space-4);
            }
            .sheet-actions .profile {
                grid-column: 1 / -1;
                justify-self: start;
            }
            @media (min-width: 870px) {
                .sheet-actions {
                    display: flex;
                    justify-content: flex-end;
                    align-items: center;
                }
                .sheet-actions .profile {
                    margin-right: auto;
                }
            }
            .spread {
                margin-top: var(--vem-space-3);
                padding: var(--vem-space-3);
                border-radius: var(--vem-radius-inner);
                background: var(--vem-surface-2);
                border: 1px solid var(--vem-border);
                font-size: 14px;
            }
            .spread-hint {
                margin: 0;
                font-size: 12px;
                color: var(--vem-text-2);
            }
            .spread-result {
                margin-top: var(--vem-space-3);
                display: flex;
                align-items: center;
                justify-content: space-between;
                gap: var(--vem-space-2);
                font-size: 13px;
            }
        `,
    ];
}

defineOnce("voltems-schedule-hour-sheet", VoltemsScheduleHourSheet);
