import { css, html, LitElement, nothing, type PropertyValues } from "lit";
import { live } from "lit/directives/live.js";
import "../components/voltems-card";
import "../components/voltems-overlay";
import "../components/voltems-segmented";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { ActionErrors } from "../lib/action-errors";
import { type AutoPreview, previewSummary } from "../lib/auto-preview";
import { navigate } from "../lib/navigation";
import { applyToHours, HOURS, sortedHours, toggleHours } from "../lib/schedule";
import { controls } from "../styles/controls";
import type { AutoResponse } from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import type { VoltemsPayload } from "../types/payload";
import type { ControlPreview, HourSetting, ScheduleView } from "../types/schedule";
import "./control-advanced";
import "./control-send";
import "./schedule-actual";
import "./schedule-auto";
import "./schedule-auto-preview";
import "./schedule-bars";
import { type Message, type ScheduleAction, ScheduleData } from "./schedule-data";
import "./schedule-draft-card";
import "./schedule-estimate";
import type { Editing } from "./schedule-hour-sheet";
import "./schedule-hour-sheet";
import "./schedule-instruction";
import "./schedule-inverter-tab";
import "./schedule-list";
import { PreviewController } from "./schedule-preview-controller";
import "./schedule-review";

type Tab = "plan" | "actual" | "inverter";
type Mode = "manual" | "auto";
const NOMINAL_VOLTAGE = 51.2;

/**
 * Schedule screen (docs/06-ui.md, D-060, D-067): the Manual draft edited as a table (a draft
 * only until "Zatwierdź szkic" sends it), AUTO's plan, plan vs reality and the inverter tab.
 * Data in ScheduleData, the AUTO preview and undo in PreviewController; the cards are elements.
 */
export class VoltemsViewSchedule extends LitElement {
    static override properties = {
        hass: { attribute: false },
        prefix: {},
        payload: { attribute: false },
        locale: {},
        tab: { state: true },
        writePreview: { state: true },
        selection: { state: true },
        editing: { state: true },
        instructionOpen: { state: true },
        draftInView: { state: true },
        modeConfirm: { state: true },
        pendingMode: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare prefix: string;
    declare payload: VoltemsPayload | undefined;
    declare locale: string | undefined;
    declare tab: Tab;
    declare selection: Set<number>;
    declare editing: Editing | undefined;
    declare instructionOpen: boolean;
    /** Write preview loaded by the send footer, shown under "Zaawansowane" (D-118). */
    declare writePreview: ControlPreview | undefined;
    /** Mode the user picked while control is on: asked for in a dialog before switching. */
    declare modeConfirm: Mode | undefined;
    /** Mode being switched to, shown on the switch until the payload reports it. */
    declare pendingMode: Mode | undefined;
    /** The draft card is on screen; when not, the phone shows the draft bar (17.11). */
    declare draftInView: boolean;
    /** Last hour clicked in the list: the start of a Shift run. */
    private anchor: number | undefined;
    private observed: Element | null = null;
    private readonly draftObserver = new IntersectionObserver((entries) => {
        const entry = entries[entries.length - 1];
        if (entry) this.draftInView = entry.isIntersecting;
    });
    private fetchedRevision = -1;
    private fetchedAuto = "";

    private readonly data = new ScheduleData(this, () => this.hass);
    private readonly errors = new ActionErrors<ScheduleAction>(this);
    private readonly previews = new PreviewController(
        this,
        this.data,
        this.errors,
        () => Boolean(this.hass) && this.mode === "manual" && this.tab === "plan",
    );

    constructor() {
        super();
        this.hass = undefined;
        this.prefix = "/voltems";
        this.payload = undefined;
        this.locale = undefined;
        this.tab = "plan";
        this.selection = new Set();
        this.editing = undefined;
        this.instructionOpen = false;
        this.writePreview = undefined;
        this.draftInView = true;
        this.modeConfirm = undefined;
        this.pendingMode = undefined;
    }

    // Read through the controllers (tests and the cards use them).
    get view(): ScheduleView | undefined {
        return this.data.view;
    }
    get autoView(): AutoResponse | undefined {
        return this.data.autoView;
    }
    get busy(): boolean {
        return this.data.busy;
    }
    get preview(): AutoPreview | undefined {
        return this.previews.preview;
    }
    get undoDraft(): HourSetting[] | undefined {
        return this.previews.undoDraft;
    }

    private get mode(): Mode {
        const p = this.payload;
        return p?.configured && p.auto?.mode === "auto" ? "auto" : "manual";
    }

    private get controlOn(): boolean {
        return Boolean(this.payload?.configured && this.payload.control_enabled);
    }

    private get timeZone(): string | undefined {
        return this.hass?.config?.time_zone;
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

    protected override willUpdate(changed: PropertyValues<this>): void {
        if (changed.has("payload") && this.pendingMode === this.mode) this.pendingMode = undefined;
    }

    protected override updated(): void {
        this.observeDraft();
        this.previews.refresh();
        const p = this.payload;
        if (!this.hass || !p?.configured) return;
        // The physical program moved (or first load): refresh both views.
        const autoKey = `${this.mode}|${p.auto?.revision ?? 0}`;
        if (this.mode === "auto" && autoKey !== this.fetchedAuto) {
            this.fetchedAuto = autoKey;
            void this.errors.run("auto", () => this.data.loadAuto());
        }
        const revision = p.tou?.revision ?? 0;
        if (revision === this.fetchedRevision) return;
        this.fetchedRevision = revision;
        void this.errors.run("load", () => this.data.load());
    }

    /** A change of the draft; any change but the ones that keep an undo ends it. */
    private command(message: Message, keepUndo = false): Promise<ScheduleView | undefined> {
        if (!keepUndo) this.previews.clearUndo();
        return this.data.command(message);
    }

    // Kept as a method: a test drives it directly.
    private loadPreview(): Promise<boolean> {
        return this.previews.loadIntoDraft();
    }

    private undoLoad(): Promise<boolean> {
        return this.previews.undo();
    }

    /**
     * "Wczytaj z falownika" / "Odrzuć szkic": the draft from the inverter or the applied one. It
     * replaces the whole draft in one tap, so the draft before it is kept for an undo.
     */
    private reset(source: "inverter" | "applied"): Promise<boolean> {
        return this.errors.run("draft", async () => {
            const before = this.view?.draft.map((h) => ({ ...h }));
            const view = await this.command({ type: "voltems/schedule/reset", source }, true);
            if (view && before) this.previews.keep(before, source);
            return view !== undefined;
        });
    }

    private openHours(hours: number[]): void {
        const view = this.view;
        const first = hours[0];
        if (!view || first === undefined) return;
        this.editing = { hours, value: { ...(view.draft[first] as HourSetting) } };
    }

    private toggle(hour: number, shift = false): void {
        this.selection = toggleHours(this.selection, hour, this.anchor, shift);
        this.anchor = hour;
    }

    private clearSelection(): void {
        this.selection = new Set();
        this.anchor = undefined;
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
                this.clearSelection();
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
        return this.errors.run("mode", () =>
            this.data.whileBusy(async () => {
                this.modeConfirm = undefined;
                this.pendingMode = mode;
                const auto = await this.data.call<AutoResponse>({
                    type: "voltems/auto/mode",
                    mode,
                });
                if (auto === undefined) this.pendingMode = undefined; // failed: the real mode again
                return auto !== undefined;
            }),
        );
    }

    private markApplied(): Promise<boolean> {
        return this.errors.run("applied", async () => {
            const source = this.mode === "auto" ? "auto" : "draft";
            const view = await this.command({ type: "voltems/schedule/mark_applied", source });
            if (!view) return false;
            this.instructionOpen = false;
            await this.data.loadTou();
            return true;
        });
    }

    private readonly openInstruction = (): void => {
        this.instructionOpen = true;
    };

    // ── rendering ──────────────────────────────────────────────────────

    /** Phone: draft, estimate, hours. Desktop: hours 3/5, sticky draft + estimate 2/5 (17.11). */
    private renderPlan(view: ScheduleView) {
        const previews = this.previews;
        return html`<div class="plan">
            <div class="plan-side">
                <voltems-schedule-draft-card
                    class="draft"
                    .view=${view}
                    .busy=${this.busy}
                    .timeZone=${this.timeZone}
                    .undoLabel=${previews.undoLabel}
                    .error=${this.errors.render("draft", { busy: this.busy })}
                    @draft-confirm=${this.openInstruction}
                    @draft-profiles=${() => navigate(`${this.prefix}/settings/profiles`)}
                    @draft-reset=${(e: CustomEvent<{ source: "inverter" | "applied" }>) =>
                        void this.reset(e.detail.source)}
                    @draft-undo=${() => void this.undoLoad()}
                ></voltems-schedule-draft-card>
                <voltems-schedule-estimate
                    .estimate=${view.estimate}
                    .auto=${previews.on ? previewSummary(previews.preview, view.estimate?.gain, view.draft) : undefined}
                    .autoOn=${previews.on}
                    @auto-toggle=${(e: CustomEvent<{ on: boolean }>) => previews.setOn(e.detail.on)}
                    .locale=${this.locale}
                    @auto-details=${() => previews.setOpen(true)}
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
                        .timeZone=${this.timeZone}
                        @hour-open=${(e: CustomEvent<{ hour: number }>) => this.openHours([e.detail.hour])}
                        @hour-toggle=${(e: CustomEvent<{ hour: number; shift?: boolean }>) =>
                            this.toggle(e.detail.hour, e.detail.shift ?? false)}
                    ></voltems-schedule-list>
                </voltems-card>
                <voltems-selection-bar
                    .count=${this.selection.size}
                    @selection-clear=${() => this.clearSelection()}
                    @selection-edit=${() => this.openHours(sortedHours(this.selection))}
                ></voltems-selection-bar>
                ${
                    this.draftInView || this.selection.size
                        ? nothing
                        : html`<voltems-draft-bar
                              .view=${view}
                              .busy=${this.busy}
                              .locale=${this.locale}
                              @draft-confirm=${this.openInstruction}
                          ></voltems-draft-bar>`
                }
            </div>
        </div>`;
    }

    private renderTab(view: ScheduleView) {
        if (this.tab === "actual" && this.mode === "auto") {
            const revision = this.autoView?.revision ?? 0;
            return html`<div class="stack">
                <voltems-schedule-review .hass=${this.hass} .revision=${revision}></voltems-schedule-review>
                <voltems-schedule-actual
                    .hass=${this.hass}
                    .timeZone=${this.timeZone}
                    .revision=${revision}
                ></voltems-schedule-actual>
            </div>`;
        }
        if (this.tab === "inverter") {
            return html`<voltems-schedule-inverter-tab
                .hass=${this.hass}
                .tou=${this.data.tou}
                .expected=${view.applied?.program ?? null}
                .controlEnabled=${this.controlOn}
                .locale=${this.locale}
                .timeZone=${this.timeZone}
            ></voltems-schedule-inverter-tab>`;
        }
        if (this.mode === "manual") return this.renderPlan(view);
        return html`${this.errors.render("auto", { message: t("common.load_failed") })}<voltems-schedule-auto
                .auto=${this.autoView}
                .timeZone=${this.timeZone}
                .controlOn=${this.controlOn}
                @instruction=${this.openInstruction}
            ></voltems-schedule-auto>`;
    }

    private renderSwitches() {
        return html`<div class="top">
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
        </div>`;
    }

    private renderModeConfirm() {
        const mode = this.modeConfirm;
        const cancel = () => {
            this.modeConfirm = undefined;
        };
        return html`<voltems-overlay
            variant="modal"
            heading=${mode ? t(`schedule.mode_switch.confirm.title_${mode}`) : ""}
            .open=${mode !== undefined}
            @closed=${cancel}
        >
            ${
                mode
                    ? html`<p class="mode-body">${t(`schedule.mode_switch.confirm.body_${mode}`)}</p>
                          <div class="actions end">
                              <button type="button" class="btn" @click=${cancel}>${t("settings.cancel")}</button>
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

    private renderEditor(view: ScheduleView) {
        const p = this.payload;
        return html`<voltems-schedule-hour-sheet
            .view=${view}
            .editing=${this.editing}
            .busy=${this.busy}
            .voltage=${(p?.configured && p.state?.battery_voltage_v) || NOMINAL_VOLTAGE}
            .socNow=${p?.configured ? p.state?.battery_soc : null}
            .timeZone=${this.timeZone}
            .locale=${this.locale}
            .error=${this.errors.render("edit", { busy: this.busy })}
            @editing-changed=${(e: CustomEvent<{ editing: Editing }>) => {
                this.editing = e.detail.editing;
            }}
            @edit-apply=${() => void this.applyEdit()}
            @edit-close=${() => {
                this.editing = undefined;
            }}
        ></voltems-schedule-hour-sheet>`;
    }

    private renderDialogs(view: ScheduleView | undefined) {
        const previews = this.previews;
        return html`<voltems-overlay
                heading=${t("schedule.preview.title")}
                .open=${previews.open && previews.on && view !== undefined}
                @closed=${() => previews.setOpen(false)}
            >
                <voltems-schedule-auto-preview
                    .preview=${previews.preview}
                    .view=${view}
                    .locale=${this.locale}
                    .timeZone=${this.timeZone}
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
                        ? html`<voltems-control-advanced .preview=${this.writePreview}></voltems-control-advanced>
                              <voltems-control-send
                                  slot="footer"
                                  .hass=${this.hass}
                                  @preview-changed=${(e: CustomEvent<ControlPreview>) => {
                                      this.writePreview = e.detail;
                                  }}
                              ></voltems-control-send>`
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
        const loadFailed = this.errors.render("load", { message: t("common.load_failed") });
        return html`
            ${this.renderSwitches()} ${this.errors.render("mode", { busy: this.busy })}
            ${view ? loadFailed : nothing}
            ${
                view
                    ? this.renderTab(view)
                    : html`<voltems-card>
                          ${this.errors.has("load") ? loadFailed : html`<p class="center">${t("schedule.loading")}</p>`}
                      </voltems-card>`
            }
            ${view ? this.renderEditor(view) : nothing} ${this.renderModeConfirm()}
            ${this.renderDialogs(view)}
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
            }
        `,
    ];
}

defineOnce("voltems-view-schedule", VoltemsViewSchedule);
