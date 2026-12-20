import { css, html, LitElement, nothing, type PropertyValues } from "lit";
import { live } from "lit/directives/live.js";
import "../components/voltems-card";
import "../components/voltems-info";
import "../components/voltems-overlay";
import "../components/voltems-segmented";
import "./schedule-actual";
import "./schedule-review";
import "./schedule-snapshots";
import "./control-card";
import "./control-send";
import "./control-advanced";
import { defineOnce } from "../define";
import { t, uiLocale } from "../i18n/i18n";
import { ActionErrors } from "../lib/action-errors";
import { formatMoney } from "../lib/format";
import { navigate } from "../lib/navigation";
import { hourOf } from "../lib/prices";
import {
    applyToHours,
    formatHours,
    HOURS,
    hourRangeLabel,
    sortedHours,
    spreadChargeCurrent,
    spreadHours,
    spreadStartSoc,
    toggleHours,
} from "../lib/schedule";
import { controls } from "../styles/controls";
import type { AutoResponse } from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import type { VoltemsPayload } from "../types/payload";
import type {
    ControlPreview,
    HourSetting,
    ScheduleIssue,
    ScheduleView,
    TouResponse,
} from "../types/schedule";
import "./schedule-auto";
import "./schedule-auto-preview";
import { type AutoPreview, previewSummary } from "./schedule-auto-preview";
import "./schedule-estimate";
import "./schedule-editor";
import "./schedule-instruction";
import "./schedule-list";
import "./schedule-physical";

type Tab = "plan" | "actual" | "inverter";
type Mode = "manual" | "auto";
/** What replaced the draft, for the undo button's label. */
type UndoKind = "auto" | "inverter" | "applied";
const UNDO_LABEL: Record<UndoKind, string> = {
    auto: "schedule.preview.undo",
    inverter: "schedule.actions.undo_reset_inverter",
    applied: "schedule.actions.undo_reset_applied",
};
/** Actions whose failure is shown next to them, each with its own retry. */
type Action = "load" | "auto" | "preview" | "edit" | "draft" | "load_preview" | "mode" | "applied";
type Message = { type: string; [key: string]: unknown };
const NOMINAL_VOLTAGE = 51.2;

interface Editing {
    hours: number[];
    value: HourSetting;
}

/** Text of a validation issue, with the affected hours. */
function issueText(issue: ScheduleIssue): string {
    const params: Record<string, string | number> = {};
    for (const [key, value] of Object.entries(issue.params)) params[key] = value ?? "—";
    const text = t(`schedule.issue.${issue.code}`, params);
    if (!issue.hours.length || issue.code === "too_many_ranges") return text;
    return `${text}. ${t("schedule.issue.hours", { hours: issue.hours.map((h) => `${h}:00`).join(", ") })}`;
}

/**
 * Schedule screen (docs/06-ui.md, D-060, D-067). Manual draft edited as a table, but as a
 * draft only: "Zatwierdź szkic" shows the manual instruction (E4a: nothing is written).
 */
const PREVIEW_KEY = "voltems.schedule.autoPreview";

function storedPreviewOn(): boolean {
    try {
        return localStorage.getItem(PREVIEW_KEY) !== "0";
    } catch {
        return true;
    }
}

/** The inverter does not run the draft yet (ToU fields or settings differ): the confirm pulses. */
function needsSend(view: ScheduleView): boolean {
    const i = view.instruction;
    if (!view.validation.ok || !i) return false;
    return (i.tou_writes ?? 0) > 0 || Object.keys(i.control_differences).length > 0;
}

export class VoltemsViewSchedule extends LitElement {
    static override properties = {
        hass: { attribute: false },
        prefix: {},
        payload: { attribute: false },
        locale: {},
        tab: { state: true },
        writePreview: { state: true },
        view: { state: true },
        tou: { state: true },
        selection: { state: true },
        editing: { state: true },
        spreadFrom: { state: true },
        instructionOpen: { state: true },
        busy: { state: true },
        autoView: { state: true },
        draftInView: { state: true },
        previewOn: { state: true },
        preview: { state: true },
        previewOpen: { state: true },
        undoDraft: { state: true },
        modeConfirm: { state: true },
        pendingMode: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare prefix: string;
    declare payload: VoltemsPayload | undefined;
    declare locale: string | undefined;
    declare tab: Tab;
    declare view: ScheduleView | undefined;
    declare tou: TouResponse | undefined;
    declare selection: Set<number>;
    declare editing: Editing | undefined;
    declare spreadFrom: number | undefined;
    declare instructionOpen: boolean;
    declare busy: boolean;
    declare autoView: AutoResponse | undefined;
    /** Write preview loaded by the send footer, shown under "Zaawansowane" (D-118). */
    declare writePreview: ControlPreview | undefined;

    /** AUTO preview in Manual (D-125): on/off (remembered), the last result, its dialog. */
    declare previewOn: boolean;
    declare preview: AutoPreview | undefined;
    declare previewOpen: boolean;
    /**
     * The draft before something replaced it ("Wczytaj do szkicu" from AUTO, "Wczytaj z
     * falownika", "Odrzuć szkic"): one undo until the next change.
     */
    declare undoDraft: HourSetting[] | undefined;
    /** What replaced the draft: names the undo button. */
    private undoKind: UndoKind = "auto";
    /** Mode the user picked while control is on: asked for in a dialog before switching. */
    declare modeConfirm: Mode | undefined;
    /** Mode being switched to, shown on the switch until the payload reports it. */
    declare pendingMode: Mode | undefined;
    private previewKey = "";
    /** The draft card is on screen; when not, the phone shows the draft bar (17.11). */
    declare draftInView: boolean;
    private observed: Element | null = null;
    private readonly draftObserver = new IntersectionObserver((entries) => {
        const entry = entries[entries.length - 1];
        if (entry) this.draftInView = entry.isIntersecting;
    });

    private fetchedRevision = -1;
    private fetchedAuto = "";

    constructor() {
        super();
        this.hass = undefined;
        this.prefix = "/voltems";
        this.payload = undefined;
        this.locale = undefined;
        this.tab = "plan";
        this.view = undefined;
        this.tou = undefined;
        this.selection = new Set();
        this.anchor = undefined;
        this.editing = undefined;
        this.spreadFrom = undefined;
        this.instructionOpen = false;
        this.busy = false;
        this.autoView = undefined;
        this.writePreview = undefined;
        this.draftInView = true;
        this.previewOn = storedPreviewOn();
        this.preview = undefined;
        this.previewOpen = false;
        this.undoDraft = undefined;
        this.modeConfirm = undefined;
        this.pendingMode = undefined;
    }

    override disconnectedCallback(): void {
        this.draftObserver.disconnect();
        this.observed = null;
        super.disconnectedCallback();
    }

    /** Watch the draft card (it is re-created when the tab or mode changes). */
    private observeDraft(): void {
        const card = this.renderRoot.querySelector(".draft");
        if (card === this.observed) return;
        this.draftObserver.disconnect();
        this.observed = card;
        if (card) this.draftObserver.observe(card);
        else this.draftInView = true;
    }

    private get mode(): Mode {
        const p = this.payload;
        return p?.configured && p.auto?.mode === "auto" ? "auto" : "manual";
    }

    private get controlOn(): boolean {
        return Boolean(this.payload?.configured && this.payload.control_enabled);
    }

    protected override willUpdate(changed: PropertyValues<this>): void {
        if (changed.has("payload") && this.pendingMode === this.mode) this.pendingMode = undefined;
    }

    private readonly errors = new ActionErrors<Action>(this);

    protected override updated(): void {
        this.observeDraft();
        this.refreshPreview();
        const p = this.payload;
        if (!this.hass || !p?.configured) return;
        // The physical program moved (or first load): refresh both views.
        const autoKey = `${this.mode}|${p.auto?.revision ?? 0}`;
        if (this.mode === "auto" && autoKey !== this.fetchedAuto) {
            this.fetchedAuto = autoKey;
            void this.loadAuto();
        }
        const revision = p.tou?.revision ?? 0;
        if (revision === this.fetchedRevision) return;
        this.fetchedRevision = revision;
        void this.load();
    }

    /** A command's answer, or undefined when it failed (the caller's action shows the error). */
    private async call<T>(message: Message): Promise<T | undefined> {
        const hass = this.hass;
        if (!hass) return undefined;
        try {
            return await hass.connection.sendMessagePromise<T>(message);
        } catch (err) {
            console.error("[voltems] schedule command failed", message.type, err);
            return undefined;
        }
    }

    private load(): Promise<boolean> {
        return this.errors.run("load", async () => {
            const [view, tou] = await Promise.all([
                this.call<ScheduleView>({ type: "voltems/schedule/get" }),
                this.call<TouResponse>({ type: "voltems/tou/get" }),
            ]);
            if (view) this.view = view;
            if (tou) this.tou = tou;
            return view !== undefined && tou !== undefined;
        });
    }

    private loadAuto(): Promise<boolean> {
        return this.errors.run("auto", async () => {
            const auto = await this.call<AutoResponse>({ type: "voltems/auto/get" });
            if (auto) this.autoView = auto;
            return auto !== undefined;
        });
    }

    /** Fetch the AUTO preview for a new draft or a new hour (Manual + Plan, preview on). */
    private refreshPreview(force = false): void {
        const v = this.view;
        if (!this.hass || !v || !this.previewOn || this.mode !== "manual" || this.tab !== "plan")
            return;
        const key = `${v.draft.map((h) => `${h.mode}${h.tou_soc}`).join(",")}|${new Date().getHours()}`;
        if (!force && key === this.previewKey) return;
        this.previewKey = key;
        void this.errors.run("preview", async () => {
            const preview = await this.call<AutoPreview>({ type: "voltems/auto/preview" });
            if (preview) this.preview = preview;
            return preview !== undefined;
        });
    }

    private setPreviewOn(on: boolean): void {
        this.previewOn = on;
        this.previewKey = "";
        if (!on) this.previewOpen = false;
        try {
            localStorage.setItem(PREVIEW_KEY, on ? "1" : "0");
        } catch {
            // Private mode: the choice is just not remembered.
        }
    }

    /** "Load into the draft": AUTO's hours replace the draft (one undo kept). */
    private loadPreview(): Promise<boolean> {
        return this.errors.run("load_preview", async () => {
            const view = this.view;
            const hours = this.preview?.schedule;
            if (!view || !hours) return true;
            const before = view.draft.map((h) => ({ ...h }));
            const saved = await this.command({ type: "voltems/schedule/save", hours }, true);
            if (saved) {
                this.undoDraft = before;
                this.undoKind = "auto";
                this.previewOpen = false;
            }
            return saved !== undefined;
        });
    }

    private undoLoad(): Promise<boolean> {
        return this.errors.run("draft", async () => {
            const hours = this.undoDraft;
            if (!hours) return true;
            const saved = await this.command({ type: "voltems/schedule/save", hours }, true);
            if (saved) this.undoDraft = undefined;
            return saved !== undefined;
        });
    }

    /**
     * "Wczytaj z falownika" / "Odrzuć szkic": the draft from the inverter or the applied one. It
     * replaces the whole draft in one tap, so the draft before it is kept for an undo.
     */
    private reset(source: "inverter" | "applied"): Promise<boolean> {
        return this.errors.run("draft", async () => {
            const before = this.view?.draft.map((h) => ({ ...h }));
            const view = await this.command({ type: "voltems/schedule/reset", source }, true);
            if (view && before) {
                this.undoDraft = before;
                this.undoKind = source;
            }
            return view !== undefined;
        });
    }

    private async command(message: Message, keepUndo = false): Promise<ScheduleView | undefined> {
        if (!keepUndo) this.undoDraft = undefined; // any other change ends the undo
        this.busy = true;
        try {
            const view = await this.call<ScheduleView>(message);
            if (view) this.view = view;
            return view;
        } finally {
            this.busy = false;
        }
    }

    // ── editing ────────────────────────────────────────────────────────

    private openHours(hours: number[]): void {
        const view = this.view;
        const first = hours[0];
        if (!view || first === undefined) return;
        this.editing = { hours, value: { ...(view.draft[first] as HourSetting) } };
        this.spreadFrom = undefined; // the default follows the selection (spreadStartSoc)
    }

    /** Last hour clicked in the list: the start of a Shift run. */
    private anchor: number | undefined;

    private toggle(hour: number, shift = false): void {
        this.selection = toggleHours(this.selection, hour, this.anchor, shift);
        this.anchor = hour;
    }

    private applyEdit(): Promise<boolean> {
        return this.errors.run("edit", async () => {
            const view = this.view;
            const editing = this.editing;
            if (!view || !editing) return true;
            const hours = applyToHours(view.draft, editing.hours, editing.value);
            const saved = await this.command({ type: "voltems/schedule/save", hours });
            if (saved) {
                this.editing = undefined;
                this.selection = new Set();
                this.anchor = undefined;
            }
            return saved !== undefined;
        });
    }

    /** With control on the inverter follows the new mode at once, so that is asked first. */
    private pickMode(mode: Mode): void {
        if (mode === this.mode) return;
        if (this.controlOn) this.modeConfirm = mode;
        else void this.setMode(mode);
    }

    private setMode(mode: Mode): Promise<boolean> {
        return this.errors.run("mode", async () => {
            this.modeConfirm = undefined;
            this.pendingMode = mode;
            this.busy = true;
            try {
                const auto = await this.call<AutoResponse>({ type: "voltems/auto/mode", mode });
                if (auto === undefined) this.pendingMode = undefined; // failed: the real mode again
                return auto !== undefined;
            } finally {
                this.busy = false;
            }
        });
    }

    private markApplied(): Promise<boolean> {
        return this.errors.run("applied", async () => {
            const source = this.mode === "auto" ? "auto" : "draft";
            const view = await this.command({ type: "voltems/schedule/mark_applied", source });
            if (!view) return false;
            this.instructionOpen = false;
            const tou = await this.call<TouResponse>({ type: "voltems/tou/get" });
            if (tou) this.tou = tou;
            return true;
        });
    }

    /** Profiles and installation settings live in Settings (D-083). */
    private openProfiles(): void {
        navigate(`${this.prefix}/settings/profiles`);
    }

    // ── rendering ──────────────────────────────────────────────────────

    private renderSummary(view: ScheduleView) {
        const v = view.validation;
        const applied = view.applied;
        const writes = view.instruction?.tou_writes;
        const appliedText = !applied
            ? t("schedule.summary.applied_none")
            : applied.matches_draft
              ? t("schedule.summary.applied_at", {
                    time: new Intl.DateTimeFormat(uiLocale(), {
                        timeZone: this.hass?.config?.time_zone,
                        day: "2-digit",
                        month: "2-digit",
                        hour: "2-digit",
                        minute: "2-digit",
                    }).format(new Date(applied.at)),
                })
              : t("schedule.summary.applied_differs");
        return html`<voltems-card class="draft" heading=${t("schedule.summary.title")}>
            <span slot="action" class="sync-wrap">
                <span class="sync s-${view.sync_status}">${t(`schedule.sync.${view.sync_status}`)}</span>
                <voltems-info .text=${t(`schedule.sync_help.${view.sync_status}`)}></voltems-info>
            </span>
            <div class="draft-grid">
                <div class="counter ${v.ok ? "ok" : "bad"}">
                    <span class="count">${t("schedule.summary.ranges", { count: v.range_count, max: v.max_slots })}</span>
                    <span>${v.range_count > v.max_slots ? t("schedule.summary.ranges_too_many") : t("schedule.summary.ranges_ok")}</span>
                </div>
                <button
                    type="button"
                    class=${`btn primary confirm ${needsSend(view) ? "pulse" : ""}`}
                    ?disabled=${!v.ok || this.busy}
                    @click=${this.openInstruction}
                >
                    ${t("schedule.actions.confirm")}
                </button>
                <div class="info">
                    ${
                        v.issues.length
                            ? html`<ul class="issues">
                                  ${v.issues.map((issue) => html`<li>${issueText(issue)}</li>`)}
                              </ul>`
                            : nothing
                    }
                    <p class="meta">
                        ${appliedText}${
                            writes == null
                                ? nothing
                                : html` · ${writes === 0 ? t("schedule.summary.writes_none") : t("schedule.summary.writes", { count: writes })}`
                        }
                    </p>
                </div>
            </div>
            <div class="actions">
                <button type="button" class="btn small" @click=${this.openProfiles}>
                    ${t("schedule.actions.profiles")}
                </button>
                <button
                    type="button"
                    class="btn small"
                    ?disabled=${this.busy || !view.physical}
                    @click=${() => void this.reset("inverter")}
                >
                    ${t("schedule.actions.reset_inverter")}
                </button>
                ${
                    this.undoDraft
                        ? html`<button type="button" class="btn small" ?disabled=${this.busy} @click=${this.undoLoad}>
                              ${t(UNDO_LABEL[this.undoKind])}
                          </button>`
                        : nothing
                }
                ${
                    applied && !applied.matches_draft
                        ? html`<button
                              type="button"
                              class="btn small"
                              ?disabled=${this.busy}
                              @click=${() => void this.reset("applied")}
                          >
                              ${t("schedule.actions.reset_applied")}
                          </button>`
                        : nothing
                }
            </div>
            ${this.errors.render("draft", { busy: this.busy })}
        </voltems-card>`;
    }

    private readonly openInstruction = (): void => {
        this.instructionOpen = true;
    };

    /** Phone: the draft card scrolled away, so its essentials stay above the dock (17.11). */
    private renderDraftBar(view: ScheduleView) {
        if (this.draftInView || this.selection.size) return nothing;
        const v = view.validation;
        const gain = view.estimate
            ? formatMoney(view.estimate.gain, { locale: this.locale, sign: "both" })
            : null;
        return html`<div class="dbar" role="region" aria-label=${t("schedule.summary.title")}>
            <span class="dbar-text">
                <span class=${`dbar-count ${v.ok ? "ok" : "bad"}`}>${t("schedule.summary.ranges", { count: v.range_count, max: v.max_slots })}</span>
                ${gain ? html`<span class="dbar-gain">${gain}</span>` : nothing}
            </span>
            <button
                type="button"
                class=${`btn small primary ${needsSend(view) ? "pulse" : ""}`}
                ?disabled=${!v.ok || this.busy}
                @click=${this.openInstruction}
            >
                ${t("schedule.actions.confirm_short")}
            </button>
        </div>`;
    }

    private renderSelectionBar() {
        const count = this.selection.size;
        if (!count) return nothing;
        return html`<div class="selbar" role="toolbar">
            <span>${t("schedule.list.selected", { count })}</span>
            <button type="button" class="btn small ghost" @click=${() => {
                this.selection = new Set();
                this.anchor = undefined;
            }}>
                ${t("schedule.actions.clear_selection")}
            </button>
            <button
                type="button"
                class="btn small primary"
                @click=${() => this.openHours(sortedHours(this.selection))}
            >
                ${t("schedule.actions.edit_selected", { count })}
            </button>
        </div>`;
    }

    private refreshControl(): void {
        const card = this.renderRoot.querySelector("voltems-control-card") as
            | (HTMLElement & { refresh(): Promise<void> })
            | null;
        void card?.refresh();
    }

    /** Phone: draft, estimate, hours. Desktop: hours 3/5, sticky draft + estimate 2/5 (17.11). */
    private renderPlan(view: ScheduleView) {
        return html`<div class="plan">
            <div class="plan-side">
                ${this.renderSummary(view)}
                <voltems-schedule-estimate
                    .estimate=${view.estimate}
                    .auto=${this.previewOn ? previewSummary(this.preview, view.estimate?.gain, view.draft) : undefined}
                    .autoOn=${this.previewOn}
                    @auto-toggle=${(e: CustomEvent<{ on: boolean }>) => this.setPreviewOn(e.detail.on)}
                    .locale=${this.locale}
                    @auto-details=${() => {
                        this.previewOpen = true;
                    }}
                ></voltems-schedule-estimate>
                ${this.errors.render("preview")}
            </div>
            <div class="plan-main">
                <voltems-card heading=${t("schedule.list.title")}>
                    <button
                        slot="action"
                        type="button"
                        class="btn small ghost"
                        @click=${() => {
                            this.selection = new Set(Array.from({ length: HOURS }, (_, h) => h));
                        }}
                    >
                        ${t("schedule.actions.select_all")}
                    </button>
                    <p class="hint">${t("schedule.list.hint")}</p>
                    <voltems-schedule-list
                        .view=${view}
                        .selection=${this.selection}
                        .locale=${this.locale}
                        .timeZone=${this.hass?.config?.time_zone}
                        @hour-open=${(e: CustomEvent<{ hour: number }>) => this.openHours([e.detail.hour])}
                        @hour-toggle=${(e: CustomEvent<{ hour: number; shift?: boolean }>) =>
                            this.toggle(e.detail.hour, e.detail.shift ?? false)}
                    ></voltems-schedule-list>
                </voltems-card>
                ${this.renderSelectionBar()} ${this.renderDraftBar(view)}
            </div>
        </div>`;
    }

    private renderSpread(view: ScheduleView, editing: Editing) {
        const value = editing.value;
        if (editing.hours.length < 2 || value.mode !== "charge" || !value.grid_charge)
            return nothing;
        const p = this.payload;
        const voltage = (p?.configured && p.state?.battery_voltage_v) || NOMINAL_VOLTAGE;
        const start = spreadStartSoc({
            hours: editing.hours,
            nowHour: hourOf(new Date().toISOString(), this.hass?.config?.time_zone),
            socNow: p?.configured ? p.state?.battery_soc : null,
            reserveSoc: view.reserve_soc,
        });
        const fromSoc = this.spreadFrom ?? start.soc;
        // Charging that starts now has only the rest of the current hour (15.11: sent at 21:51).
        const hours = spreadHours(editing.hours, new Date(), this.hass?.config?.time_zone);
        const amps = spreadChargeCurrent({
            capacityKwh: view.capacity_kwh,
            fromSoc,
            targetSoc: value.tou_soc,
            hours,
            voltageV: voltage,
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
                        if (amps != null && this.editing) {
                            this.editing = {
                                ...this.editing,
                                value: { ...this.editing.value, grid_charge_current_a: amps },
                            };
                        }
                    }}
                >
                    ${t("schedule.editor.spread.apply")}
                </button>
            </div>
        </div>`;
    }

    private renderEditor(view: ScheduleView) {
        const editing = this.editing;
        const first = editing?.hours[0] ?? 0;
        const heading = !editing
            ? ""
            : editing.hours.length === 1
              ? t("schedule.editor.hour_title", { range: hourRangeLabel(first) })
              : t("schedule.editor.bulk_title", { count: editing.hours.length });
        return html`<voltems-overlay
            heading=${heading}
            .open=${editing !== undefined}
            @closed=${() => {
                this.editing = undefined;
            }}
        >
            ${
                editing
                    ? html`<p class="note">${t("schedule.editor.draft_note")}</p>
                          <voltems-hour-editor
                              .value=${editing.value}
                              .profiles=${view.profiles}
                              .limits=${view.limits}
                              .reserveSoc=${view.reserve_soc}
                              @value-changed=${(e: CustomEvent<{ value: HourSetting }>) => {
                                  this.editing = { ...editing, value: e.detail.value };
                              }}
                          ></voltems-hour-editor>
                          ${this.renderSpread(view, editing)}
                          <div class="sheet-actions">
                              <button
                                  type="button"
                                  class="btn small ghost profile"
                                  @click=${() => {
                                      this.editing = {
                                          ...editing,
                                          value: { ...view.profiles[editing.value.mode] },
                                      };
                                  }}
                              >
                                  ${t("schedule.editor.load_profile")}
                              </button>
                              <button type="button" class="btn" @click=${() => {
                                  this.editing = undefined;
                              }}>
                                  ${t("schedule.editor.cancel")}
                              </button>
                              <button
                                  type="button"
                                  class="btn primary"
                                  ?disabled=${this.busy}
                                  @click=${this.applyEdit}
                              >
                                  ${t("schedule.editor.apply")}
                              </button>
                          </div>
                          ${this.errors.render("edit", { busy: this.busy })}`
                    : nothing
            }
        </voltems-overlay>`;
    }

    private renderModeConfirm() {
        const mode = this.modeConfirm;
        return html`<voltems-overlay
            variant="modal"
            heading=${mode ? t(`schedule.mode_switch.confirm.title_${mode}`) : ""}
            .open=${mode !== undefined}
            @closed=${() => {
                this.modeConfirm = undefined;
            }}
        >
            ${
                mode
                    ? html`<p class="mode-body">${t(`schedule.mode_switch.confirm.body_${mode}`)}</p>
                          <div class="actions end">
                              <button type="button" class="btn" @click=${() => {
                                  this.modeConfirm = undefined;
                              }}>
                                  ${t("settings.cancel")}
                              </button>
                              <button
                                  type="button"
                                  class="btn primary"
                                  ?disabled=${this.busy}
                                  @click=${() => void this.setMode(mode)}
                              >
                                  ${t("schedule.mode_switch.confirm.button")}
                              </button>
                          </div>`
                    : nothing
            }
        </voltems-overlay>`;
    }

    override render() {
        const p = this.payload;
        if (!p?.configured) {
            return html`<voltems-card><p class="center">${t(p ? "status.not_configured.body" : "status.connecting")}</p></voltems-card>`;
        }
        const view = this.view;
        return html`
            <div class="top">
                <voltems-segmented
                    .label=${t("schedule.mode_switch.label")}
                    .options=${[
                        { value: "manual", label: t("schedule.mode_switch.manual") },
                        { value: "auto", label: t("schedule.mode_switch.auto") },
                    ]}
                    .value=${live(this.pendingMode ?? this.mode)}
                    .disabled=${this.busy}
                    @value-changed=${(e: CustomEvent<{ value: Mode }>) => this.pickMode(e.detail.value)}
                ></voltems-segmented>
                <voltems-segmented
                    .label=${t("schedule.tabs.label")}
                    .options=${[
                        { value: "plan", label: t("schedule.tabs.plan") },
                        ...(this.mode === "auto"
                            ? [{ value: "actual", label: t("schedule.tabs.actual") }]
                            : []),
                        { value: "inverter", label: t("schedule.tabs.inverter") },
                    ]}
                    .value=${this.mode !== "auto" && this.tab === "actual" ? "plan" : this.tab}
                    @value-changed=${(e: CustomEvent<{ value: Tab }>) => {
                        this.tab = e.detail.value;
                    }}
                ></voltems-segmented>
            </div>
            ${this.errors.render("mode", { busy: this.busy })}
            ${view ? this.errors.render("load", { message: t("common.load_failed") }) : nothing}
            ${
                !view
                    ? html`<voltems-card>
                          ${
                              this.errors.has("load")
                                  ? this.errors.render("load", { message: t("common.load_failed") })
                                  : html`<p class="center">${t("schedule.loading")}</p>`
                          }
                      </voltems-card>`
                    : this.tab === "actual" && this.mode === "auto"
                      ? html`<div class="stack">
                            <voltems-schedule-review
                                .hass=${this.hass}
                                .revision=${this.autoView?.revision ?? 0}
                            ></voltems-schedule-review>
                            <voltems-schedule-actual
                                .hass=${this.hass}
                                .timeZone=${this.hass?.config?.time_zone}
                                .revision=${this.autoView?.revision ?? 0}
                            ></voltems-schedule-actual>
                        </div>`
                      : this.tab !== "inverter"
                        ? this.mode === "auto"
                            ? html`${this.errors.render("auto", { message: t("common.load_failed") })}<voltems-schedule-auto
                                .auto=${this.autoView}
                                .timeZone=${this.hass?.config?.time_zone}
                                .controlOn=${this.controlOn}
                                @instruction=${() => {
                                    this.instructionOpen = true;
                                }}
                            ></voltems-schedule-auto>`
                            : this.renderPlan(view)
                        : html`<div class="stack" @snapshot-saved=${() => this.refreshControl()}><voltems-schedule-physical
                            .tou=${this.tou}
                            .expected=${view.applied?.program ?? null}
                            .locale=${this.locale}
                            .timeZone=${this.hass?.config?.time_zone}
                        ></voltems-schedule-physical>
                        <voltems-control-card
                            .hass=${this.hass}
                            .enabled=${p.control_enabled}
                            .timeZone=${this.hass?.config?.time_zone}
                        ></voltems-control-card>
                        <voltems-schedule-snapshots
                            .hass=${this.hass}
                            .locale=${this.locale}
                            .timeZone=${this.hass?.config?.time_zone}
                        ></voltems-schedule-snapshots></div>`
            }
            ${view ? this.renderEditor(view) : nothing}
            ${this.renderModeConfirm()}
            <voltems-overlay
                heading=${t("schedule.preview.title")}
                .open=${this.previewOpen && this.previewOn && view !== undefined}
                @closed=${() => {
                    this.previewOpen = false;
                }}
            >
                <voltems-schedule-auto-preview
                    .preview=${this.preview}
                    .view=${view}
                    .locale=${this.locale}
                    .timeZone=${this.hass?.config?.time_zone}
                    .busy=${this.busy}
                    @auto-load=${() => void this.loadPreview()}
                ></voltems-schedule-auto-preview>
                ${this.errors.render("load_preview", { busy: this.busy })}
            </voltems-overlay>
            <voltems-overlay
                heading=${t("schedule.instruction.title")}
                .open=${this.instructionOpen}
                @closed=${() => {
                    this.instructionOpen = false;
                }}
            >
                <voltems-schedule-instruction
                    .view=${this.mode === "auto" ? (this.autoView?.schedule ?? undefined) : view}
                    .locale=${this.locale}
                    .busy=${this.busy}
                    .controlOn=${this.controlOn}
                    @mark-applied=${() => void this.markApplied()}
                ></voltems-schedule-instruction>
                ${this.errors.render("applied", { busy: this.busy })}
                ${
                    this.instructionOpen
                        ? html`<voltems-control-advanced
                                  .preview=${this.writePreview}
                              ></voltems-control-advanced>
                              <voltems-control-send
                                  slot="footer"
                                  .hass=${this.hass}
                                  @preview-changed=${(e: CustomEvent<ControlPreview>) => {
                                      this.writePreview = e.detail;
                                  }}
                              ></voltems-control-send>`
                        : nothing
                }
            </voltems-overlay>
        `;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
            }
            .top {
                display: flex;
                flex-wrap: wrap;
                align-items: center;
                gap: var(--vem-space-2);
                margin-bottom: var(--vem-space-3);
            }
            .stack {
                display: grid;
                grid-template-columns: minmax(0, 1fr);
                gap: var(--vem-space-3);
            }
            .mode-body {
                margin: 0 0 var(--vem-space-4);
                font-size: 14px;
                line-height: 1.5;
            }
            .center {
                text-align: center;
                color: var(--vem-text-2);
            }
            .hint {
                margin: 0 0 var(--vem-space-3);
                font-size: 13px;
                color: var(--vem-text-2);
            }
            .sync-wrap {
                display: inline-flex;
                align-items: center;
                gap: var(--vem-space-2);
            }
            .sync {
                font-size: 12px;
                font-weight: 600;
                padding: 2px 8px;
                border-radius: var(--vem-radius-pill);
                border: 1px solid var(--vem-border);
                color: var(--vem-text-2);
            }
            .sync.s-in_sync {
                color: var(--vem-ok);
                border-color: var(--vem-ok);
            }
            .sync.s-out_of_sync,
            .sync.s-unreadable {
                color: var(--vem-warning);
                border-color: var(--vem-warning);
            }
            .counter {
                display: flex;
                flex-wrap: wrap;
                align-items: baseline;
                gap: var(--vem-space-2);
                font-size: 13px;
                color: var(--vem-text-2);
            }
            .counter .count {
                font-size: 24px;
                font-weight: 700;
                font-variant-numeric: tabular-nums;
            }
            .counter.ok .count {
                color: var(--vem-ok);
            }
            .counter.bad .count {
                color: var(--vem-error);
            }
            .issues {
                margin: var(--vem-space-2) 0 0;
                padding-left: 18px;
                font-size: 13px;
                color: var(--vem-error);
                line-height: 1.5;
            }
            .meta {
                margin: var(--vem-space-2) 0 var(--vem-space-3);
                font-size: 13px;
                color: var(--vem-text-2);
            }
            /* Draft card: count and info on the left, the confirm on the right (17.11). */
            .draft-grid {
                display: grid;
                grid-template-columns: minmax(0, 1fr) auto;
                grid-template-areas: "count confirm" "info confirm";
                column-gap: var(--vem-space-3);
                align-items: center;
            }
            .draft-grid .counter {
                grid-area: count;
            }
            .draft-grid .info {
                grid-area: info;
            }
            .confirm {
                grid-area: confirm;
                align-self: center;
                min-width: 150px;
                min-height: 48px;
                padding: 0 var(--vem-space-5);
                white-space: nowrap;
            }
            .pulse:not(:disabled) {
                animation: vem-pulse 2.4s ease-out infinite;
            }
            @keyframes vem-pulse {
                0% {
                    box-shadow: 0 0 0 0 color-mix(in srgb, var(--vem-accent) 45%, transparent);
                }
                70%,
                100% {
                    box-shadow: 0 0 0 10px color-mix(in srgb, var(--vem-accent) 0%, transparent);
                }
            }
            @media (prefers-reduced-motion: reduce) {
                .pulse:not(:disabled) {
                    animation: none;
                }
            }
            .plan {
                display: grid;
                grid-template-columns: minmax(0, 1fr);
                gap: var(--vem-space-3);
                align-items: start;
            }
            .plan-side,
            .plan-main {
                display: grid;
                grid-template-columns: minmax(0, 1fr);
                gap: var(--vem-space-3);
            }
            @media (min-width: 870px) {
                .plan {
                    grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
                }
                .plan-main {
                    grid-column: 1;
                    grid-row: 1;
                }
                .plan-side {
                    grid-column: 2;
                    grid-row: 1;
                    position: sticky;
                    top: calc(var(--vem-header-height) + var(--vem-space-3));
                }
                .dbar {
                    display: none;
                }
            }
            .dbar {
                position: sticky;
                bottom: calc(var(--vem-dock-space) - 24px);
                z-index: 2;
                display: flex;
                align-items: center;
                gap: var(--vem-space-3);
                padding: var(--vem-space-2) var(--vem-space-2) var(--vem-space-2) var(--vem-space-4);
                border-radius: var(--vem-radius-pill);
                border: 1px solid var(--vem-border);
                background: var(--vem-glass);
                backdrop-filter: blur(12px);
                font-size: 13px;
                animation: vem-rise 0.2s ease-out;
            }
            @keyframes vem-rise {
                from {
                    opacity: 0;
                    transform: translateY(12px);
                }
            }
            .dbar-text {
                flex: 1;
                display: flex;
                align-items: baseline;
                gap: var(--vem-space-2);
                min-width: 0;
                white-space: nowrap;
            }
            .dbar-count {
                font-weight: 700;
            }
            .dbar-count.ok {
                color: var(--vem-ok);
            }
            .dbar-count.bad {
                color: var(--vem-error);
            }
            .dbar-gain {
                color: var(--vem-text-2);
                font-variant-numeric: tabular-nums;
            }
            .dbar .btn {
                white-space: nowrap;
            }
            .selbar {
                position: sticky;
                bottom: calc(var(--vem-dock-space) - 24px);
                z-index: 2;
                display: flex;
                align-items: center;
                gap: var(--vem-space-2);
                padding: var(--vem-space-2) var(--vem-space-3);
                border-radius: var(--vem-radius-pill);
                border: 1px solid var(--vem-border);
                background: var(--vem-glass);
                backdrop-filter: blur(12px);
                font-size: 13px;
            }
            .selbar span {
                flex: 1;
                white-space: nowrap;
            }
            .selbar .btn {
                white-space: nowrap;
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

defineOnce("voltems-view-schedule", VoltemsViewSchedule);
