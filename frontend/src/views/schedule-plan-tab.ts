import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { type AutoPreview, previewSummary } from "../lib/auto-preview";
import { HOURS } from "../lib/schedule";
import { controls } from "../styles/controls";
import type { ScheduleView } from "../types/schedule";
import "./schedule-bars";
import "./schedule-draft-card";
import "./schedule-estimate";
import "./schedule-list";

/**
 * The Manual "Plan" tab: the draft card and the estimate (sticky 2/5 on desktop), the hour list
 * (3/5) and, on a phone, the bars above the dock (17.11). The draft card's events, the estimate's
 * `auto-toggle` / `auto-details` and the list's `hour-open` / `hour-toggle` bubble to the screen;
 * the bars fire `selection-clear`, `selection-edit`, `select-all` and `draft-confirm`.
 */
export class VoltemsSchedulePlanTab extends LitElement {
    static override properties = {
        view: { attribute: false },
        selection: { attribute: false },
        busy: { type: Boolean },
        locale: {},
        timeZone: { attribute: false },
        previewOn: { type: Boolean },
        preview: { attribute: false },
        undoLabel: { attribute: false },
        draftError: { attribute: false },
        previewError: { attribute: false },
        draftInView: { state: true },
    };

    declare view: ScheduleView | undefined;
    declare selection: Set<number>;
    declare busy: boolean;
    declare locale: string | undefined;
    declare timeZone: string | undefined;
    declare previewOn: boolean;
    declare preview: AutoPreview | undefined;
    declare undoLabel: string | undefined;
    declare draftError: unknown;
    declare previewError: unknown;
    /** The draft card is on screen; when not, the phone shows the draft bar (17.11). */
    declare draftInView: boolean;
    private observed: Element | null = null;
    private readonly draftObserver = new IntersectionObserver((entries) => {
        const entry = entries[entries.length - 1];
        if (entry) this.draftInView = entry.isIntersecting;
    });

    constructor() {
        super();
        this.view = undefined;
        this.selection = new Set();
        this.busy = false;
        this.locale = undefined;
        this.timeZone = undefined;
        this.previewOn = false;
        this.preview = undefined;
        this.undoLabel = undefined;
        this.draftError = nothing;
        this.previewError = nothing;
        this.draftInView = true;
    }

    override disconnectedCallback(): void {
        this.draftObserver.disconnect();
        this.observed = null;
        super.disconnectedCallback();
    }

    /** Watch the draft card (re-created with the view). */
    protected override updated(): void {
        const card = this.renderRoot.querySelector(".draft");
        if (card === this.observed) return;
        this.draftObserver.disconnect();
        this.observed = card;
        if (card) this.draftObserver.observe(card);
        else this.draftInView = true;
    }

    private fire(name: string): void {
        this.dispatchEvent(new CustomEvent(name, { bubbles: true, composed: true }));
    }

    override render() {
        const view = this.view;
        if (!view) return nothing;
        return html`<div class="plan">
            <div class="plan-side">
                <voltems-schedule-draft-card
                    class="draft"
                    .view=${view}
                    .busy=${this.busy}
                    .timeZone=${this.timeZone}
                    .undoLabel=${this.undoLabel}
                    .error=${this.draftError}
                ></voltems-schedule-draft-card>
                <voltems-schedule-estimate
                    .estimate=${view.estimate}
                    .auto=${this.previewOn ? previewSummary(this.preview, view.estimate?.gain, view.draft) : undefined}
                    .autoOn=${this.previewOn}
                    .locale=${this.locale}
                ></voltems-schedule-estimate>
                ${this.previewError}
            </div>
            <div class="plan-main">
                <voltems-card heading=${t("schedule.list.title")}>
                    <button slot="action" type="button" class="btn small ghost" @click=${() => this.fire("select-all")}>
                        ${t("schedule.actions.select_all")}
                    </button>
                    <p class="hint">${t("schedule.list.hint")}</p>
                    <voltems-schedule-list
                        .view=${view}
                        .selection=${this.selection}
                        .locale=${this.locale}
                        .timeZone=${this.timeZone}
                    ></voltems-schedule-list>
                </voltems-card>
                <voltems-selection-bar .count=${this.selection.size}></voltems-selection-bar>
                ${
                    this.draftInView || this.selection.size
                        ? nothing
                        : html`<voltems-draft-bar
                              .view=${view}
                              .busy=${this.busy}
                              .locale=${this.locale}
                          ></voltems-draft-bar>`
                }
            </div>
        </div>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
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

/** Hours 0-23 for "Zaznacz wszystko". */
export const ALL_HOURS: ReadonlySet<number> = new Set(Array.from({ length: HOURS }, (_, h) => h));

defineOnce("voltems-schedule-plan-tab", VoltemsSchedulePlanTab);
