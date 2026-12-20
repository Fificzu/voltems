import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-overlay";
import { defineOnce } from "../define";
import { t, tOr } from "../i18n/i18n";
import { dateFormat } from "../lib/format";
import { controls } from "../styles/controls";
import type { BackupSummary } from "../types/admin";

function reasonText(reason: string): string {
    return tOr(`settings.backups.reason.${reason}`, "settings.backups.reason.other");
}

/** Names of the changed sections ("Bateria, Taryfa"); unknown ones read as "other settings". */
export function sectionNames(changes: Record<string, string>): string {
    const names = Object.keys(changes).map((key) =>
        tOr(`settings.backups.section.${key}`, "settings.backups.section.other"),
    );
    return [...new Set(names)].join(", ");
}

/**
 * Backups (restore with confirmation), export (download) and import (preview, then apply).
 * Fires `restore` {id}, `export` {includeSecrets}, `import-preview` {payload},
 * `import-apply` {payload}.
 */
export class VoltemsSettingsBackups extends LitElement {
    static override properties = {
        backups: { attribute: false },
        preview: { attribute: false },
        message: {},
        busy: { type: Boolean },
        timeZone: {},
        includeSecrets: { state: true },
        confirm: { state: true },
        pending: { state: true },
    };

    declare backups: BackupSummary[] | undefined;
    /** Import preview: changed sections, or an error code. */
    declare preview: { changes: Record<string, string> } | { error: string } | undefined;
    declare message: string;
    declare busy: boolean;
    declare timeZone: string | undefined;
    declare includeSecrets: boolean;
    declare confirm: BackupSummary | undefined;
    declare pending: unknown;

    constructor() {
        super();
        this.backups = undefined;
        this.preview = undefined;
        this.message = "";
        this.busy = false;
        this.timeZone = undefined;
        this.includeSecrets = false;
        this.confirm = undefined;
        this.pending = undefined;
    }

    private fire(name: string, detail: unknown): void {
        this.dispatchEvent(new CustomEvent(name, { detail, bubbles: true, composed: true }));
    }

    private time(iso: string): string {
        return dateFormat({
            timeZone: this.timeZone,
            day: "2-digit",
            month: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
        }).format(new Date(iso));
    }

    private async onFile(event: Event): Promise<void> {
        const file = (event.target as HTMLInputElement).files?.[0];
        if (!file) return;
        try {
            this.pending = JSON.parse(await file.text());
        } catch {
            this.pending = undefined;
            this.preview = { error: "not_voltems" };
            return;
        }
        this.fire("import-preview", { payload: this.pending });
    }

    private renderPreview() {
        const preview = this.preview;
        if (!preview) return nothing;
        if ("error" in preview) {
            const reason = tOr(
                `settings.backups.import_errors.${preview.error}`,
                "settings.backups.import_errors.unknown",
            );
            return html`<p class="note error">${t("settings.backups.import_error", { reason })}</p>`;
        }
        const sections = sectionNames(preview.changes);
        return html`<p class="note">
                ${
                    sections
                        ? t("settings.backups.import_preview", { sections })
                        : t("settings.backups.import_none")
                }
            </p>
            ${
                sections
                    ? html`<div class="actions end">
                          <button
                              type="button"
                              class="btn primary"
                              ?disabled=${this.busy}
                              @click=${() => this.fire("import-apply", { payload: this.pending })}
                          >
                              ${t("settings.backups.import_apply")}
                          </button>
                      </div>`
                    : nothing
            }`;
    }

    override render() {
        const backups = this.backups;
        const confirm = this.confirm;
        return html`<p class="small muted">${t("settings.backups.intro")}</p>
            ${this.message ? html`<p class="note">${this.message}</p>` : nothing}
            ${
                !backups?.length
                    ? html`<p class="muted">${t("settings.backups.empty")}</p>`
                    : html`<ul>
                          ${backups.map(
                              (b) => html`<li>
                                  <span class="what">
                                      <strong>${reasonText(b.reason)}</strong>
                                      <span class="muted small">${this.time(b.created)} ·
                                          ${sectionNames(b.changes) || t("settings.backups.no_changes")}</span>
                                  </span>
                                  <button
                                      type="button"
                                      class="btn small"
                                      ?disabled=${this.busy || Object.keys(b.changes).length === 0}
                                      @click=${() => {
                                          this.confirm = b;
                                      }}
                                  >
                                      ${t("settings.backups.restore")}
                                  </button>
                              </li>`,
                          )}
                      </ul>`
            }
            <div class="io">
                <label class="check">
                    <input
                        type="checkbox"
                        .checked=${this.includeSecrets}
                        @change=${(e: Event) => {
                            this.includeSecrets = (e.target as HTMLInputElement).checked;
                        }}
                    />
                    ${t("settings.backups.export_secrets")}
                </label>
                <div class="actions">
                    <button
                        type="button"
                        class="btn small"
                        ?disabled=${this.busy}
                        @click=${() => this.fire("export", { includeSecrets: this.includeSecrets })}
                    >
                        ${t("settings.backups.export")}
                    </button>
                    <label class="btn small file" aria-disabled=${this.busy ? "true" : "false"}>
                        ${t("settings.backups.import")}
                        <input
                            type="file"
                            accept="application/json,.json"
                            ?disabled=${this.busy}
                            @change=${this.onFile}
                        />
                    </label>
                </div>
                ${this.renderPreview()}
            </div>
            <voltems-overlay
                variant="modal"
                heading=${t("settings.backups.restore_confirm_title")}
                .open=${confirm !== undefined}
                @closed=${() => {
                    this.confirm = undefined;
                }}
            >
                ${
                    confirm
                        ? html`<p>
                                  ${t("settings.backups.restore_confirm", {
                                      sections: sectionNames(confirm.changes),
                                  })}
                              </p>
                              <div class="actions end">
                                  <button type="button" class="btn" @click=${() => {
                                      this.confirm = undefined;
                                  }}>
                                      ${t("settings.cancel")}
                                  </button>
                                  <button
                                      type="button"
                                      class="btn primary"
                                      @click=${() => {
                                          this.fire("restore", { id: confirm.id });
                                          this.confirm = undefined;
                                      }}
                                  >
                                      ${t("settings.backups.restore")}
                                  </button>
                              </div>`
                        : nothing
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
            .small {
                font-size: 12px;
            }
            .muted {
                color: var(--vem-text-2);
            }
            ul {
                list-style: none;
                margin: 0;
                padding: 0;
            }
            li {
                display: flex;
                align-items: center;
                justify-content: space-between;
                gap: var(--vem-space-2);
                padding: var(--vem-space-2) 0;
                border-top: 1px solid var(--vem-border);
            }
            .what {
                display: grid;
                gap: 2px;
                min-width: 0;
            }
            .io {
                margin-top: var(--vem-space-4);
                display: grid;
                gap: var(--vem-space-2);
            }
            .check {
                display: flex;
                align-items: center;
                gap: var(--vem-space-2);
                font-size: 13px;
            }
            .check input {
                width: 18px;
                height: 18px;
                accent-color: var(--vem-accent);
            }
            .file input {
                display: none;
            }
            /* Like .btn[disabled]: an import is in flight. */
            .file[aria-disabled="true"] {
                opacity: 0.45;
                cursor: default;
            }
        `,
    ];
}

defineOnce("voltems-settings-backups", VoltemsSettingsBackups);
