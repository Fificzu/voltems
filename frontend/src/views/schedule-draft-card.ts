import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-info";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { dateFormat } from "../lib/format";
import { controls } from "../styles/controls";
import type { ScheduleIssue, ScheduleView } from "../types/schedule";

/** Text of a validation issue, with the affected hours. */
export function issueText(issue: ScheduleIssue): string {
    const params: Record<string, string | number> = {};
    for (const [key, value] of Object.entries(issue.params)) params[key] = value ?? "—";
    const text = t(`schedule.issue.${issue.code}`, params);
    if (!issue.hours.length || issue.code === "too_many_ranges") return text;
    return `${text}. ${t("schedule.issue.hours", { hours: issue.hours.map((h) => `${h}:00`).join(", ") })}`;
}

/** The inverter does not run the draft yet (ToU fields or settings differ): the confirm pulses. */
export function needsSend(view: ScheduleView): boolean {
    const i = view.instruction;
    if (!view.validation.ok || !i) return false;
    return (i.tou_writes ?? 0) > 0 || Object.keys(i.control_differences).length > 0;
}

/** The confirm button pulses while the inverter does not run the draft (17.11). */
export const pulseStyles = css`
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
`;

/**
 * The "Szkic" card (17.11): range count, status and buttons on the left, "Zatwierdź szkic" on
 * the right. Fires `draft-confirm`, `draft-profiles`, `draft-reset` with `{ source }` and
 * `draft-undo`; `error` is the failed draft action, rendered under the buttons.
 */
export class VoltemsScheduleDraftCard extends LitElement {
    static override properties = {
        view: { attribute: false },
        busy: { type: Boolean },
        timeZone: { attribute: false },
        undoLabel: { attribute: false },
        error: { attribute: false },
    };

    declare view: ScheduleView | undefined;
    declare busy: boolean;
    declare timeZone: string | undefined;
    /** i18n key of the undo button; undefined: nothing to undo. */
    declare undoLabel: string | undefined;
    declare error: unknown;

    constructor() {
        super();
        this.view = undefined;
        this.busy = false;
        this.timeZone = undefined;
        this.undoLabel = undefined;
        this.error = nothing;
    }

    private fire(name: string, detail?: unknown): void {
        this.dispatchEvent(new CustomEvent(name, { detail, bubbles: true, composed: true }));
    }

    private appliedText(view: ScheduleView): string {
        const applied = view.applied;
        if (!applied) return t("schedule.summary.applied_none");
        if (!applied.matches_draft) return t("schedule.summary.applied_differs");
        return t("schedule.summary.applied_at", {
            time: dateFormat({
                timeZone: this.timeZone,
                day: "2-digit",
                month: "2-digit",
                hour: "2-digit",
                minute: "2-digit",
            }).format(new Date(applied.at)),
        });
    }

    override render() {
        const view = this.view;
        if (!view) return nothing;
        const v = view.validation;
        const applied = view.applied;
        const writes = view.instruction?.tou_writes;
        return html`<voltems-card heading=${t("schedule.summary.title")}>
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
                    @click=${() => this.fire("draft-confirm")}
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
                        ${this.appliedText(view)}${
                            writes == null
                                ? nothing
                                : html` · ${writes === 0 ? t("schedule.summary.writes_none") : t("schedule.summary.writes", { count: writes })}`
                        }
                    </p>
                </div>
            </div>
            <div class="actions">
                <button type="button" class="btn small" @click=${() => this.fire("draft-profiles")}>
                    ${t("schedule.actions.profiles")}
                </button>
                <button
                    type="button"
                    class="btn small"
                    ?disabled=${this.busy || !view.physical}
                    @click=${() => this.fire("draft-reset", { source: "inverter" })}
                >
                    ${t("schedule.actions.reset_inverter")}
                </button>
                ${
                    this.undoLabel
                        ? html`<button type="button" class="btn small" ?disabled=${this.busy} @click=${() => this.fire("draft-undo")}>
                              ${t(this.undoLabel)}
                          </button>`
                        : nothing
                }
                ${
                    applied && !applied.matches_draft
                        ? html`<button
                              type="button"
                              class="btn small"
                              ?disabled=${this.busy}
                              @click=${() => this.fire("draft-reset", { source: "applied" })}
                          >
                              ${t("schedule.actions.reset_applied")}
                          </button>`
                        : nothing
                }
            </div>
            ${this.error}
        </voltems-card>`;
    }

    static override styles = [
        controls,
        pulseStyles,
        css`
            :host {
                display: block;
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
        `,
    ];
}

defineOnce("voltems-schedule-draft-card", VoltemsScheduleDraftCard);
