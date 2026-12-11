import { html, LitElement, nothing } from "lit";
import "../components/voltems-segmented";
import { defineOnce } from "../define";
import "../components/voltems-save-status";
import type { SaveStatus } from "../components/voltems-save-status";
import { t } from "../i18n/i18n";
import { controls } from "../styles/controls";
import type { DynamicCandidate, ProductOption, SettingsView } from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import { parseNumber } from "./settings-battery";
import { settingsForm } from "./settings-form";

export interface TariffDraft {
    osd: string;
    product: string;
    meter_clock: string;
    sell: { multiplier: number; negative_as_zero: boolean };
    dynamic: { entity_id: string | null; role: string };
}

/** Product label like in the options flow: 'Enea · G12w "Taryfa ..."' (+ unverified). */
export function productLabel(p: ProductOption): string {
    const label = `${p.seller} · ${p.tariff} "${p.product}"`;
    return p.verified ? label : `${label} (${t("settings.tariff.unverified")})`;
}

type BuyMode = "catalog" | "dynamic";

/** A sell price sensor (e.g. sensor.pstryk_json_sell): listed last and marked, not for BUY. */
export function isSellSensor(c: DynamicCandidate): boolean {
    return /(^|[._])(sell|sprzedaz)([._]|$)/i.test(c.entity_id);
}

/** Buy sensors first, then sell sensors, each by name. */
export function sortCandidates(candidates: readonly DynamicCandidate[]): DynamicCandidate[] {
    return [...candidates].sort(
        (a, b) => Number(isSellSensor(a)) - Number(isSellSensor(b)) || a.name.localeCompare(b.name),
    );
}

/** "Pstryk Json Buy (sensor.pstryk_json_buy)", sell sensors with a warning. */
export function candidateLabel(c: DynamicCandidate): string {
    const label = `${c.name} (${c.entity_id})`;
    return isSellSensor(c) ? `${label} - ${t("settings.tariff.dynamic_sell")}` : label;
}

/**
 * Tariff (OSD -> seller product, meter clock) with the sell rule in "Advanced"; fires `save`.
 * Reads the product list and the price sensors on its own.
 * Buy price (17.11): "seller's price list" or "dynamic price" (e.g. Pstryk, D-056). With a
 * dynamic price the seller does not matter, so only the distribution tariff is chosen (the
 * first product of that tariff is saved: it gives the zones and the distribution fees) and the
 * price sensor is required.
 */
export class VoltemsSettingsTariff extends LitElement {
    static override properties = {
        hass: { attribute: false },
        view: { attribute: false },
        errors: { attribute: false },
        busy: { type: Boolean },
        status: {},
        draft: { state: true },
        products: { state: true },
        candidates: { state: true },
        mode: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare view: SettingsView | undefined;
    declare errors: Record<string, string>;
    declare busy: boolean;
    /** Result of the last save, shown left of the button (setup screen). */
    declare status: SaveStatus;
    declare draft: TariffDraft | undefined;
    declare products: ProductOption[] | undefined;
    declare candidates: DynamicCandidate[];
    declare mode: BuyMode;

    private productsFor = "";

    constructor() {
        super();
        this.hass = undefined;
        this.view = undefined;
        this.errors = {};
        this.busy = false;
        this.status = "";
        this.draft = undefined;
        this.products = undefined;
        this.candidates = [];
        this.mode = "catalog";
    }

    protected override willUpdate(changed: Map<string, unknown>): void {
        const v = this.view;
        if (changed.has("view") && v) {
            this.draft = {
                osd: v.tariff?.osd ?? v.osds[0]?.id ?? "",
                product: v.tariff?.product ?? "",
                meter_clock: v.tariff?.meter_clock ?? v.meter_clocks[0] ?? "local",
                sell: { ...v.sell },
                dynamic: {
                    entity_id: v.dynamic?.entity_id ?? null,
                    role: v.dynamic?.role ?? v.roles[0] ?? "all_in",
                },
            };
            this.mode = v.dynamic?.entity_id ? "dynamic" : "catalog";
            void this.loadCandidates();
        }
        if (this.draft && this.draft.osd !== this.productsFor)
            void this.loadProducts(this.draft.osd);
    }

    private async loadProducts(osd: string): Promise<void> {
        this.productsFor = osd;
        this.products = undefined;
        try {
            const products = await this.hass?.connection.sendMessagePromise<ProductOption[]>({
                type: "voltems/settings/products",
                osd,
            });
            if (osd === this.productsFor) this.products = products ?? [];
        } catch (err) {
            console.error("[voltems] settings/products failed", err);
            this.products = [];
        }
    }

    private async loadCandidates(): Promise<void> {
        try {
            this.candidates =
                (await this.hass?.connection.sendMessagePromise<DynamicCandidate[]>({
                    type: "voltems/settings/dynamic_candidates",
                })) ?? [];
        } catch (err) {
            console.error("[voltems] settings/dynamic_candidates failed", err);
        }
    }

    private patch(changes: Partial<TariffDraft>): void {
        if (this.draft) this.draft = { ...this.draft, ...changes };
    }

    private setMode(mode: BuyMode): void {
        this.mode = mode;
        const d = this.draft;
        if (d && mode === "catalog") this.patch({ dynamic: { ...d.dynamic, entity_id: null } });
    }

    /** Dynamic price: one option per distribution tariff (its first product). */
    private tariffOptions(products: ProductOption[]): ProductOption[] {
        const seen = new Set<string>();
        return products.filter((p) => !seen.has(p.tariff) && seen.add(p.tariff));
    }

    private save(): void {
        this.dispatchEvent(
            new CustomEvent("save", { detail: this.draft, bubbles: true, composed: true }),
        );
    }

    private tariffOf(product: string, products: ProductOption[] | undefined): string | undefined {
        return products?.find((p) => p.value === product)?.tariff;
    }

    private renderProduct(d: TariffDraft, products: ProductOption[] | undefined, known: boolean) {
        return html`<label class="stacked">
            <span>${t("settings.tariff.product")}</span>
            <select
                ?disabled=${!products}
                @change=${(e: Event) => this.patch({ product: (e.target as HTMLSelectElement).value })}
            >
                ${!known ? html`<option value="" selected disabled>${t(products ? "settings.tariff.choose" : "settings.tariff.loading")}</option>` : nothing}
                ${(products ?? []).map(
                    (p) =>
                        html`<option value=${p.value} ?selected=${p.value === d.product}>${productLabel(p)}</option>`,
                )}
            </select>
            <span class="hint">${t("settings.tariff.product_hint")}</span>
        </label>`;
    }

    private renderDynamic(d: TariffDraft, products: ProductOption[] | undefined, known: boolean) {
        const v = this.view;
        const tariff = this.tariffOf(d.product, products);
        return html`<label class="stacked">
                <span>${t("settings.tariff.distribution")}</span>
                <select
                    ?disabled=${!products}
                    @change=${(e: Event) => this.patch({ product: (e.target as HTMLSelectElement).value })}
                >
                    ${!known ? html`<option value="" selected disabled>${t(products ? "settings.tariff.choose" : "settings.tariff.loading")}</option>` : nothing}
                    ${this.tariffOptions(products ?? []).map(
                        (p) =>
                            html`<option value=${p.value} ?selected=${p.tariff === tariff}>${p.tariff}</option>`,
                    )}
                </select>
                <span class="hint">${t("settings.tariff.distribution_hint")}</span>
            </label>
            <label class="stacked">
                <span>${t("settings.tariff.dynamic")}</span>
                ${
                    this.candidates.length
                        ? html`<select
                              @change=${(e: Event) => {
                                  const value = (e.target as HTMLSelectElement).value;
                                  this.patch({
                                      dynamic: {
                                          ...d.dynamic,
                                          entity_id: value === "" ? null : value,
                                      },
                                  });
                              }}
                          >
                              <option value="" disabled ?selected=${!d.dynamic.entity_id}>${t("settings.tariff.dynamic_choose")}</option>
                              ${sortCandidates(this.candidates).map(
                                  (c) =>
                                      html`<option value=${c.entity_id} ?selected=${c.entity_id === d.dynamic.entity_id}>${candidateLabel(c)}</option>`,
                              )}
                          </select>
                          <span class="hint">${t("settings.tariff.dynamic_hint")}</span>`
                        : html`<span class="note warn">${t("settings.tariff.dynamic_empty")}</span>`
                }
                ${this.errors.dynamic ? html`<span class="error">${t(`settings.errors.${this.errors.dynamic}`)}</span>` : nothing}
            </label>
            ${
                d.dynamic.entity_id && v
                    ? html`<label class="stacked">
                          <span>${t("settings.tariff.role")}</span>
                          <select
                              @change=${(e: Event) =>
                                  this.patch({
                                      dynamic: {
                                          ...d.dynamic,
                                          role: (e.target as HTMLSelectElement).value,
                                      },
                                  })}
                          >
                              ${v.roles.map(
                                  (r) =>
                                      html`<option value=${r} ?selected=${r === d.dynamic.role}>${t(`settings.tariff.roles.${r}`)}</option>`,
                              )}
                          </select>
                      </label>`
                    : nothing
            }`;
    }

    override render() {
        const v = this.view;
        const d = this.draft;
        if (!v || !d) return nothing;
        const products = this.products;
        const dynamic = this.mode === "dynamic";
        const known = dynamic
            ? (products ?? []).some((p) => p.tariff === this.tariffOf(d.product, products))
            : (products?.some((p) => p.value === d.product) ?? false);
        const ready = known && (!dynamic || Boolean(d.dynamic.entity_id));
        return html`<p class="intro">${t("settings.tariff.intro")}</p>
            <label class="stacked">
                <span>${t("settings.tariff.osd")}</span>
                <select
                    @change=${(e: Event) =>
                        this.patch({ osd: (e.target as HTMLSelectElement).value, product: "" })}
                >
                    ${v.osds.map((o) => html`<option value=${o.id} ?selected=${o.id === d.osd}>${o.name}</option>`)}
                </select>
            </label>
            <div class="stacked">
                <span>${t("settings.tariff.buy_mode")}</span>
                <voltems-segmented
                    small
                    .label=${t("settings.tariff.buy_mode")}
                    .options=${[
                        { value: "catalog", label: t("settings.tariff.buy_mode_catalog") },
                        { value: "dynamic", label: t("settings.tariff.buy_mode_dynamic") },
                    ]}
                    .value=${this.mode}
                    @value-changed=${(e: CustomEvent<{ value: BuyMode }>) => this.setMode(e.detail.value)}
                ></voltems-segmented>
            </div>
            ${dynamic ? this.renderDynamic(d, products, known) : this.renderProduct(d, products, known)}
            <label class="stacked">
                <span>${t("settings.tariff.meter_clock")}</span>
                <select
                    @change=${(e: Event) => this.patch({ meter_clock: (e.target as HTMLSelectElement).value })}
                >
                    ${v.meter_clocks.map(
                        (c) =>
                            html`<option value=${c} ?selected=${c === d.meter_clock}>${t(`settings.tariff.clock.${c}`)}</option>`,
                    )}
                </select>
                <span class="hint">${t("settings.tariff.meter_clock_hint")}</span>
            </label>
            <details>
                <summary>${t("settings.tariff.advanced")}</summary>
                <label class="field">
                    <span>${t("settings.tariff.multiplier")}<span class="hint">${t("settings.tariff.multiplier_hint")}</span></span>
                    <span class="num">
                        <input
                            type="text"
                            inputmode="decimal"
                            .value=${String(d.sell.multiplier).replace(".", ",")}
                            @change=${(e: Event) => {
                                const n = parseNumber((e.target as HTMLInputElement).value);
                                if (n !== null) this.patch({ sell: { ...d.sell, multiplier: n } });
                            }}
                        />
                        <span class="unit">×</span>
                    </span>
                </label>
                <label class="field">
                    <span>${t("settings.tariff.negative_as_zero")}<span class="hint">${t("settings.tariff.negative_as_zero_hint")}</span></span>
                    <input
                        type="checkbox"
                        .checked=${d.sell.negative_as_zero}
                        @change=${(e: Event) =>
                            this.patch({
                                sell: {
                                    ...d.sell,
                                    negative_as_zero: (e.target as HTMLInputElement).checked,
                                },
                            })}
                    />
                </label>
            </details>
            ${this.errors.base ? html`<p class="note error">${t(`settings.errors.${this.errors.base}`)}</p>` : nothing}
            <div class="actions end">
                <voltems-save-status .status=${this.status}></voltems-save-status>
                <button type="button" class="btn primary" ?disabled=${this.busy || !ready} @click=${this.save}>
                    ${t("settings.save")}
                </button>
            </div>`;
    }

    static override styles = [controls, settingsForm];
}

defineOnce("voltems-settings-tariff", VoltemsSettingsTariff);
