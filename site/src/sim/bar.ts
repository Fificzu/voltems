/**
 * The simulator's bar (D-148): a house preset fills the fields, every field can be changed, and
 * each change goes to the panel frame (debounced). The lists come from the backend's
 * presets.json, so the bar and the simulator know the same houses, cities and inverters.
 */
import { css, html, LitElement, nothing } from "lit";
import presets from "../../../sim/voltems_sim/presets.json";
import { t } from "../i18n/i18n";
import type { ProductChoice, SimConfig } from "./protocol";

const AZIMUTHS = [-90, -45, 0, 45, 90];
const WEATHERS: SimConfig["weather"][] = ["live", "sunny", "variable", "cloudy"];
export const OSDS = ["enea", "pge", "tauron", "energa", "stoen"];

type Field = keyof SimConfig;

export class SimBar extends LitElement {
    static override properties = {
        config: { attribute: false },
        products: { attribute: false },
        invalid: { state: true },
    };

    declare config: SimConfig | undefined;
    declare products: Record<string, ProductChoice[]>;
    declare invalid: string | undefined;

    constructor() {
        super();
        this.config = undefined;
        this.products = {};
        this.invalid = undefined;
    }

    private emit(change: Partial<SimConfig>, reset = false): void {
        this.invalid = undefined;
        this.dispatchEvent(new CustomEvent("sim-change", { detail: { change, reset } }));
    }

    private number(field: Field, label: string, min: number, max: number, step: number) {
        const value = this.config?.[field] as number | undefined;
        return html`<label class=${this.invalid === field ? "field invalid" : "field"}>
            <span>${label}</span>
            <input
                type="number"
                inputmode="decimal"
                .value=${String(value ?? "")}
                min=${min}
                max=${max}
                step=${step}
                @change=${(e: Event) => {
                    const v = Number((e.target as HTMLInputElement).value);
                    if (Number.isFinite(v)) this.emit({ [field]: v });
                }}
            />
        </label>`;
    }

    private select<T extends string | number>(
        field: Field,
        label: string,
        options: { value: T; label: string }[],
    ) {
        const raw = this.config?.[field];
        // A value between the options (a shared link, an old preset) shows the nearest one.
        const current =
            typeof raw === "number" && typeof options[0]?.value === "number"
                ? String(
                      options.reduce((best, o) =>
                          Math.abs(Number(o.value) - raw) < Math.abs(Number(best.value) - raw)
                              ? o
                              : best,
                      ).value,
                  )
                : String(raw ?? "");
        return html`<label class="field">
            <span>${label}</span>
            <select
                @change=${(e: Event) => {
                    const raw = (e.target as HTMLSelectElement).value;
                    const option = options.find((o) => String(o.value) === raw);
                    if (option) this.emit({ [field]: option.value } as Partial<SimConfig>);
                }}
            >
                ${options.map(
                    (o) =>
                        html`<option value=${String(o.value)} ?selected=${String(o.value) === current}>
                            ${o.label}
                        </option>`,
                )}
            </select>
        </label>`;
    }

    private city(): string {
        const c = this.config;
        if (!c) return "";
        const entry = Object.entries(presets.cities).find(
            ([, [lat, lon]]) => lat === c.latitude && lon === c.longitude,
        );
        return entry?.[0] ?? "";
    }

    override render() {
        const c = this.config;
        if (!c) return nothing;
        const products = this.products[c.osd] ?? [];
        return html`<form @submit=${(e: Event) => e.preventDefault()}>
            <fieldset>
                <legend>${t("sim.title")}</legend>
                <label class="field">
                    <span>${t("sim.house")}</span>
                    <select
                        @change=${(e: Event) =>
                            this.emit({ house: (e.target as HTMLSelectElement).value }, true)}
                    >
                        ${presets.houses.map(
                            (h) =>
                                html`<option value=${h.id} ?selected=${h.id === c.house}>
                                    ${t(`sim.houses.${h.id}`)}
                                </option>`,
                        )}
                    </select>
                </label>
                <p class="hint">${t("sim.house_hint")}</p>
                <label class="field">
                    <span>${t("sim.location")}</span>
                    <select
                        @change=${(e: Event) => {
                            const point = (presets.cities as Record<string, number[]>)[
                                (e.target as HTMLSelectElement).value
                            ];
                            const [latitude, longitude] = point ?? [];
                            if (latitude !== undefined && longitude !== undefined) {
                                this.emit({ latitude, longitude });
                            }
                        }}
                    >
                        ${Object.keys(presets.cities)
                            .sort((a, b) =>
                                t(`sim.cities.${a}`).localeCompare(t(`sim.cities.${b}`), "pl"),
                            )
                            .map(
                                (id) =>
                                    html`<option value=${id} ?selected=${id === this.city()}>
                                        ${t(`sim.cities.${id}`)}
                                    </option>`,
                            )}
                    </select>
                </label>
            </fieldset>

            <fieldset>
                <legend>${t("sim.roof")}</legend>
                <div class="pair">
                    ${this.number("pv_kwp", t("sim.pv_kwp"), 0, 50, 0.1)}
                    ${this.number("tilt", t("sim.tilt"), 0, 90, 1)}
                </div>
                ${this.select(
                    "azimuth",
                    t("sim.azimuth"),
                    AZIMUTHS.map((a) => ({ value: a, label: t(`sim.azimuths.${a}`) })),
                )}
            </fieldset>

            <fieldset>
                <legend>${t("sim.inverter_title")}</legend>
                ${this.select(
                    "inverter",
                    t("sim.inverter"),
                    presets.inverters.map((i) => ({
                        value: i.id,
                        label: t("sim.inverter_phases", { name: i.name, phases: i.phases }),
                    })),
                )}
                <div class="pair">
                    ${this.number("battery_kwh", t("sim.battery_kwh"), 1, 100, 0.5)}
                    ${this.number("reserve_soc", t("sim.reserve_soc"), 10, 90, 5)}
                </div>
                <label class="field">
                    <span>${t("sim.export_limit")}</span>
                    <input
                        type="number"
                        inputmode="decimal"
                        .value=${String(c.export_limit_w / 1000)}
                        min="0"
                        max="30"
                        step="0.5"
                        @change=${(e: Event) => {
                            const kw = Number((e.target as HTMLInputElement).value);
                            if (Number.isFinite(kw))
                                this.emit({ export_limit_w: Math.round(kw * 1000) });
                        }}
                    />
                </label>
            </fieldset>

            <fieldset>
                <legend>${t("sim.tariff_title")}</legend>
                ${this.select(
                    "osd",
                    t("sim.osd"),
                    OSDS.map((o) => ({ value: o, label: osdName(o) })),
                )}
                <label class=${this.invalid === "product" ? "field invalid" : "field"}>
                    <span>${t("sim.product")}</span>
                    <select
                        @change=${(e: Event) =>
                            this.emit({ product: (e.target as HTMLSelectElement).value })}
                    >
                        ${products.map(
                            (p) =>
                                html`<option value=${p.value} ?selected=${p.value === c.product}>
                                    ${t("sim.product_option", { tariff: p.tariff, product: p.product })}
                                </option>`,
                        )}
                    </select>
                </label>
            </fieldset>

            <fieldset>
                <legend>${t("sim.usage_title")}</legend>
                ${this.number("annual_kwh", t("sim.annual_kwh"), 500, 30000, 100)}
                ${this.select(
                    "profile",
                    t("sim.profile"),
                    presets.profiles.map((p) => ({ value: p, label: t(`sim.profiles.${p}`) })),
                )}
                <div class="checks" role="group" aria-label=${t("sim.addons")}>
                    <span>${t("sim.addons")}</span>
                    ${presets.addons.map(
                        (a) => html`<label class="check">
                            <input
                                type="checkbox"
                                .checked=${c.addons.includes(a)}
                                @change=${(e: Event) => {
                                    const on = (e.target as HTMLInputElement).checked;
                                    const addons = on
                                        ? [...c.addons, a]
                                        : c.addons.filter((x) => x !== a);
                                    this.emit({ addons });
                                }}
                            />
                            ${t(`sim.addon.${a}`)}
                        </label>`,
                    )}
                </div>
            </fieldset>

            <fieldset>
                <legend>${t("sim.weather")}</legend>
                <div class="segments" role="radiogroup" aria-label=${t("sim.weather")}>
                    ${WEATHERS.map(
                        (w) => html`<button
                            type="button"
                            role="radio"
                            aria-checked=${String(c.weather === w)}
                            @click=${() => this.emit({ weather: w })}
                        >
                            ${t(`sim.weathers.${w}`)}
                        </button>`,
                    )}
                </div>
                <p class="hint">${t("sim.weather_hint")}</p>
            </fieldset>

            ${this.invalid ? html`<p class="error" role="alert">${t("sim.invalid", { field: this.invalid })}</p>` : nothing}
            <div class="actions">
                <button type="button" class="ghost" @click=${() => this.emit({ house: c.house }, true)}>
                    ${t("sim.reset")}
                </button>
            </div>
        </form>`;
    }

    static override styles = css`
        :host {
            display: block;
            font: inherit;
            color: var(--vem-text);
        }
        form {
            display: grid;
            gap: 18px;
        }
        fieldset {
            margin: 0;
            padding: 0;
            border: 0;
            display: grid;
            gap: 10px;
        }
        legend {
            padding: 0;
            margin-bottom: 4px;
            font-weight: 700;
            font-size: 1.02rem;
        }
        .field {
            display: grid;
            gap: 4px;
            font-size: 0.88rem;
            color: var(--vem-text-2);
        }
        .pair {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 10px;
        }
        input[type="number"],
        select {
            font: inherit;
            font-size: 0.95rem;
            color: var(--vem-text);
            background: var(--vem-surface-2);
            border: 1px solid var(--vem-border);
            border-radius: var(--vem-radius-inner);
            padding: 9px 10px;
            min-height: 40px;
            width: 100%;
            box-sizing: border-box;
        }
        .invalid input,
        .invalid select {
            border-color: var(--vem-error);
        }
        .hint {
            margin: -4px 0 0;
            font-size: 0.82rem;
            color: var(--vem-text-3);
        }
        .checks {
            display: grid;
            gap: 6px;
            font-size: 0.88rem;
            color: var(--vem-text-2);
        }
        .check {
            display: flex;
            align-items: center;
            gap: 8px;
            color: var(--vem-text);
            font-size: 0.93rem;
        }
        .check input {
            width: 18px;
            height: 18px;
            accent-color: var(--vem-accent);
        }
        .segments {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 4px;
            padding: 4px;
            border-radius: var(--vem-radius-pill);
            background: var(--vem-surface-2);
        }
        .segments button {
            font: inherit;
            font-size: 0.84rem;
            min-height: 34px;
            border: 0;
            border-radius: var(--vem-radius-pill);
            background: transparent;
            color: var(--vem-text-2);
            cursor: pointer;
        }
        .segments button[aria-checked="true"] {
            background: var(--vem-accent);
            color: var(--vem-accent-contrast);
            font-weight: 650;
        }
        .error {
            margin: 0;
            color: var(--vem-error);
            font-size: 0.9rem;
        }
        .actions {
            display: flex;
            gap: 8px;
        }
        .ghost {
            font: inherit;
            font-size: 0.9rem;
            min-height: 40px;
            padding: 0 16px;
            border-radius: var(--vem-radius-pill);
            border: 1px solid var(--vem-border);
            background: transparent;
            color: var(--vem-text);
            cursor: pointer;
        }
        :focus-visible {
            outline: 2px solid var(--vem-accent);
            outline-offset: 2px;
        }
    `;
}

/** Grid operator names (proper nouns, as in the tariff catalog). */
export function osdName(id: string): string {
    return (
        { enea: "Enea", pge: "PGE", tauron: "Tauron", energa: "Energa", stoen: "Stoen" }[id] ?? id
    );
}

if (!customElements.get("vem-sim-bar")) customElements.define("vem-sim-bar", SimBar);
