import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { dateFormat } from "../lib/format";
import type { HomeAssistant } from "../types/hass";
import type { ChecklistItem, ControlChecklist } from "../types/schedule";

const REFRESH_MS = 30_000;
/** Detail line under an item (why it is red, or what was found). */
export function checklistDetail(item: ChecklistItem, timeZone: string | undefined): string | null {
    const p = item.params;
    switch (item.key) {
        case "writes_unlocked":
            return item.ok ? null : t("control.checklist.detail.locked");
        case "quiet":
            if (item.ok) return null;
            return p.in_progress
                ? t("control.checklist.detail.quiet_in_progress")
                : t("control.checklist.detail.quiet_left", { min: Number(p.remaining_min ?? 0) });
        case "recent_snapshot": {
            if (!p.created) return t("control.checklist.detail.snapshot_none");
            const time = dateFormat({
                day: "numeric",
                month: "numeric",
                hour: "2-digit",
                minute: "2-digit",
                timeZone,
            }).format(new Date(String(p.created)));
            return t(
                item.ok
                    ? "control.checklist.detail.snapshot_at"
                    : "control.checklist.detail.snapshot_old",
                { time },
            );
        }
        default:
            return null;
    }
}

/**
 * Checklist before switching control on (D-105), grouped with progress (V2, chosen 10.11). The items come from the backend, which
 * also uses them to refuse switching on, so the card and the HA switch cannot disagree.
 * Automatic items refresh every 30 s; the manual ones are confirmed here for the day.
 * Fires `checklist` with `{ ready, unlocked }` after every load.
 */
export class VoltemsControlChecklist extends LitElement {
    static override properties = {
        hass: { attribute: false },
        timeZone: { type: String },
        checklist: { state: true },
        busy: { state: true },
        failed: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare timeZone: string | undefined;
    declare checklist: ControlChecklist | undefined;
    declare busy: boolean;
    declare failed: boolean;
    private timer: ReturnType<typeof setInterval> | undefined;

    constructor() {
        super();
        this.hass = undefined;
        this.timeZone = undefined;
        this.checklist = undefined;
        this.busy = false;
        this.failed = false;
    }

    override connectedCallback(): void {
        super.connectedCallback();
        this.timer = setInterval(() => void this.load(), REFRESH_MS);
    }

    override disconnectedCallback(): void {
        super.disconnectedCallback();
        clearInterval(this.timer);
        this.timer = undefined;
    }

    protected override updated(): void {
        if (this.hass && this.checklist === undefined && !this.busy && !this.failed) {
            void this.load();
        }
    }

    /** Reload now (e.g. after a copy of the inverter settings was saved). */
    async load(): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        this.busy = true;
        try {
            this.checklist = await hass.connection.sendMessagePromise<ControlChecklist>({
                type: "voltems/control/checklist",
            });
            this.failed = false;
            this.dispatchEvent(
                new CustomEvent("checklist", {
                    detail: {
                        ready: this.checklist.blocked.length === 0,
                        unlocked: this.checklist.unlocked,
                    },
                    bubbles: true,
                    composed: true,
                }),
            );
        } catch (err) {
            console.error("[voltems] checklist failed", err);
            this.failed = true;
        } finally {
            this.busy = false;
        }
    }

    private async confirm(item: ChecklistItem, confirmed: boolean): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        try {
            await hass.connection.sendMessagePromise({
                type: "voltems/control/confirm",
                item: item.key,
                confirmed,
            });
        } catch (err) {
            console.error("[voltems] confirm failed", err);
        }
        await this.load();
    }

    private renderMark(item: ChecklistItem) {
        const kind = item.info ? "info" : item.ok ? "ok" : "bad";
        const symbol = item.info ? "i" : item.ok ? "✓" : "✕";
        return html`<span class="mark ${kind}" aria-label=${t(`control.checklist.mark.${kind}`)}
            >${symbol}</span
        >`;
    }

    private renderItem(item: ChecklistItem) {
        const label = t(`control.checklist.item.${item.key}`, {
            writes: Number(item.params.writes ?? 0),
            quiet: Number(item.params.quiet_min ?? 15),
        });
        const detail = checklistDetail(item, this.timeZone);
        if (item.manual) {
            return html`<li class="manual">
                <label>
                    <input
                        type="checkbox"
                        .checked=${item.ok}
                        @change=${(e: Event) =>
                            void this.confirm(item, (e.target as HTMLInputElement).checked)}
                    />
                    <span>${label}</span>
                </label>
            </li>`;
        }
        return html`<li class=${item.ok || item.info ? "" : "red"}>
            ${this.renderMark(item)}
            <span class="text"
                >${label}${detail ? html`<span class="detail">${detail}</span>` : nothing}</span
            >
        </li>`;
    }

    private renderItems(items: ChecklistItem[]) {
        const auto = items.filter((i) => !i.manual);
        const manual = items.filter((i) => i.manual);
        const checks = items.filter((i) => !i.info);
        const done = checks.filter((i) => i.ok).length;
        return html`<div class="progress" role="status">
                <span>${t("control.checklist.progress", { done, total: checks.length })}</span>
                <span class="bar"><span style="width:${(100 * done) / checks.length}%"></span></span>
            </div>
            <h4>${t("control.checklist.group_auto")}</h4>
            <ul>
                ${auto.map((i) => this.renderItem(i))}
            </ul>
            <h4>${t("control.checklist.group_manual")}</h4>
            <ul>
                ${manual.map((i) => this.renderItem(i))}
            </ul>
            <p class="hint">${t("control.checklist.manual_hint")}</p>`;
    }

    override render() {
        const c = this.checklist;
        return html`<h3>${t("control.checklist.title")}</h3>
            ${
                this.failed
                    ? html`<p class="error" role="alert">${t("schedule.error")}</p>`
                    : !c
                      ? html`<p class="hint">${t("schedule.loading")}</p>`
                      : this.renderItems(c.items)
            }
            ${c && c.blocked.length === 0 ? html`<p class="ready">${t("control.checklist.ready")}</p>` : nothing}`;
    }

    static override styles = css`
        :host {
            display: block;
            font-size: 13px;
        }
        h3 {
            margin: var(--vem-space-3) 0 var(--vem-space-2);
            font-size: 14px;
            font-weight: 600;
        }
        h4 {
            margin: var(--vem-space-3) 0 var(--vem-space-1);
            font-size: 12px;
            font-weight: 600;
            color: var(--vem-text-2);
            text-transform: uppercase;
            letter-spacing: 0.04em;
        }
        ul {
            list-style: none;
            margin: 0;
            padding: 0;
            display: grid;
            gap: var(--vem-space-2);
        }
        li {
            display: flex;
            gap: var(--vem-space-2);
            align-items: flex-start;
        }
        li.manual label {
            display: flex;
            gap: var(--vem-space-2);
            align-items: flex-start;
            cursor: pointer;
        }
        li.manual input {
            margin: 1px 0 0;
            width: 18px;
            height: 18px;
            accent-color: var(--vem-accent);
        }
        .mark {
            flex: none;
            display: inline-grid;
            place-items: center;
            width: 18px;
            height: 18px;
            border-radius: 50%;
            font-size: 11px;
            font-weight: 700;
            color: var(--vem-bg);
        }
        .mark.ok {
            background: var(--vem-accent);
        }
        .mark.bad {
            background: var(--vem-warning);
        }
        .mark.info {
            background: var(--vem-surface-3);
            color: var(--vem-text-2);
            font-style: italic;
        }
        .text {
            display: grid;
            gap: 1px;
        }
        .detail {
            font-size: 12px;
            color: var(--vem-text-2);
        }
        li.red .detail {
            color: var(--vem-warning);
        }
        .hint {
            margin: var(--vem-space-2) 0 0;
            font-size: 12px;
            color: var(--vem-text-2);
        }
        .ready {
            margin: var(--vem-space-2) 0 0;
            color: var(--vem-accent);
        }
        .error {
            color: var(--vem-warning);
        }
        .progress {
            display: grid;
            gap: var(--vem-space-1);
        }
        .bar {
            display: block;
            height: 6px;
            border-radius: 999px;
            background: var(--vem-surface-3);
            overflow: hidden;
        }
        .bar span {
            display: block;
            height: 100%;
            background: var(--vem-accent);
        }
    `;
}

defineOnce("voltems-control-checklist", VoltemsControlChecklist);
