/**
 * Bars that stick above the dock under the hour list (17.11): the draft's essentials once its
 * card scrolled away, and the selection with its actions. The hosts take no box of their own, so
 * each bar is a sticky item of the list's column, as before.
 */
import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatMoney } from "../lib/format";
import { controls } from "../styles/controls";
import type { ScheduleView } from "../types/schedule";
import { needsSend, pulseStyles } from "./schedule-draft-card";

const barStyles = css`
    :host {
        display: contents;
    }
    .bar {
        position: sticky;
        bottom: calc(var(--vem-dock-space) - 24px);
        z-index: 2;
        display: flex;
        align-items: center;
        border-radius: var(--vem-radius-pill);
        border: 1px solid var(--vem-border);
        background: var(--vem-glass);
        backdrop-filter: blur(12px);
        font-size: 13px;
    }
    .bar .btn {
        white-space: nowrap;
    }
`;

/** Phone: the draft card scrolled away; range count, gain and "Zatwierdź". Fires `draft-confirm`. */
export class VoltemsDraftBar extends LitElement {
    static override properties = {
        view: { attribute: false },
        busy: { type: Boolean },
        locale: {},
    };

    declare view: ScheduleView | undefined;
    declare busy: boolean;
    declare locale: string | undefined;

    constructor() {
        super();
        this.view = undefined;
        this.busy = false;
        this.locale = undefined;
    }

    override render() {
        const view = this.view;
        if (!view) return nothing;
        const v = view.validation;
        const gain = view.estimate
            ? formatMoney(view.estimate.gain, { locale: this.locale, sign: "both" })
            : null;
        return html`<div class="bar dbar" role="region" aria-label=${t("schedule.summary.title")}>
            <span class="dbar-text">
                <span class=${`dbar-count ${v.ok ? "ok" : "bad"}`}>${t("schedule.summary.ranges", { count: v.range_count, max: v.max_slots })}</span>
                ${gain ? html`<span class="dbar-gain">${gain}</span>` : nothing}
            </span>
            <button
                type="button"
                class=${`btn small primary ${needsSend(view) ? "pulse" : ""}`}
                ?disabled=${!v.ok || this.busy}
                @click=${() =>
                    this.dispatchEvent(
                        new CustomEvent("draft-confirm", { bubbles: true, composed: true }),
                    )}
            >
                ${t("schedule.actions.confirm_short")}
            </button>
        </div>`;
    }

    static override styles = [
        controls,
        pulseStyles,
        barStyles,
        css`
            @media (min-width: 870px) {
                .dbar {
                    display: none;
                }
            }
            .dbar {
                gap: var(--vem-space-3);
                padding: var(--vem-space-2) var(--vem-space-2) var(--vem-space-2) var(--vem-space-4);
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
        `,
    ];
}

/** Selected hours: their count, "Odznacz" (`selection-clear`) and "Edytuj" (`selection-edit`). */
export class VoltemsSelectionBar extends LitElement {
    static override properties = {
        count: { type: Number },
    };

    declare count: number;

    constructor() {
        super();
        this.count = 0;
    }

    private fire(name: string): void {
        this.dispatchEvent(new CustomEvent(name, { bubbles: true, composed: true }));
    }

    override render() {
        const count = this.count;
        if (!count) return nothing;
        return html`<div class="bar selbar" role="toolbar">
            <span>${t("schedule.list.selected", { count })}</span>
            <button type="button" class="btn small ghost" @click=${() => this.fire("selection-clear")}>
                ${t("schedule.actions.clear_selection")}
            </button>
            <button type="button" class="btn small primary" @click=${() => this.fire("selection-edit")}>
                ${t("schedule.actions.edit_selected", { count })}
            </button>
        </div>`;
    }

    static override styles = [
        controls,
        barStyles,
        css`
            .selbar {
                gap: var(--vem-space-2);
                padding: var(--vem-space-2) var(--vem-space-3);
            }
            .selbar span {
                flex: 1;
                white-space: nowrap;
            }
        `,
    ];
}

defineOnce("voltems-draft-bar", VoltemsDraftBar);
defineOnce("voltems-selection-bar", VoltemsSelectionBar);
