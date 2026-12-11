import { mdiCheckCircle, mdiCircleOutline } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-icon";
import "../components/voltems-save-status";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { navigate } from "../lib/navigation";
import { SaveStatusController } from "../lib/save-status";
import { controls } from "../styles/controls";
import type { BatteryForm, SaveResult, SettingsView } from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import type { UnconfiguredPayload } from "../types/payload";
import "./settings-battery";
import type { ForecastDraft } from "./settings-forecast";
import "./settings-forecast";
import type { TariffDraft } from "./settings-tariff";
import "./settings-tariff";

type Step = "inverter" | "battery" | "tariff" | "installation";
const STEPS: readonly Step[] = ["inverter", "battery", "tariff", "installation"];
/** Each required step is a quarter of the setup; the PV forecast is optional. */
const STEP_PERCENT = 25;

const VARIANTS = ["zero_export_load", "zero_export_ct"] as const;
type Message = { type: string; [key: string]: unknown };

const HA_INTEGRATION = "/config/integrations/integration/voltems";
const RELOAD_MS = 3000;

/**
 * Setup screen (D-080): the only screen until the inverter (HA wizard), the battery and the tariff
 * are set. The PV forecast is optional. Every save reloads VoltEMS. Once all is set (``done``),
 * the screen stays with every step ticked, so the optional forecast can still be filled, until
 * the user opens the panel (``finish`` event).
 */
export class VoltemsViewSetup extends LitElement {
    static override properties = {
        hass: { attribute: false },
        payload: { attribute: false },
        settings: { state: true },
        errors: { state: true },
        busy: { state: true },
        variant: { state: true },
        done: { type: Boolean },
    };

    declare hass: HomeAssistant | undefined;
    declare payload: UnconfiguredPayload | undefined;
    declare settings: SettingsView | undefined;
    declare errors: Record<string, Record<string, string>>;
    declare busy: boolean;
    declare variant: string | null;
    /** The required steps are saved: offer the way into the panel. */
    declare done: boolean;

    private loadedFor = "";
    private readonly status = new SaveStatusController(this);

    constructor() {
        super();
        this.hass = undefined;
        this.payload = undefined;
        this.settings = undefined;
        this.errors = {};
        this.busy = false;
        this.variant = null;
        this.done = false;
    }

    protected override updated(): void {
        const setup = this.payload?.setup;
        if (!this.hass || !setup?.inverter) return;
        const key = JSON.stringify(setup);
        if (key === this.loadedFor) return;
        this.loadedFor = key;
        void this.load();
    }

    private async load(): Promise<void> {
        try {
            this.settings = await this.hass?.connection.sendMessagePromise<SettingsView>({
                type: "voltems/settings/get",
            });
        } catch (err) {
            console.error("[voltems] settings/get failed", err);
        }
    }

    private save(step: string, message: Message): void {
        void (async () => {
            this.busy = true;
            this.status.set(step, "saving");
            try {
                const result = await this.hass?.connection.sendMessagePromise<SaveResult>(message);
                if (!result) {
                    this.status.set(step, "");
                    return;
                }
                this.errors = { ...this.errors, [step]: result.errors };
                this.status.set(step, result.saved ? "saved" : "error");
                if (result.saved) window.setTimeout(() => void this.load(), RELOAD_MS);
            } catch (err) {
                console.error("[voltems] setup save failed", err);
                this.status.set(step, "error");
            } finally {
                this.busy = false;
            }
        })();
    }

    private renderInstallation() {
        const stored = this.settings?.installation?.normal_variant ?? null;
        const chosen = this.variant ?? stored;
        return html`<voltems-card id="step-installation" .heading=${t("setup.installation.title")}>
            <p class="intro">${t("setup.installation.intro")}</p>
            <div class="choices" role="radiogroup" aria-label=${t("setup.installation.title")}>
                ${VARIANTS.map(
                    (v) => html`<button
                        type="button"
                        role="radio"
                        aria-checked=${chosen === v ? "true" : "false"}
                        @click=${() => {
                            this.variant = v;
                        }}
                    >
                        <strong>${t(`schedule.profiles.variant_option.${v}`)}</strong>
                        <span>${t(`schedule.profiles.variant_hint.${v}`)}</span>
                    </button>`,
                )}
            </div>
            <div class="actions end">
                <voltems-save-status .status=${this.status.get("installation")}></voltems-save-status>
                <button
                    type="button"
                    class="btn primary"
                    ?disabled=${this.busy || chosen === null || chosen === stored}
                    @click=${() =>
                        this.save("installation", {
                            type: "voltems/settings/installation",
                            normal_variant: chosen,
                        })}
                >
                    ${t("settings.save")}
                </button>
            </div>
        </voltems-card>`;
    }

    private renderProgress(setup: Record<Step, boolean>) {
        const done = STEPS.filter((step) => setup[step]).length;
        const percent = done * STEP_PERCENT;
        const current = STEPS.find((step) => !setup[step]);
        const forecast = this.settings?.solcast.configured === true;
        const chip = (step: string, ok: boolean, extra = "") => html`<button
            type="button"
            class=${`chip ${ok ? "done" : ""} ${step === current ? "current" : ""} ${extra}`}
            @click=${() => this.scrollToStep(step)}
        >
            <voltems-icon .path=${ok ? mdiCheckCircle : mdiCircleOutline}></voltems-icon>
            ${t(`setup.chips.${step}`)}
        </button>`;
        return html`<div class="progress">
            <div class="head">
                <strong>${t("setup.progress.title", { percent })}</strong>
                <span>${t("setup.progress.count", { done, total: STEPS.length })}</span>
            </div>
            <div
                class="bar"
                role="progressbar"
                aria-label=${t("setup.title")}
                aria-valuemin="0"
                aria-valuemax="100"
                aria-valuenow=${percent}
            >
                <span style=${`width: ${percent}%`}></span>
            </div>
            <div class="chips">
                ${STEPS.map((step) => chip(step, setup[step]))} ${chip("forecast", forecast, "optional")}
            </div>
        </div>`;
    }

    private scrollToStep(step: string): void {
        this.renderRoot
            .querySelector(`#step-${step}`)
            ?.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    override render() {
        const setup = this.payload?.setup;
        if (!setup) {
            return html`<voltems-card><p class="center">${t("status.connecting")}</p></voltems-card>`;
        }
        const s = this.settings;
        return html`${this.renderProgress(setup)}
            <p class="intro lead">${t("setup.intro")}</p>
            ${
                !setup.inverter
                    ? html`<voltems-card id="step-inverter" .heading=${t("settings.sections.inverter")}>
                          <p class="intro">${t("setup.inverter")}</p>
                          <button class="btn primary" @click=${() => navigate(HA_INTEGRATION)}>
                              ${t("settings.inverter.open_ha")}
                          </button>
                      </voltems-card>`
                    : html`<voltems-card id="step-battery" .heading=${t("settings.sections.battery")}>
                              <voltems-settings-battery
                                  .status=${this.status.get("battery")}
                                  .battery=${s?.battery}
                                  .socMin=${s?.inverter?.soc_min ?? 10}
                                  .errors=${this.errors.battery ?? {}}
                                  .busy=${this.busy}
                                  @save=${(e: CustomEvent<BatteryForm>) =>
                                      this.save("battery", {
                                          type: "voltems/settings/battery",
                                          battery: e.detail,
                                      })}
                              ></voltems-settings-battery>
                          </voltems-card>
                          <voltems-card id="step-tariff" .heading=${t("settings.sections.tariff")}>
                              <voltems-settings-tariff
                                  .status=${this.status.get("tariff")}
                                  .hass=${this.hass}
                                  .view=${s}
                                  .errors=${this.errors.tariff ?? {}}
                                  .busy=${this.busy}
                                  @save=${(e: CustomEvent<TariffDraft>) =>
                                      this.save("tariff", {
                                          type: "voltems/settings/tariff",
                                          ...e.detail,
                                      })}
                              ></voltems-settings-tariff>
                          </voltems-card>
                          ${this.renderInstallation()}
                          <voltems-card
                              id="step-forecast"
                              .heading=${`${t("settings.sections.forecast")} · ${t("setup.optional")}`}
                          >
                              <voltems-settings-forecast
                                  .status=${this.status.get("forecast")}
                                  .view=${s}
                                  .errors=${this.errors.forecast ?? {}}
                                  .busy=${this.busy}
                                  @save=${(e: CustomEvent<ForecastDraft>) =>
                                      this.save("forecast", {
                                          type: "voltems/settings/solcast",
                                          ...e.detail,
                                      })}
                              ></voltems-settings-forecast>
                          </voltems-card>
                          ${this.done ? this.renderDone() : nothing}`
            }`;
    }

    private renderDone() {
        return html`<voltems-card .heading=${t("setup.done.title")}>
            <p class="intro">${t("setup.done.body")}</p>
            <div class="actions end">
                <button
                    type="button"
                    class="btn primary"
                    ?disabled=${this.busy}
                    @click=${() =>
                        this.dispatchEvent(
                            new CustomEvent("finish", { bubbles: true, composed: true }),
                        )}
                >
                    ${t("setup.done.open")}
                </button>
            </div>
        </voltems-card>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: grid;
                gap: var(--vem-space-3);
            }
            .intro {
                margin-top: 0;
                font-size: 14px;
                color: var(--vem-text-2);
            }
            .center {
                text-align: center;
                color: var(--vem-text-2);
            }
            .lead {
                margin: 0;
            }
            voltems-card {
                /* below the sticky header and progress when a chip scrolls to it */
                scroll-margin-top: calc(var(--vem-sticky-top, var(--vem-header-height)) + 150px);
            }
            .progress {
                position: sticky;
                top: var(--vem-sticky-top, calc(var(--vem-header-height) + var(--vem-space-3)));
                z-index: 1;
                display: grid;
                gap: var(--vem-space-2);
                padding: var(--vem-space-3);
                border-radius: var(--vem-radius-card);
                border: 1px solid var(--vem-border);
                background: var(--vem-surface-1);
            }
            @supports (backdrop-filter: blur(1px)) {
                .progress {
                    background: var(--vem-glass);
                    backdrop-filter: blur(16px) saturate(1.2);
                }
            }
            .progress .head {
                display: flex;
                align-items: baseline;
                justify-content: space-between;
                gap: var(--vem-space-2);
            }
            .progress .head strong {
                font-size: 16px;
            }
            .progress .head span {
                font-size: 13px;
                color: var(--vem-text-2);
            }
            .bar {
                height: 8px;
                border-radius: var(--vem-radius-pill);
                background: var(--vem-surface-3);
                overflow: hidden;
            }
            .bar span {
                display: block;
                height: 100%;
                border-radius: inherit;
                background: var(--vem-accent);
                transition: width 0.4s ease;
            }
            .chips {
                display: flex;
                flex-wrap: wrap;
                gap: 6px;
            }
            .chip {
                display: inline-flex;
                align-items: center;
                gap: 4px;
                padding: 4px 10px 4px 6px;
                border-radius: var(--vem-radius-pill);
                border: 1px solid var(--vem-border);
                background: var(--vem-surface-2);
                color: var(--vem-text-2);
                font: inherit;
                font-size: 13px;
                cursor: pointer;
            }
            .chip voltems-icon {
                --vem-icon-size: 16px;
            }
            .chip.done {
                color: var(--vem-text);
            }
            .chip.done voltems-icon {
                color: var(--vem-ok);
            }
            .chip.current {
                border-color: var(--vem-accent);
                color: var(--vem-text);
            }
            .chip.optional {
                border-style: dashed;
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
            .actions {
                margin-top: var(--vem-space-3);
            }
        `,
    ];
}

defineOnce("voltems-view-setup", VoltemsViewSetup);
