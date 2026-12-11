import { mdiWeatherSunsetDown, mdiWeatherSunsetUp } from "@mdi/js";
import { css, html, LitElement, nothing, type TemplateResult } from "lit";
import "../components/voltems-icon";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { controls } from "../styles/controls";
import type { RhythmKind, RhythmView } from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import { settingsForm } from "./settings-form";

type Day = RhythmView["days"][number];

const WEEKS = ["previous", "current", "next"] as const;

/** Next state of a day on click: none -> morning -> evening -> none. */
export function nextRhythm(current: RhythmKind | null): RhythmKind | null {
    if (current === null) return "morning";
    if (current === "morning") return "evening";
    return null;
}

/** "25.11" from "2026-11-25". */
export function shortDate(iso: string): string {
    const [, month, day] = iso.split("-");
    return `${Number(day)}.${month}`;
}

/**
 * Day rhythm (D-134): the switch and three weeks of day labels (previous and next week dimmed).
 * Changes are sent at once (Store, no reload); a click cycles automat -> morning -> evening.
 */
export class VoltemsSettingsRhythm extends LitElement {
    static override properties = {
        hass: { attribute: false },
        view: { state: true },
        error: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare view: RhythmView | undefined;
    declare error: boolean;

    constructor() {
        super();
        this.error = false;
    }

    override connectedCallback(): void {
        super.connectedCallback();
        void this.send({ type: "voltems/rhythm/get" });
    }

    private async send(msg: { type: string; [key: string]: unknown }): Promise<void> {
        try {
            const view = await this.hass?.connection.sendMessagePromise<RhythmView>(msg);
            if (view) this.view = view;
            this.error = false;
        } catch (err) {
            console.error("[voltems] rhythm failed", err);
            this.error = true;
        }
    }

    private toggle(enabled: boolean): void {
        if (this.view) this.view = { ...this.view, enabled };
        void this.send({ type: "voltems/rhythm/set", enabled });
    }

    private cycle(day: Day): void {
        const rhythm = nextRhythm(day.rhythm);
        if (this.view) {
            // Optimistic: the reply replaces the view (or the error shows).
            const days = this.view.days.map((d) => (d.day === day.day ? { ...d, rhythm } : d));
            this.view = { ...this.view, days };
        }
        void this.send({ type: "voltems/rhythm/set", day: day.day, rhythm });
    }

    private weeks(view: RhythmView): Day[][] {
        return WEEKS.map((_, w) => view.days.slice(w * 7, w * 7 + 7));
    }

    private kind(rhythm: RhythmKind | null): string {
        return t(`settings.rhythm.kind.${rhythm ?? "none"}`);
    }

    private dayButton(day: Day, view: RhythmView, content: TemplateResult): TemplateResult {
        const isToday = day.day === view.today_date;
        // Today without a label: the recognized rhythm as a dashed outline.
        const guess =
            isToday && day.rhythm === null && view.today?.source === "recognized"
                ? `guess-${view.today.rhythm}`
                : "";
        const label = t("settings.rhythm.day_label", {
            date: shortDate(day.day),
            kind: this.kind(day.rhythm),
        });
        return html`<button
            type="button"
            class="day ${day.rhythm ?? "none"} ${isToday ? "today" : ""} ${guess}"
            title=${label}
            aria-label=${label}
            @click=${() => this.cycle(day)}
        >
            ${content}
        </button>`;
    }

    private icon(rhythm: RhythmKind | null): TemplateResult | typeof nothing {
        if (rhythm === null) return nothing;
        const path = rhythm === "morning" ? mdiWeatherSunsetUp : mdiWeatherSunsetDown;
        return html`<voltems-icon .path=${path}></voltems-icon>`;
    }

    /** A titled row per week; tinted tiles with weekday, date and a sunrise/sunset icon. */
    private renderWeeks(view: RhythmView): TemplateResult {
        return html`<div class="weeks">
            ${this.weeks(view).map(
                (days, w) =>
                    html`<div class="week ${WEEKS[w]}">
                        <div class="week-title">
                            ${t(`settings.rhythm.weeks.${WEEKS[w]}`)}
                            <span>${shortDate(days[0]?.day ?? "")} - ${shortDate(days[6]?.day ?? "")}</span>
                        </div>
                        <div class="grid">
                            ${days.map((day, d) =>
                                this.dayButton(
                                    day,
                                    view,
                                    html`<span class="wd">${t(`settings.rhythm.weekday.${d}`)}</span>
                                        <span class="num">${Number(day.day.slice(8))}</span>
                                        <span class="mark">${this.icon(day.rhythm)}</span>`,
                                ),
                            )}
                        </div>
                    </div>`,
            )}
        </div>`;
    }

    private renderStatus(view: RhythmView): TemplateResult {
        if (!view.ready) {
            return html`<p class="status">
                ${t("settings.rhythm.learning", {
                    morning: view.morning_days,
                    evening: view.evening_days,
                    needed: view.needed,
                })}
            </p>`;
        }
        const today = view.today;
        if (today === null) return html`<p class="status">${t("settings.rhythm.today_none")}</p>`;
        const kind = this.kind(today.rhythm).toLowerCase();
        const text =
            today.source === "manual"
                ? t("settings.rhythm.today_manual", { kind })
                : t("settings.rhythm.today_recognized", {
                      kind,
                      certainty: Math.round(100 * Math.max(today.morning, 1 - today.morning)),
                  });
        return html`<p class="status">${text}</p>`;
    }

    private renderLegend(): TemplateResult {
        return html`<ul class="legend">
            ${(["none", "morning", "evening"] as const).map(
                (k) => html`<li>
                    <span class="swatch ${k}"></span>
                    <span><strong>${t(`settings.rhythm.kind.${k}`)}.</strong> ${t(`settings.rhythm.legend.${k}`)}</span>
                </li>`,
            )}
        </ul>`;
    }

    override render() {
        const view = this.view;
        return html`<p class="intro">${t("settings.rhythm.intro")}</p>
            <label class="check">
                <input
                    type="checkbox"
                    .checked=${view?.enabled ?? false}
                    ?disabled=${!view}
                    @change=${(e: Event) => this.toggle((e.target as HTMLInputElement).checked)}
                />
                ${t("settings.rhythm.enabled")}
            </label>
            ${this.error ? html`<span class="error">${t("settings.rhythm.error")}</span>` : nothing}
            ${
                view?.enabled
                    ? html`${this.renderWeeks(view)}
                          ${this.renderStatus(view)} ${this.renderLegend()}
                          <p class="note">${t("settings.rhythm.note")}</p>`
                    : nothing
            }`;
    }

    static override styles = [
        controls,
        settingsForm,
        css`
            .check {
                display: flex;
                align-items: center;
                gap: var(--vem-space-2);
                margin: var(--vem-space-2) 0 var(--vem-space-3);
            }
            .check input {
                width: 18px;
                height: 18px;
                accent-color: var(--vem-accent);
            }
            .grid {
                display: grid;
                grid-template-columns: repeat(7, minmax(0, 1fr));
                gap: 6px;
            }
            .day {
                font: inherit;
                cursor: pointer;
                border: 1px solid var(--vem-border);
                background: var(--vem-surface-2);
                color: var(--vem-text);
                border-radius: var(--vem-radius-inner);
                padding: 0;
                transition:
                    background 0.15s,
                    border-color 0.15s;
            }
            .day.today {
                outline: 2px solid var(--vem-accent);
                outline-offset: 2px;
            }
            .previous,
            .next {
                opacity: 0.5;
            }

            .weeks .week {
                margin-bottom: var(--vem-space-3);
            }
            .weeks .week-title {
                font-size: 12px;
                color: var(--vem-text-2);
                margin-bottom: 4px;
            }
            .weeks .week-title span {
                color: var(--vem-text-3);
                margin-left: 4px;
            }
            .weeks .day {
                display: grid;
                justify-items: center;
                gap: 1px;
                padding: 6px 0 4px;
            }
            .weeks .wd {
                font-size: 11px;
                color: var(--vem-text-3);
            }
            .weeks .num {
                font-weight: 600;
                font-variant-numeric: tabular-nums;
            }
            .weeks .mark {
                height: 18px;
                --vem-icon-size: 18px;
            }
            .weeks .day.morning {
                background: color-mix(in srgb, var(--vem-rhythm-morning) 22%, var(--vem-surface-2));
                border-color: var(--vem-rhythm-morning);
                color: var(--vem-rhythm-morning);
            }
            .weeks .day.evening {
                background: color-mix(in srgb, var(--vem-rhythm-evening) 22%, var(--vem-surface-2));
                border-color: var(--vem-rhythm-evening);
                color: var(--vem-rhythm-evening);
            }
            .weeks .day.guess-morning {
                border: 2px dashed var(--vem-rhythm-morning);
            }
            .weeks .day.guess-evening {
                border: 2px dashed var(--vem-rhythm-evening);
            }
            .weeks .day.morning .num,
            .weeks .day.evening .num {
                color: var(--vem-text);
            }

            .status {
                margin: var(--vem-space-2) 0;
                font-size: 13px;
                font-weight: 600;
            }
            .legend {
                list-style: none;
                margin: var(--vem-space-2) 0;
                padding: 0;
                display: grid;
                gap: 6px;
                font-size: 12px;
                color: var(--vem-text-2);
            }
            .legend li {
                display: flex;
                gap: var(--vem-space-2);
                align-items: flex-start;
            }
            .swatch {
                flex: none;
                width: 14px;
                height: 14px;
                margin-top: 1px;
                border-radius: 4px;
                border: 1px solid var(--vem-border);
                background: var(--vem-surface-2);
            }
            .swatch.morning {
                background: var(--vem-rhythm-morning);
            }
            .swatch.evening {
                background: var(--vem-rhythm-evening);
            }
            .note {
                margin: var(--vem-space-2) 0 0;
                font-size: 12px;
                color: var(--vem-text-3);
            }
        `,
    ];
}

defineOnce("voltems-settings-rhythm", VoltemsSettingsRhythm);
