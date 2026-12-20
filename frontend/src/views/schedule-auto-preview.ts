import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t, tOr, tp } from "../i18n/i18n";
import { type AutoPreview, hh, previewDiffs, settingText } from "../lib/auto-preview";
import { formatMoney } from "../lib/format";
import { type HourSoc, socByHour } from "../lib/schedule";
import { controls } from "../styles/controls";
import type { HourSetting, ScheduleView } from "../types/schedule";
import "./auto-preview-hours";

/**
 * Details of the AUTO preview in Manual (D-125), shown in a dialog from the draft estimate: the
 * gains, both mode strips, the hours where AUTO differs, and "Load into the draft" (17.11, with a
 * confirmation; fires `auto-load`). Information only until the draft is confirmed and sent.
 */
export class VoltemsScheduleAutoPreview extends LitElement {
    static override properties = {
        preview: { attribute: false },
        view: { attribute: false },
        locale: {},
        timeZone: { attribute: false },
        busy: { type: Boolean },
        confirming: { state: true },
    };

    declare preview: AutoPreview | undefined;
    declare view: ScheduleView | undefined;
    declare locale: string | undefined;
    declare timeZone: string | undefined;
    declare busy: boolean;
    declare confirming: boolean;

    constructor() {
        super();
        this.preview = undefined;
        this.view = undefined;
        this.locale = undefined;
        this.timeZone = undefined;
        this.busy = false;
        this.confirming = false;
    }

    private load(): void {
        this.confirming = false;
        this.dispatchEvent(new CustomEvent("auto-load", { bubbles: true, composed: true }));
    }

    override render() {
        const p = this.preview;
        const v = this.view;
        if (!v || !p || p.status === "auto") return nothing;
        return html`<p class="intro">${t("schedule.preview.intro")}</p>
            ${
                p.status === "error"
                    ? html`<p class="note warn">
                          ${t("schedule.preview.error", {
                              reason: tOr(
                                  `schedule.auto.error.${p.error}`,
                                  "schedule.auto.error.unknown",
                              ),
                          })}
                      </p>`
                    : html`${this.renderPlan(v, p)} ${this.renderLoad()}`
            }`;
    }

    private renderLoad() {
        if (!this.confirming) {
            return html`<div class="actions">
                <button
                    type="button"
                    class="btn primary"
                    ?disabled=${this.busy}
                    @click=${() => {
                        this.confirming = true;
                    }}
                >
                    ${t("schedule.preview.load")}
                </button>
            </div>`;
        }
        return html`<p class="note warn">${t("schedule.preview.load_confirm")}</p>
            <div class="actions">
                <button
                    type="button"
                    class="btn"
                    @click=${() => {
                        this.confirming = false;
                    }}
                >
                    ${t("schedule.preview.load_cancel")}
                </button>
                <button type="button" class="btn primary" ?disabled=${this.busy} @click=${this.load}>
                    ${t("schedule.preview.load_yes")}
                </button>
            </div>`;
    }

    private renderPlan(v: ScheduleView, p: AutoPreview) {
        const auto = p.schedule ?? [];
        const draftGain = v.estimate?.gain;
        const autoGain = p.estimate?.gain;
        const diff =
            draftGain !== undefined && autoGain !== undefined ? autoGain - draftGain : undefined;
        const diffs = previewDiffs(v.draft, auto);
        const draftSoc = socByHour(v.estimate, this.timeZone);
        const autoSoc = socByHour(p.estimate, this.timeZone);
        const l = this.locale;
        return html`<dl class="compare">
                <dt>
                    ${t("schedule.preview.auto_gain", {
                        strategy: p.strategy ? t(`settings.auto.strategy.${p.strategy}`) : "AUTO",
                    })}
                </dt>
                <dd>${autoGain === undefined ? "—" : formatMoney(autoGain, { locale: l, sign: "both" })}</dd>
                <dt>${t("schedule.preview.draft_gain")}</dt>
                <dd>${draftGain === undefined ? "—" : formatMoney(draftGain, { locale: l, sign: "both" })}</dd>
                <dt class="total">${t("schedule.preview.difference")}</dt>
                <dd class=${`total ${diff === undefined ? "" : diff > 0.005 ? "up" : diff < -0.005 ? "down" : ""}`}>
                    ${diff === undefined ? "—" : formatMoney(diff, { locale: l, sign: "both" })}
                </dd>
            </dl>
            <p class="hint">${t("schedule.preview.gain_hint")}</p>
            ${
                p.merges
                    ? html`<p class="note warn">
                          ${tp("schedule.preview.merged", p.merges, {
                              loss: formatMoney(p.merge_loss_pln ?? 0, { locale: l, sign: "abs" }),
                          })}
                      </p>`
                    : nothing
            }
            <div class="strips">
                <span class="label">${t("schedule.preview.draft")}</span>
                ${this.strip(v.draft)}
                <span class="label">${t("schedule.preview.auto", { count: p.range_count ?? "—" })}</span>
                ${this.strip(auto)}
            </div>
            ${
                diffs.length
                    ? html`<ul class="diffs">
                          ${diffs.map(
                              (d) => html`<li>
                                  <span class="when">${hh(d.from)}-${hh(d.to)}</span>
                                  <span class="pair">
                                      ${this.chip(d.draft, draftSoc.get(d.from), draftSoc.get(d.to - 1))} →
                                      ${this.chip(d.auto, autoSoc.get(d.from), autoSoc.get(d.to - 1))}
                                  </span>
                              </li>`,
                          )}
                      </ul>`
                    : html`<p class="muted">${t("schedule.preview.same")}</p>`
            }
            <voltems-auto-preview-hours
                .preview=${p}
                .draft=${v.draft}
                .timeZone=${this.timeZone}
            ></voltems-auto-preview-hours>`;
    }

    /** A slot chip with the SOC the estimate expects at the end ("→ ok. 92 %"). */
    private chip(h: HourSetting, first: HourSoc | undefined, soc: HourSoc | undefined) {
        return html`<span class="slot">
            <span class=${`mode-chip m-${h.mode}`}>${settingText(h, first?.start)}</span>
            ${soc ? html`<span class="end">${t("schedule.preview.reaches", { soc: Math.round(soc.end) })}</span>` : nothing}
        </span>`;
    }

    private strip(hours: readonly HourSetting[]) {
        return html`<div class="strip" aria-hidden="true">
            ${hours.map((h) => html`<span class=${`cell m-${h.mode}`}></span>`)}
        </div>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
            }
            p {
                margin: 0;
            }
            .intro,
            .hint {
                font-size: 13px;
                color: var(--vem-text-2);
            }
            .intro {
                margin-bottom: var(--vem-space-3);
            }
            .hint {
                margin: var(--vem-space-1) 0 var(--vem-space-3);
                font-size: 12px;
                color: var(--vem-text-3);
            }
            .muted {
                font-size: 13px;
                color: var(--vem-text-2);
            }
            .compare {
                display: grid;
                grid-template-columns: 1fr auto;
                gap: 4px var(--vem-space-3);
                margin: 0;
                font-size: 14px;
            }
            .compare dt {
                color: var(--vem-text-2);
            }
            .compare dd {
                margin: 0;
                text-align: right;
                font-weight: 600;
                font-variant-numeric: tabular-nums;
            }
            .compare .total {
                padding-top: 4px;
                border-top: 1px solid var(--vem-border);
                color: var(--vem-text);
                font-weight: 700;
            }
            .compare dd.up {
                color: var(--vem-grid-export);
            }
            .compare dd.down {
                color: var(--vem-grid-import);
            }
            .strips {
                display: grid;
                grid-template-columns: auto minmax(0, 1fr);
                align-items: center;
                gap: 6px var(--vem-space-3);
                margin-bottom: var(--vem-space-3);
            }
            .strips .label {
                font-size: 12px;
                color: var(--vem-text-2);
                white-space: nowrap;
            }
            .strip {
                display: grid;
                grid-template-columns: repeat(24, 1fr);
                height: 12px;
                gap: 1px;
            }
            .cell {
                background: color-mix(in srgb, var(--mode-color) 70%, transparent);
            }
            .cell:first-child {
                border-radius: 4px 0 0 4px;
            }
            .cell:last-child {
                border-radius: 0 4px 4px 0;
            }
            .diffs {
                list-style: none;
                margin: 0;
                padding: 0;
                display: grid;
                gap: 6px;
                font-size: 13px;
            }
            .diffs li {
                display: flex;
                flex-wrap: wrap;
                justify-content: space-between;
                align-items: center;
                gap: 4px var(--vem-space-2);
            }
            .when {
                font-variant-numeric: tabular-nums;
                color: var(--vem-text-2);
            }
            .pair {
                display: inline-flex;
                flex-wrap: wrap;
                align-items: center;
                justify-content: flex-end;
                gap: 4px 6px;
            }
            .slot {
                display: inline-flex;
                align-items: baseline;
                gap: 4px;
            }
            .end {
                font-size: 12px;
                color: var(--vem-text-2);
                white-space: nowrap;
            }
            .actions {
                display: flex;
                flex-wrap: wrap;
                justify-content: flex-end;
                gap: var(--vem-space-2);
                margin-top: var(--vem-space-4);
            }
        `,
    ];
}

defineOnce("voltems-schedule-auto-preview", VoltemsScheduleAutoPreview);
