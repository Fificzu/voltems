import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-overlay";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { blockerText, reasonText } from "../lib/control-text";
import { controls } from "../styles/controls";
import type { HomeAssistant } from "../types/hass";
import type { ProbeField, ProbePreview, ProbeResult } from "../types/schedule";

type ProbeValue = number | string | boolean;

const SLOT_FIELD = /^prog(\d)_(time|capacity|power|charge)$/;

/** Readable name of an inverter field ("Program 2: SOC", "Limit eksportu"). */
export function probeFieldLabel(field: string): string {
    const slot = SLOT_FIELD.exec(field);
    if (slot) {
        return t("control.probe.slot_field", {
            n: Number(slot[1]),
            part: t(`control.probe.part.${slot[2]}`),
        });
    }
    const key = `schedule.control.${field}`;
    const text = t(key);
    return text === key ? field : text;
}

/** Outcome of a test write in words. */
export function probeResultText(r: ProbeResult): string {
    if (r.status === "blocked") {
        return t("control.probe.result.blocked", {
            reasons: (r.blocked ?? []).map(blockerText).join(" "),
        });
    }
    if (r.status === "error") {
        return t("control.probe.result.error", { error: t(`control.probe.error.${r.error}`) });
    }
    return t(`control.probe.result.${r.status}`, {
        field: probeFieldLabel(r.field ?? ""),
        value: String(r.after ?? ""),
        before: String(r.before ?? ""),
        reason: reasonText(r.reason),
    });
}

/** "HH:MM" a quarter of an hour after a time entity's "HH:MM:SS" (never the same value). */
export function nextQuarter(state: string | null): string {
    const [h, m] = (state ?? "00:00").split(":").map(Number);
    const minutes = ((((h || 0) * 60 + (m || 0) + 15) % 1440) + 1440) % 1440;
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${pad(Math.floor(minutes / 60))}:${pad(minutes % 60)}`;
}

/** What an experimental preset still needs before sends (D-158); empty when nothing. */
export function verificationText(v: ProbePreview["verification"]): string {
    if (!v?.experimental) return "";
    if (!v.missing.length) return t("control.probe.verify.done");
    return t("control.probe.verify.missing", {
        domains: v.missing.map((d) => t(`control.probe.verify.domain.${d}`)).join(", "),
    });
}

function initialValue(f: ProbeField): ProbeValue {
    if (f.domain === "switch") return f.state !== "on";
    if (f.domain === "select") return f.options?.find((o) => o !== f.state) ?? f.state ?? "";
    if (f.domain === "time") return nextQuarter(f.state);
    // A value next to the current one (5 steps up, or down at the top): never the same.
    const now = Number(f.state ?? f.min ?? 0);
    const step = (f.step ?? 1) * 5;
    const up = now + step;
    return f.max === undefined || up <= f.max ? up : Math.max(f.min ?? now - step, now - step);
}

/**
 * Test write of one field (D-106): pick a field and a value, see the exact write and restore
 * service calls, confirm. VoltEMS writes through the guard, waits for the readback and
 * restores the previous value at once or after an observation time. Works only with control
 * on; before E4b the preview and the reasons why it is blocked are shown.
 */
export class VoltemsControlProbe extends LitElement {
    static override properties = {
        hass: { attribute: false },
        timeZone: { type: String },
        open: { state: true },
        listing: { state: true },
        field: { state: true },
        value: { state: true },
        hold: { state: true },
        preview: { state: true },
        result: { state: true },
        running: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare timeZone: string | undefined;
    declare open: boolean;
    declare listing: ProbePreview | undefined;
    declare field: string;
    declare value: ProbeValue;
    declare hold: number;
    declare preview: ProbePreview | undefined;
    declare result: ProbeResult | undefined;
    declare running: boolean;
    private seq = 0;

    constructor() {
        super();
        this.hass = undefined;
        this.timeZone = undefined;
        this.open = false;
        this.listing = undefined;
        this.field = "";
        this.value = 0;
        this.hold = 0;
        this.preview = undefined;
        this.result = undefined;
        this.running = false;
    }

    private async ask<T>(msg: { type: string; [k: string]: unknown }): Promise<T | undefined> {
        const hass = this.hass;
        if (!hass) return undefined;
        try {
            return await hass.connection.sendMessagePromise<T>(msg);
        } catch (err) {
            console.error("[voltems] probe command failed", msg.type, err);
            return undefined;
        }
    }

    private get current(): ProbeField | undefined {
        return this.listing?.fields.find((f) => f.field === this.field);
    }

    private async start(): Promise<void> {
        this.open = true;
        this.result = undefined;
        this.listing = await this.ask<ProbePreview>({ type: "voltems/control/probe_preview" });
        const first = this.listing?.fields.find((f) => f.field === "prog1_capacity");
        const pick = first ?? this.listing?.fields[0];
        if (pick && !this.field) this.choose(pick.field);
        else await this.refresh();
    }

    private choose(field: string): void {
        this.field = field;
        const f = this.current;
        if (f) this.value = initialValue(f);
        void this.refresh();
    }

    private async refresh(): Promise<void> {
        if (!this.field) return;
        const seq = ++this.seq;
        const preview = await this.ask<ProbePreview>({
            type: "voltems/control/probe_preview",
            field: this.field,
            value: this.value,
            hold_min: this.hold,
        });
        if (seq === this.seq) this.preview = preview;
    }

    private async run(): Promise<void> {
        this.running = true;
        this.result = await this.ask<ProbeResult>({
            type: "voltems/control/probe",
            field: this.field,
            value: this.value,
            hold_min: this.hold,
        });
        this.running = false;
        this.listing = await this.ask<ProbePreview>({ type: "voltems/control/probe_preview" });
        await this.refresh();
    }

    private async release(): Promise<void> {
        this.running = true;
        const done = await this.ask<{ result: ProbeResult | null }>({
            type: "voltems/control/probe_release",
        });
        this.result = done?.result ?? undefined;
        this.running = false;
        this.listing = await this.ask<ProbePreview>({ type: "voltems/control/probe_preview" });
        await this.refresh();
    }

    private renderValue(f: ProbeField) {
        if (f.domain === "switch") {
            return html`<div class="switch" role="radiogroup">
                ${[true, false].map(
                    (on) => html`<label>
                        <input
                            type="radio"
                            name="probe-switch"
                            .checked=${this.value === on}
                            @change=${() => {
                                this.value = on;
                                void this.refresh();
                            }}
                        />
                        ${t(on ? "control.probe.on" : "control.probe.off")}
                    </label>`,
                )}
            </div>`;
        }
        if (f.domain === "select") {
            return html`<select
                class="input"
                .value=${String(this.value)}
                @change=${(e: Event) => {
                    this.value = (e.target as HTMLSelectElement).value;
                    void this.refresh();
                }}
            >
                ${(f.options ?? []).map(
                    (o) => html`<option value=${o} ?selected=${o === this.value}>${o}</option>`,
                )}
            </select>`;
        }
        if (f.domain === "time") {
            return html`<input
                class="input"
                type="time"
                step="60"
                .value=${String(this.value)}
                @change=${(e: Event) => {
                    this.value = (e.target as HTMLInputElement).value;
                    void this.refresh();
                }}
            />`;
        }
        return html`<input
            class="input"
            type="number"
            inputmode="decimal"
            min=${f.min ?? nothing}
            max=${f.max ?? nothing}
            step=${f.step ?? nothing}
            .value=${String(this.value)}
            @change=${(e: Event) => {
                this.value = Number((e.target as HTMLInputElement).value);
                void this.refresh();
            }}
        />`;
    }

    private renderCalls(p: ProbePreview) {
        if (p.error) {
            return html`<p class="note warn">${t(`control.probe.error.${p.error}`)}</p>`;
        }
        return html`<ol class="calls">
            ${p.calls.map(
                (c) => html`<li>
                    <span class="order">${c.order}</span>
                    <div>
                        <strong>${t(`control.probe.role.${c.role}`, { value: c.value })}</strong>
                        <code>${c.service} ${JSON.stringify(c.data)}</code>
                    </div>
                </li>`,
            )}
        </ol>`;
    }

    private renderHolding(held: NonNullable<ProbePreview["holding"]>) {
        return html`<div class="note holding" role="status">
            <p>
                ${t("control.probe.holding", {
                    field: probeFieldLabel(held.field),
                    value: String(held.after),
                    before: String(held.before),
                    min: held.hold_min,
                })}
            </p>
            <button type="button" class="btn primary" ?disabled=${this.running} @click=${() => void this.release()}>
                ${t("control.probe.release")}
            </button>
        </div>`;
    }

    private renderForm(l: ProbePreview) {
        const f = this.current;
        const p = this.preview;
        const blocked = p?.blocked ?? l.blocked;
        const verify = verificationText(l.verification);
        return html`${verify ? html`<p class="note">${verify}</p>` : nothing}
            <label class="row">
                <span>${t("control.probe.field")}</span>
                <select
                    class="input"
                    .value=${this.field}
                    @change=${(e: Event) => this.choose((e.target as HTMLSelectElement).value)}
                >
                    ${l.fields.map(
                        (o) => html`<option value=${o.field} ?selected=${o.field === this.field}>
                            ${probeFieldLabel(o.field)}
                        </option>`,
                    )}
                </select>
            </label>
            ${
                f
                    ? html`<p class="small muted">
                              ${t("control.probe.now", { entity: f.entity_id, state: f.state ?? "—" })}
                          </p>
                          <label class="row"><span>${t("control.probe.value")}</span>${this.renderValue(f)}</label>`
                    : nothing
            }
            <label class="row">
                <span>${t("control.probe.restore")}</span>
                <select
                    class="input"
                    .value=${String(this.hold)}
                    @change=${(e: Event) => {
                        this.hold = Number((e.target as HTMLSelectElement).value);
                        void this.refresh();
                    }}
                >
                    ${l.holds.map(
                        (h) => html`<option value=${h} ?selected=${h === this.hold}>
                            ${h === 0 ? t("control.probe.at_once") : t("control.probe.after", { min: h })}
                        </option>`,
                    )}
                </select>
            </label>
            ${p ? this.renderCalls(p) : nothing}
            ${
                blocked.length
                    ? html`<ul class="blocked">
                          ${blocked.map((b) => html`<li>${blockerText(b)}</li>`)}
                      </ul>`
                    : nothing
            }
            ${this.running ? html`<p class="note muted" role="status">${t("control.probe.progress")}</p>` : nothing}
            <div class="actions end">
                <button type="button" class="btn" @click=${() => {
                    this.open = false;
                }}>
                    ${t("settings.cancel")}
                </button>
                <button
                    type="button"
                    class="btn primary"
                    ?disabled=${this.running || blocked.length > 0 || !p?.plan}
                    @click=${() => void this.run()}
                >
                    ${t(this.hold ? "control.probe.confirm_hold" : "control.probe.confirm")}
                </button>
            </div>`;
    }

    override render() {
        const l = this.listing;
        const bad = this.result && !["restored", "holding"].includes(this.result.status);
        return html`<div class="box">
                <h3>${t("control.probe.title")}</h3>
                <p class="small muted">${t("control.probe.intro")}</p>
                <button type="button" class="btn" @click=${() => void this.start()}>
                    ${t("control.probe.open")}
                </button>
            </div>
            <voltems-overlay
                variant="modal"
                heading=${t("control.probe.title")}
                .open=${this.open}
                @closed=${() => {
                    this.open = false;
                }}
            >
                <p class="small muted">${t("control.probe.how")}</p>
                ${
                    this.result
                        ? html`<p class="note ${bad ? "warn" : "ok"}" role="status">
                              ${probeResultText(this.result)}
                          </p>`
                        : nothing
                }
                ${
                    !l
                        ? html`<p class="muted">${t("schedule.loading")}</p>`
                        : l.holding
                          ? this.renderHolding(l.holding)
                          : this.renderForm(l)
                }
            </voltems-overlay>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .box {
                margin-top: var(--vem-space-4);
                padding-top: var(--vem-space-3);
                border-top: 1px solid var(--vem-border);
            }
            h3 {
                margin: 0 0 var(--vem-space-1);
                font-size: 14px;
                font-weight: 600;
            }
            .small {
                font-size: 13px;
            }
            .muted {
                color: var(--vem-text-2);
            }
            .row {
                display: grid;
                gap: var(--vem-space-1);
                margin: var(--vem-space-3) 0 0;
                font-size: 13px;
            }
            .input {
                width: 100%;
                box-sizing: border-box;
                min-height: 40px;
                padding: 0 var(--vem-space-2);
                border-radius: var(--vem-radius-inner);
                border: 1px solid var(--vem-border);
                background: var(--vem-surface-2);
                color: var(--vem-text);
                font: inherit;
                font-size: 15px;
            }
            .input:focus-visible {
                outline: 2px solid var(--vem-accent);
                outline-offset: 1px;
            }
            .switch {
                display: flex;
                gap: var(--vem-space-4);
            }
            .calls {
                list-style: none;
                margin: var(--vem-space-3) 0 0;
                padding: 0;
                display: grid;
                gap: var(--vem-space-2);
            }
            .calls li {
                display: flex;
                gap: var(--vem-space-2);
                align-items: flex-start;
                font-size: 13px;
            }
            .order {
                flex: none;
                min-width: 22px;
                text-align: center;
                border-radius: 999px;
                background: var(--vem-surface-3);
                font-size: 11px;
            }
            code {
                display: block;
                font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
                font-size: 12px;
                color: var(--vem-text-2);
                word-break: break-all;
            }
            .blocked {
                margin: var(--vem-space-3) 0 0;
                padding-left: var(--vem-space-4);
                color: var(--vem-warning);
                font-size: 13px;
            }
            .actions {
                margin-top: var(--vem-space-3);
            }
            .note.ok {
                color: var(--vem-accent);
            }
            .note.warn {
                color: var(--vem-warning);
            }
            .holding p {
                margin: 0 0 var(--vem-space-2);
            }
        `,
    ];
}

defineOnce("voltems-control-probe", VoltemsControlProbe);
