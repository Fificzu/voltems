import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-segmented";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatPower } from "../lib/format";
import { MODES } from "../lib/schedule";
import { controls } from "../styles/controls";
import type { HourSetting, Mode, NormalVariant, Profiles, ScheduleView } from "../types/schedule";
import "./schedule-editor";

type Tab = Mode | "installation";

export interface ProfilesSaveDetail {
    profiles: Profiles;
    installation: { normal_variant: NormalVariant | null; slot_power_w: number | null };
}

/**
 * Mode profiles (templates) and installation settings in four tabs, saved together. The save
 * button sits outside (Settings, D-083): `save()` fires `save` with both; `dirty-changed`
 * tells whether anything differs from the stored view, and changed tabs get a dot.
 */
export class VoltemsScheduleProfiles extends LitElement {
    static override properties = {
        view: { attribute: false },
        locale: {},
        busy: { type: Boolean },
        tab: { state: true },
        profiles: { state: true },
        variant: { state: true },
        slotPower: { state: true },
    };

    declare view: ScheduleView | undefined;
    declare locale: string | undefined;
    declare busy: boolean;
    declare tab: Tab;
    declare profiles: Profiles | undefined;
    declare variant: NormalVariant | null;
    declare slotPower: number | null;

    constructor() {
        super();
        this.view = undefined;
        this.locale = undefined;
        this.busy = false;
        this.tab = "normal";
        this.profiles = undefined;
        this.variant = null;
        this.slotPower = null;
    }

    /** Start editing from the view's values; after a save the open tab stays (`keepTab`). */
    reset(keepTab = false): void {
        const view = this.view;
        if (!view) return;
        this.profiles = structuredClone(view.profiles);
        this.variant = view.installation.normal_variant;
        this.slotPower = view.installation.slot_power_w;
        if (!keepTab) this.tab = view.installation.normal_variant ? "normal" : "installation";
    }

    protected override willUpdate(changed: Map<string, unknown>): void {
        if (changed.has("view") && !this.profiles) this.reset();
    }

    private onProfile(mode: Mode, value: HourSetting): void {
        if (!this.profiles) return;
        this.profiles = { ...this.profiles, [mode]: value };
    }

    /** Tabs whose values differ from the stored view. */
    dirtyTabs(): Set<Tab> {
        const view = this.view;
        const profiles = this.profiles;
        const dirty = new Set<Tab>();
        if (!view || !profiles) return dirty;
        for (const mode of MODES) {
            if (JSON.stringify(profiles[mode]) !== JSON.stringify(view.profiles[mode]))
                dirty.add(mode);
        }
        const inst = view.installation;
        if (this.variant !== inst.normal_variant || this.slotPower !== inst.slot_power_w)
            dirty.add("installation");
        return dirty;
    }

    private lastDirty: boolean | undefined;

    protected override updated(): void {
        const dirty = this.dirtyTabs().size > 0;
        if (dirty === this.lastDirty) return;
        this.lastDirty = dirty;
        this.dispatchEvent(
            new CustomEvent("dirty-changed", { detail: { dirty }, bubbles: true, composed: true }),
        );
    }

    save(): void {
        if (!this.profiles) return;
        const detail: ProfilesSaveDetail = {
            profiles: this.profiles,
            installation: { normal_variant: this.variant, slot_power_w: this.slotPower },
        };
        this.dispatchEvent(new CustomEvent("save", { detail, bubbles: true, composed: true }));
    }

    private renderInstallation(view: ScheduleView) {
        const variants: NormalVariant[] = ["zero_export_load", "zero_export_ct"];
        const effective = view.installation.slot_power_effective_w;
        return html`<div class="field column">
                <span>${t("schedule.profiles.variant")}</span>
                <div class="choices" role="radiogroup" aria-label=${t("schedule.profiles.variant")}>
                    ${variants.map(
                        (variant) => html`<button
                            type="button"
                            role="radio"
                            aria-checked=${this.variant === variant ? "true" : "false"}
                            @click=${() => {
                                this.variant = variant;
                            }}
                        >
                            <strong>${t(`schedule.profiles.variant_option.${variant}`)}</strong>
                            <span>${t(`schedule.profiles.variant_hint.${variant}`)}</span>
                        </button>`,
                    )}
                </div>
            </div>
            <label class="field">
                <span
                    >${t("schedule.profiles.slot_power")}
                    <span class="hint"
                        >${t("schedule.profiles.slot_power_hint", {
                            power: formatPower(effective, this.locale),
                        })}</span
                    ></span
                >
                <span class="num">
                    <input
                        type="number"
                        inputmode="numeric"
                        min="0"
                        max=${view.limits.export_limit_max_w ?? nothing}
                        step="100"
                        .value=${this.slotPower == null ? "" : String(this.slotPower)}
                        @change=${(e: Event) => {
                            const raw = (e.target as HTMLInputElement).value.trim();
                            const value = Number(raw);
                            this.slotPower = raw === "" || !Number.isFinite(value) ? null : value;
                        }}
                    />
                    <span class="unit">W</span>
                </span>
            </label>`;
    }

    override render() {
        const view = this.view;
        const profiles = this.profiles;
        if (!view || !profiles) return nothing;
        const dirty = this.dirtyTabs();
        const tabs = [
            ...MODES.map((mode) => ({
                value: mode,
                label: t(`schedule.mode_short.${mode}`),
                dot: dirty.has(mode),
            })),
            {
                value: "installation",
                label: t("schedule.profiles.installation"),
                dot: dirty.has("installation"),
            },
        ];
        return html`<p class="small muted">${t("schedule.profiles.intro")}</p>
            ${view.profiles_saved ? nothing : html`<p class="note">${t("schedule.profiles.defaults_note")}</p>`}
            <voltems-segmented
                small
                .label=${t("schedule.profiles.title")}
                .options=${tabs}
                .value=${this.tab}
                @value-changed=${(e: CustomEvent<{ value: Tab }>) => {
                    this.tab = e.detail.value;
                }}
            ></voltems-segmented>
            <div class="body">
                ${
                    this.tab === "installation"
                        ? this.renderInstallation(view)
                        : html`<voltems-hour-editor
                              fixedMode
                              .value=${profiles[this.tab]}
                              .limits=${view.limits}
                              @value-changed=${(e: CustomEvent<{ value: HourSetting }>) => {
                                  e.stopPropagation();
                                  if (this.tab !== "installation")
                                      this.onProfile(this.tab, e.detail.value);
                              }}
                          ></voltems-hour-editor>`
                }
            </div>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .small {
                font-size: 13px;
            }
            .muted {
                color: var(--vem-text-2);
            }
            .body {
                margin-top: var(--vem-space-3);
            }
            .field.column {
                flex-direction: column;
                align-items: stretch;
            }
            .choices {
                display: grid;
                gap: var(--vem-space-2);
            }
            .choices button {
                display: grid;
                gap: 2px;
                text-align: left;
                padding: var(--vem-space-2) var(--vem-space-3);
                border-radius: var(--vem-radius-inner);
                border: 1px solid var(--vem-border);
                background: var(--vem-surface-2);
                color: var(--vem-text);
                font: inherit;
                cursor: pointer;
            }
            .choices button span {
                font-size: 12px;
                color: var(--vem-text-2);
            }
            .choices button[aria-checked="true"] {
                border-color: var(--vem-accent);
                background: color-mix(in srgb, var(--vem-accent) 12%, transparent);
            }
        `,
    ];
}

defineOnce("voltems-schedule-profiles", VoltemsScheduleProfiles);
