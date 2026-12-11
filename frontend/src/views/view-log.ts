import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-overlay";
import "../components/voltems-segmented";
import { defineOnce } from "../define";
import { lookup, t, uiLocale } from "../i18n/i18n";
import pl from "../i18n/pl.json";
import type { AuditList } from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import type { VoltemsPayload } from "../types/payload";
import type { AuditEventPayload } from "../types/schedule";

type Filter = "all" | "external" | "auto" | "config" | "problems";

const TYPES: Record<Filter, string[] | undefined> = {
    all: undefined,
    external: ["tou_change"],
    auto: ["plan", "shadow_write"],
    config: ["config_change", "control_change"],
    problems: ["data_issue", "error", "write", "txn"],
};

/** Event text from its i18n key and params; unknown keys fall back to the raw key. */
export function eventText(event: AuditEventPayload): string {
    const key = `log.event.${event.key}`;
    if (lookup(pl, key) === undefined) return event.key;
    const params: Record<string, string | number> = {};
    for (const [name, value] of Object.entries(event.params)) params[name] = String(value);
    if (event.key === "arbitrage_changed") {
        // Before D-088 the event had `enabled` (on/off), and on meant today's full mode.
        const mode =
            event.params.mode ?? (String(event.params.enabled) === "true" ? "full" : "off");
        params.mode = t(`settings.auto.arbitrage_mode.${mode}`);
    }
    return t(key, params);
}

/** Log screen (docs/06-ui.md): events with filters; tapping one shows its details. */
export class VoltemsViewLog extends LitElement {
    static override properties = {
        hass: { attribute: false },
        payload: { attribute: false },
        locale: {},
        filter: { state: true },
        events: { state: true },
        selected: { state: true },
        failed: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare payload: VoltemsPayload | undefined;
    declare locale: string | undefined;
    declare filter: Filter;
    declare events: AuditEventPayload[] | undefined;
    declare selected: AuditEventPayload | undefined;
    declare failed: boolean;

    private fetchedKey = "";

    constructor() {
        super();
        this.hass = undefined;
        this.payload = undefined;
        this.locale = undefined;
        this.filter = "all";
        this.events = undefined;
        this.selected = undefined;
        this.failed = false;
    }

    protected override updated(): void {
        const p = this.payload;
        if (!this.hass || !p?.configured) return;
        // Refetch when the filter changes or something new happened (tou / auto revisions).
        const key = `${this.filter}|${p.tou?.revision ?? 0}|${p.auto?.revision ?? 0}`;
        if (key === this.fetchedKey) return;
        this.fetchedKey = key;
        void this.fetch();
    }

    private async fetch(): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        const types = TYPES[this.filter];
        try {
            const result = await hass.connection.sendMessagePromise<AuditList>({
                type: "voltems/audit/list",
                limit: 200,
                ...(types ? { types } : {}),
            });
            this.events = result.events;
            this.failed = false;
        } catch (err) {
            console.error("[voltems] audit/list failed", err);
            this.failed = true;
        }
    }

    private time(iso: string): string {
        return new Intl.DateTimeFormat(uiLocale(), {
            timeZone: this.hass?.config?.time_zone,
            day: "2-digit",
            month: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
        }).format(new Date(iso));
    }

    override render() {
        const filters: Filter[] = ["all", "external", "auto", "config", "problems"];
        const events = this.events;
        return html`<div class="top">
                <voltems-segmented
                    small
                    .label=${t("log.filters.label")}
                    .options=${filters.map((f) => ({ value: f, label: t(`log.filters.${f}`) }))}
                    .value=${this.filter}
                    @value-changed=${(e: CustomEvent<{ value: Filter }>) => {
                        this.filter = e.detail.value;
                    }}
                ></voltems-segmented>
            </div>
            ${this.failed ? html`<p class="note error" role="alert">${t("schedule.error")}</p>` : nothing}
            <voltems-card>
                ${
                    !events
                        ? html`<p class="muted">${t("log.loading")}</p>`
                        : events.length === 0
                          ? html`<p class="muted">${t("log.empty")}</p>`
                          : html`<ul>
                                ${events.map(
                                    (event) => html`<li>
                                        <button
                                            type="button"
                                            class="sev-${event.severity}"
                                            @click=${() => {
                                                this.selected = event;
                                            }}
                                        >
                                            <span class="when">${this.time(event.ts)}</span>
                                            <span class="text">${eventText(event)}</span>
                                        </button>
                                    </li>`,
                                )}
                            </ul>`
                }
            </voltems-card>
            <voltems-overlay
                heading=${t("log.details")}
                .open=${this.selected !== undefined}
                @closed=${() => {
                    this.selected = undefined;
                }}
            >
                ${
                    this.selected
                        ? html`<p><strong>${eventText(this.selected)}</strong></p>
                              <p class="muted">
                                  ${this.time(this.selected.ts)} ·
                                  ${t(`log.severity.${this.selected.severity}`)} · ${this.selected.type}
                              </p>
                              <pre>${JSON.stringify(
                                  { params: this.selected.params, details: this.selected.details },
                                  null,
                                  2,
                              )}</pre>`
                        : nothing
                }
            </voltems-overlay>`;
    }

    static override styles = css`
        :host {
            display: block;
        }
        .top {
            margin-bottom: var(--vem-space-3);
            overflow-x: auto;
            scrollbar-width: none;
        }
        .top::-webkit-scrollbar {
            display: none;
        }
        .muted {
            color: var(--vem-text-2);
        }
        .note.error {
            padding: var(--vem-space-2) var(--vem-space-3);
            border-left: 4px solid var(--vem-error);
            background: var(--vem-surface-2);
            border-radius: var(--vem-radius-inner);
        }
        ul {
            list-style: none;
            margin: 0;
            padding: 0;
        }
        li + li {
            border-top: 1px solid var(--vem-border);
        }
        button {
            display: grid;
            grid-template-columns: 84px minmax(0, 1fr);
            gap: var(--vem-space-2);
            width: 100%;
            padding: var(--vem-space-2) 0 var(--vem-space-2) var(--vem-space-2);
            border: 0;
            border-left: 3px solid transparent;
            background: none;
            color: inherit;
            font: inherit;
            font-size: 14px;
            text-align: left;
            cursor: pointer;
        }
        button.sev-warning {
            border-left-color: var(--vem-warning);
        }
        button.sev-error {
            border-left-color: var(--vem-error);
        }
        .when {
            color: var(--vem-text-3);
            font-size: 12px;
            font-variant-numeric: tabular-nums;
            padding-top: 2px;
        }
        pre {
            margin: 0;
            padding: var(--vem-space-3);
            border-radius: var(--vem-radius-inner);
            background: var(--vem-surface-2);
            font-size: 12px;
            white-space: pre-wrap;
            word-break: break-word;
        }
    `;
}

defineOnce("voltems-view-log", VoltemsViewLog);
