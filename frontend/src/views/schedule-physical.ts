import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-tou-table";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { dateFormat } from "../lib/format";
import { controls } from "../styles/controls";
import type { AuditEventPayload, Slot, TouResponse } from "../types/schedule";
import { controlText } from "./schedule-instruction";

function timeText(iso: string | undefined, timeZone: string | undefined): string {
    if (!iso) return "";
    return dateFormat({
        timeZone,
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
    }).format(new Date(iso));
}

/** Field name of a change ("prog3_time" -> "Prog 3: start", "work_mode" -> "Tryb pracy"). */
function fieldText(name: string): string {
    const match = /^prog(\d)_(time|capacity|power|charge)$/.exec(name);
    if (match) {
        const part = {
            time: "start",
            capacity: "soc",
            power: "power",
            charge: "charge",
        }[match[2] as "time"];
        return `${t("schedule.instruction.program")} ${match[1]}: ${t(`schedule.instruction.${part}`)}`;
    }
    return t(`schedule.control.${name}`);
}

/**
 * Physical ToU (read only): read vs expected per program, global settings, and external change
 * episodes (e.g. another controller's writes, D-066).
 */
export class VoltemsSchedulePhysical extends LitElement {
    static override properties = {
        tou: { attribute: false },
        expected: { attribute: false },
        locale: {},
        timeZone: {},
    };

    declare tou: TouResponse | undefined;
    declare expected: Slot[] | null;
    declare locale: string | undefined;
    declare timeZone: string | undefined;

    constructor() {
        super();
        this.tou = undefined;
        this.expected = null;
        this.locale = undefined;
        this.timeZone = undefined;
    }

    private renderProgram(tou: TouResponse) {
        return html`<voltems-card heading=${t("schedule.physical.title")}>
            <span slot="action" class="sync s-${tou.status}">${t(`schedule.sync.${tou.status}`)}</span>
            ${
                tou.status === "unreadable"
                    ? html`<p class="note error">
                          ${t("schedule.physical.unreadable", { fields: tou.unreadable_fields.join(", ") })}
                      </p>`
                    : nothing
            }
            ${
                tou.status === "no_expected"
                    ? html`<p class="note">${t("schedule.physical.no_expected_hint")}</p>`
                    : nothing
            }
            <voltems-tou-table
                .slots=${tou.actual}
                .other=${this.expected}
                otherLabel=${t("schedule.tou.expected")}
            ></voltems-tou-table>
        </voltems-card>`;
    }

    private renderControls(tou: TouResponse) {
        return html`<voltems-card heading=${t("schedule.physical.controls")}>
            <dl>
                ${Object.entries(tou.controls).map(
                    ([name, value]) => html`<div>
                        <dt>${t(`schedule.control.${name}`)}</dt>
                        <dd>${controlText(name, value, this.locale)}</dd>
                    </div>`,
                )}
            </dl>
        </voltems-card>`;
    }

    private renderEpisode(details: AuditEventPayload["details"], open = false) {
        const changes = Object.entries(details.changes ?? {});
        return html`<li>
            <div class="when">
                ${timeText(details.start, this.timeZone)}${
                    details.end && details.end !== details.start
                        ? ` - ${timeText(details.end, this.timeZone)}`
                        : ""
                }
                ${open ? html`<span class="open">${t("schedule.physical.episode_open")}</span>` : nothing}
                <span class="muted">${t("schedule.physical.transitions", { count: details.transitions ?? 0 })}</span>
            </div>
            <ul>
                ${changes.map(
                    ([name, change]) => html`<li>
                        ${t("schedule.physical.field_change", {
                            field: fieldText(name),
                            before: controlText(name, change.before, this.locale),
                            after: controlText(name, change.after, this.locale),
                        })}${change.transitions > 1 ? ` (×${change.transitions})` : ""}
                    </li>`,
                )}
            </ul>
        </li>`;
    }

    private renderEpisodes(tou: TouResponse) {
        const none = tou.episodes.length === 0 && !tou.open_episode;
        return html`<voltems-card class="episodes-card" fill heading=${t("schedule.physical.episodes")}>
            <p class="muted small">${t("schedule.physical.episodes_hint")}</p>
            <div class="fill-body">
                ${
                    none
                        ? html`<p class="muted">${t("schedule.physical.episodes_none")}</p>`
                        : html`<ul class="episodes">
                              ${tou.open_episode ? this.renderEpisode(tou.open_episode, true) : nothing}
                              ${tou.episodes.map((e) => this.renderEpisode(e.details))}
                          </ul>`
                }
            </div>
        </voltems-card>`;
    }

    override render() {
        const tou = this.tou;
        if (!tou) return html`<p class="muted">${t("schedule.loading")}</p>`;
        return html`<div class="stack">
            ${this.renderProgram(tou)}
            <div class="pair">${this.renderControls(tou)} ${this.renderEpisodes(tou)}</div>
        </div>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .stack {
                display: grid;
                grid-template-columns: minmax(0, 1fr);
                gap: var(--vem-space-3);
            }
            .small {
                font-size: 13px;
            }
            /* Settings and external changes side by side from 870 px (17.11). The changes keep
               no height of their own (size containment), so the row is as tall as the settings
               and the list scrolls inside; on a phone the list has a fixed maximum instead. */
            .pair {
                display: grid;
                grid-template-columns: minmax(0, 1fr);
                gap: var(--vem-space-3);
            }
            .episodes-card > p {
                margin-top: 0;
            }
            .episodes-card .fill-body {
                max-height: 320px;
            }
            @media (min-width: 870px) {
                .pair {
                    grid-template-columns: repeat(2, minmax(0, 1fr));
                }
                .episodes-card {
                    contain: size;
                }
                .episodes-card .fill-body {
                    max-height: none;
                }
            }
            .muted {
                color: var(--vem-text-2);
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
            dl {
                margin: 0;
            }
            dl div {
                display: flex;
                justify-content: space-between;
                gap: var(--vem-space-3);
                padding: 6px 0;
                border-top: 1px solid var(--vem-border);
            }
            dl div:first-child {
                border-top: 0;
            }
            dt {
                color: var(--vem-text-2);
            }
            dd {
                margin: 0;
                text-align: right;
            }
            ul.episodes {
                list-style: none;
                margin: 0;
                padding: 0;
            }
            ul.episodes > li {
                padding: var(--vem-space-2) 0;
                border-top: 1px solid var(--vem-border);
            }
            .when {
                display: flex;
                flex-wrap: wrap;
                gap: var(--vem-space-2);
                font-variant-numeric: tabular-nums;
            }
            .open {
                color: var(--vem-accent);
            }
            ul.episodes ul {
                margin: 4px 0 0;
                padding-left: 18px;
                font-size: 13px;
                color: var(--vem-text-2);
            }
        `,
    ];
}

defineOnce("voltems-schedule-physical", VoltemsSchedulePhysical);
