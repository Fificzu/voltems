import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-tou-table";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatPower } from "../lib/format";
import { controls } from "../styles/controls";
import type { ControlValue, Instruction, ScheduleView } from "../types/schedule";

/** Language-neutral control value -> text ("Zero Export to Load", "Wł.", "7,5 kW", "100 A"). */
export function controlText(
    name: string,
    value: ControlValue | null | undefined,
    locale: string | undefined,
): string {
    if (value === null || value === undefined) return t("schedule.value.none");
    if (typeof value === "boolean") return t(value ? "schedule.value.on" : "schedule.value.off");
    if (name === "work_mode") return t(`schedule.work_mode.${value}`);
    if (typeof value === "number") {
        if (name === "export_limit_power") return formatPower(value, locale);
        const n = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(value);
        return name.endsWith("_current") ? `${n} A` : n;
    }
    return String(value);
}

function priceText(value: number | null, locale: string | undefined): string {
    if (value == null) return "—";
    return `${new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value)} zł`;
}

/**
 * Manual instruction (E4a, D-058): the 6 ToU programs to click in, global parameters to set
 * once, and changes at hours. Fires `mark-applied` from the "Ustawiłem ręcznie" button.
 */
export class VoltemsScheduleInstruction extends LitElement {
    static override properties = {
        view: { attribute: false },
        locale: {},
        busy: { type: Boolean },
        controlOn: { type: Boolean },
    };

    declare view: ScheduleView | undefined;
    declare locale: string | undefined;
    declare busy: boolean;
    /** VoltEMS controls the inverter: it makes the hourly changes itself (D-108). */
    declare controlOn: boolean;

    constructor() {
        super();
        this.view = undefined;
        this.locale = undefined;
        this.busy = false;
        this.controlOn = false;
    }

    private renderSlots(view: ScheduleView, instruction: Instruction) {
        const slots = instruction.slots.map(({ changed: _changed, ...slot }) => slot);
        return html`<voltems-tou-table
            .slots=${slots}
            .other=${view.physical}
            otherLabel=${t("schedule.tou.was")}
        ></voltems-tou-table>`;
    }

    private renderSetOnce(instruction: Instruction) {
        const differences = instruction.control_differences;
        const constant = Object.entries(instruction.runtime.constant);
        if (constant.length === 0) return nothing;
        return html`<section>
            <h3>${t("schedule.instruction.set_once")}</h3>
            <dl>
                ${constant.map(([name, value]) => {
                    const diff = differences[name];
                    return html`<div class=${diff ? "changed" : ""}>
                        <dt>${t(`schedule.control.${name}`)}</dt>
                        <dd>
                            ${controlText(name, value, this.locale)}
                            ${
                                diff
                                    ? html`<span class="was">${t("schedule.instruction.differs", {
                                          value: controlText(name, diff.actual, this.locale),
                                      })}</span>`
                                    : nothing
                            }
                        </dd>
                    </div>`;
                })}
            </dl>
        </section>`;
    }

    private renderChanges(instruction: Instruction) {
        const runtime = instruction.runtime;
        const initial = Object.entries(runtime.initial);
        const blocked = instruction.hours
            .map((h, hour) => ({ ...h, hour }))
            .filter((h) => h.sell_blocked && !h.price_unknown);
        const unknown = instruction.hours
            .map((h, hour) => ({ ...h, hour }))
            .filter((h) => h.price_unknown)
            .map((h) => `${h.hour}:00`);
        return html`<section>
            <h3>${t("schedule.instruction.changes")}</h3>
            ${
                runtime.changes.length === 0
                    ? html`<p class="muted">${t("schedule.instruction.changes_none")}</p>`
                    : html`${
                          this.controlOn
                              ? html`<p class="note">${t("schedule.instruction.changes_note_control")}</p>`
                              : html`<p class="note warn">${t("schedule.instruction.changes_note")}</p>`
                      }
                          ${
                              initial.length
                                  ? html`<p class="small">
                                        <strong>${t("schedule.instruction.initial")}:</strong>
                                        ${initial
                                            .map(
                                                ([n, v]) =>
                                                    `${t(`schedule.control.${n}`)} ${controlText(n, v, this.locale)}`,
                                            )
                                            .join(" · ")}
                                    </p>`
                                  : nothing
                          }
                          <ul>
                              ${runtime.changes.map(
                                  (change) => html`<li>
                                      <strong>${t("schedule.instruction.at_hour", { hour: change.hour })}</strong>
                                      ${Object.entries(change.set)
                                          .map(
                                              ([n, v]) =>
                                                  `${t(`schedule.control.${n}`)} → ${controlText(n, v, this.locale)}`,
                                          )
                                          .join(", ")}
                                  </li>`,
                              )}
                          </ul>`
            }
            ${
                runtime.sell_stops.length || blocked.length || unknown.length
                    ? html`<ul class="small">
                          ${runtime.sell_stops.map(
                              (s) =>
                                  html`<li>${t("schedule.instruction.sell_stop", { hour: s.hour, soc: s.soc })}</li>`,
                          )}
                          ${blocked.map(
                              (h) => html`<li>
                                  ${t("schedule.instruction.price_blocked", {
                                      hour: h.hour,
                                      price: priceText(h.sell_price, this.locale),
                                  })}
                              </li>`,
                          )}
                          ${
                              unknown.length
                                  ? html`<li>${t("schedule.instruction.price_unknown", { hours: unknown.join(", ") })}</li>`
                                  : nothing
                          }
                      </ul>`
                    : nothing
            }
            ${
                runtime.price_based_hours.length
                    ? html`<p class="muted small">${t("schedule.instruction.prices_note")}</p>`
                    : nothing
            }
        </section>`;
    }

    override render() {
        const view = this.view;
        const instruction = view?.instruction;
        if (!view || !instruction) {
            return html`<p class="note error">${t("schedule.instruction.invalid")}</p>`;
        }
        return html`<p class="note">${t("schedule.dry_run")}</p>
            <p class="small">${t("schedule.instruction.intro")}</p>
            <section>
            <h3 class="desk-only">${t("control.preview.tou")}</h3>
            ${this.renderSlots(view, instruction)}
            <p class="muted small">
                ${
                    instruction.tou_writes === 0
                        ? t("schedule.summary.writes_none")
                        : instruction.tou_writes == null
                          ? nothing
                          : t("schedule.summary.writes", { count: instruction.tou_writes })
                }
            </p>
            </section>
            ${this.renderSetOnce(instruction)} ${this.renderChanges(instruction)}
            ${
                this.controlOn
                    ? nothing
                    : html`<div class="footer">
                          <p class="muted small">${t("schedule.instruction.mark_applied_hint")}</p>
                          <button
                              type="button"
                              class="btn primary"
                              ?disabled=${this.busy}
                              @click=${() =>
                                  this.dispatchEvent(
                                      new CustomEvent("mark-applied", {
                                          bubbles: true,
                                          composed: true,
                                      }),
                                  )}
                          >
                              ${t("schedule.instruction.mark_applied")}
                          </button>
                      </div>`
            }`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            h3 {
                margin: var(--vem-space-4) 0 var(--vem-space-2);
                font-size: 14px;
                font-weight: 600;
            }
            .small {
                font-size: 13px;
            }
            .muted {
                color: var(--vem-text-2);
            }
            dl .changed dd {
                color: var(--vem-warning);
                font-weight: 600;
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
            dt {
                color: var(--vem-text-2);
            }
            dd {
                margin: 0;
                text-align: right;
            }
            .was {
                display: block;
                font-size: 12px;
                font-weight: 400;
                color: var(--vem-text-3);
            }
            ul {
                margin: var(--vem-space-2) 0;
                padding-left: 18px;
                line-height: 1.6;
            }
            .footer {
                display: grid;
                gap: var(--vem-space-2);
                margin-top: var(--vem-space-4);
            }
            .desk-only {
                display: none;
            }
            /* Wide screen: each part is its own block, buttons keep their natural width. */
            @media (min-width: 870px) {
                section {
                    margin-top: var(--vem-space-3);
                    padding: var(--vem-space-3) var(--vem-space-4);
                    border-radius: var(--vem-radius-inner);
                    background: var(--vem-surface-2);
                    border: 1px solid var(--vem-border);
                }
                section h3 {
                    margin-top: 0;
                }
                section > :last-child {
                    margin-bottom: 0;
                }
                .desk-only {
                    display: block;
                }
                .footer {
                    display: flex;
                    align-items: center;
                    justify-content: space-between;
                    gap: var(--vem-space-3);
                }
                .footer .btn {
                    white-space: nowrap;
                }
            }
        `,
    ];
}

defineOnce("voltems-schedule-instruction", VoltemsScheduleInstruction);
