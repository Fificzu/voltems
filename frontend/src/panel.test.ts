// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { statsResponse } from "../preview/stats-mock";
import { setNumberLocale } from "./lib/format";
import { rememberTheme } from "./lib/theme";
import type { HassLocale, HomeAssistant } from "./types/hass";
import type {
    ConfiguredPayload,
    ForecastResponse,
    PriceRow,
    PricesResponse,
    VoltemsPayload,
} from "./types/payload";
import "./voltems-panel";
import { RELOAD_GRACE_MS, type VoltemsPanel } from "./voltems-panel";

const PAYLOAD: ConfiguredPayload = {
    v: 1,
    configured: true,
    version: __VOLTEMS_VERSION__,
    status: "ok",
    issues: [],
    features: { read: true, tou: true, control: true },
    mode: "manual",
    control_enabled: false,
    battery: { capacity_kwh: 30, reserve_soc: 20, soc_min: 15 },
    state: {
        read_at: "2026-11-05T00:00:00+00:00",
        heartbeat_at: "2026-11-05T00:00:00+00:00",
        battery_soc: 72.1,
        battery_power_w: -5270.417,
        pv_power_w: 0,
        grid_power_w: 8744.75,
        load_power_w: 3272.167,
        battery_temperature_c: 28.8,
        battery_voltage_v: 54.6,
        inverter_temperature_dc_c: 25,
        inverter_temperature_ac_c: 54.4,
        pv_strings_w: [0, 0, null, null],
        grid_phases_w: [2916, 2908, 2908],
        load_phases_w: [192, 2733, 347],
        fault: null,
    },
    today: {
        since: "2026-11-04T23:00:00+00:00",
        pv_kwh: 7.3,
        load_kwh: 15.5,
        grid_import_kwh: 14,
        grid_export_kwh: 0,
        battery_charge_kwh: 13.3,
        battery_discharge_kwh: 9.3,
        source: "inverter",
    },
};

function priceRow(hour: number): PriceRow {
    const peak = hour >= 6 && hour < 21;
    const start = new Date(Date.UTC(2026, 10, 4, 23 + hour)).toISOString();
    return {
        start,
        zone: peak ? "peak" : "offpeak",
        buy_source: "catalog",
        buy_components: [{ id: "energy", pln_kwh: peak ? 0.6518 : 0.3465 }],
        buy_net_pln_kwh: peak ? 0.9705 : 0.4763,
        buy_final_pln_kwh: peak ? 1.193715 : 0.585849,
        sell_source: "rce",
        rce_pln_kwh: 0.5 + hour / 20,
        sell_final_pln_kwh: (0.5 + hour / 20) * 1.23,
        estimated: false,
        complete: true,
    };
}

const PRICES: PricesResponse = {
    day: "2026-11-05",
    revision: 1,
    rce_complete: true,
    vat_rate: 0.23,
    tariff: {
        osd: "Enea Operator",
        tariff: "G12w",
        seller: "Enea Sprzedaż",
        product: "Mój weekend",
        zones: ["peak", "offpeak"],
        verified: true,
        meter_clock: "local",
        dynamic_entity: null,
        dynamic_role: null,
    },
    sell: { multiplier: 1.23, negative_as_zero: true },
    rows: Array.from({ length: 24 }, (_, h) => priceRow(h)),
};

const FORECAST: ForecastResponse = {
    day: "2026-11-06",
    revision: 1,
    solcast: {
        status: "ok",
        last_fetch: "2026-11-05T11:05:00+00:00",
        next_update: "2026-11-05T13:00:00+00:00",
        used_today: 1,
        daily_budget: 4,
        sites: ["Dom"],
    },
    consumption: { history_days: 3, learning: true },
    accuracy: null,
    summary: {
        pv_p50: 7.88,
        pv_p10: 2.04,
        pv_p90: 19.9,
        pv_complete: true,
        load: 16.2,
        produced: null,
        remaining: null,
        realization: null,
    },
    rows: Array.from({ length: 24 }, (_, h) => ({
        start: new Date(Date.UTC(2026, 10, 5, 23 + h)).toISOString(),
        pv_p50: h >= 7 && h <= 15 ? 0.8 : 0,
        pv_p10: h >= 7 && h <= 15 ? 0.2 : 0,
        pv_p90: h >= 7 && h <= 15 ? 2 : 0,
        pv_actual: null,
        load: 0.7,
        load_actual: null,
    })),
};

const HA_PL: HassLocale = { language: "pl", number_format: "language", time_format: "24" };

function fakeHass(payload: VoltemsPayload, darkMode = true, locale = HA_PL) {
    const unsubscribe = vi.fn(async () => undefined);
    let listener: ((m: VoltemsPayload) => void) | undefined;
    /** A later message of the feed (e.g. while the entry reloads). */
    const emit = (next: VoltemsPayload) => listener?.(next);
    const subscribeMessage = vi.fn(async (cb: (m: VoltemsPayload) => void, _msg: unknown) => {
        listener = cb;
        cb(payload);
        return unsubscribe;
    });
    const hass = {
        connection: {
            subscribeMessage,
            sendMessagePromise: vi.fn(async (msg: { type: string }) =>
                msg.type === "voltems/prices/get"
                    ? PRICES
                    : msg.type === "voltems/forecast/get"
                      ? FORECAST
                      : msg.type === "voltems/stats/get"
                        ? statsResponse("day", "2026-11-05")
                        : msg.type === "voltems/settings/battery"
                          ? { saved: true, errors: {} }
                          : undefined,
            ),
        },
        config: { time_zone: "Europe/Warsaw" },
        connected: true,
        language: locale.language,
        locale,
        themes: { darkMode },
    } as unknown as HomeAssistant;
    return { hass, subscribeMessage, unsubscribe, emit };
}

/** Text of an element including all nested shadow roots. */
function deepText(node: Node): string {
    let text = "";
    const walk = (n: Node) => {
        if (n.nodeType === Node.TEXT_NODE) text += n.textContent ?? "";
        if (n instanceof Element && n.shadowRoot) n.shadowRoot.childNodes.forEach(walk);
        n.childNodes.forEach(walk);
    };
    walk(node);
    return text.replace(/\s+/g, " ").replace(/ | /g, " ");
}

function deepQuery<T extends Element>(root: Element, selector: string): T | null {
    const found = root.shadowRoot?.querySelector<T>(selector) ?? root.querySelector<T>(selector);
    if (found) return found;
    for (const el of root.shadowRoot?.querySelectorAll("*") ?? []) {
        const inner = deepQuery<T>(el, selector);
        if (inner) return inner;
    }
    return null;
}

async function settle(el: Element): Promise<void> {
    for (let i = 0; i < 6; i++) {
        await (el as unknown as { updateComplete: Promise<unknown> }).updateComplete;
        await new Promise((r) => setTimeout(r, 0));
    }
}

async function mount(
    payload: VoltemsPayload,
    opts: { narrow?: boolean; path?: string; darkMode?: boolean; locale?: HassLocale } = {},
) {
    const el = document.createElement("voltems-panel") as VoltemsPanel;
    const fake = fakeHass(payload, opts.darkMode ?? true, opts.locale ?? HA_PL);
    el.hass = fake.hass;
    el.narrow = opts.narrow ?? true;
    el.route = { prefix: "/voltems", path: opts.path ?? "" };
    el.panel = {
        component_name: "custom",
        url_path: "voltems",
        title: "VoltEMS",
        config: { version: __VOLTEMS_VERSION__, dev: false },
    };
    document.body.appendChild(el);
    await settle(el);
    return { el, ...fake };
}

describe("voltems-panel", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });
    afterEach(() => {
        vi.restoreAllMocks();
    });

    it("subscribes once and renders the status screen from the payload", async () => {
        const { el, subscribeMessage } = await mount(PAYLOAD);
        expect(subscribeMessage).toHaveBeenCalledTimes(1);
        expect(subscribeMessage.mock.calls[0]?.[1]).toEqual({ type: "voltems/subscribe" });

        const text = deepText(el);
        expect(text).toContain("Dane OK");
        expect(text).toContain("Sterowanie: wył.");
        expect(text).toContain("8,74 kW"); // grid import
        expect(text).toContain("72 %"); // SOC ring
        expect(text).toContain("Do pełna");
        expect(text).toContain("1 h 35 min"); // 30 kWh × 27.9 % at 5.27 kW = 95 min
        expect(text).toContain("15,5"); // today's load
        expect(text).not.toContain("Odśwież stronę"); // bundle and backend versions match
    });

    it("shows dashes and a banner instead of zeros when data is unavailable", async () => {
        const { el } = await mount({
            ...PAYLOAD,
            status: "data_unavailable",
            state: null,
            today: null,
            issues: ["field_status:battery_soc:unavailable"],
        });
        const text = deepText(el);
        expect(text).toContain("Część danych z falownika jest niedostępna");
        expect(text).toContain("—");
        expect(text).not.toContain("0 W");
    });

    it("shows only the setup screen until the inverter, battery and tariff are set", async () => {
        const noInverter = await mount({
            v: 1,
            configured: false,
            setup: { inverter: false, battery: false, tariff: false, installation: false },
        });
        expect(deepText(noInverter.el)).toContain("Najpierw zmapuj falownik");
        expect(deepQuery(noInverter.el, "voltems-dock")).toBeNull();
        noInverter.el.remove();

        const mapped = await mount({
            v: 1,
            configured: false,
            setup: { inverter: true, battery: false, tariff: false, installation: false },
        });
        expect(deepText(mapped.el)).toContain("Konfiguracja VoltEMS");
        expect(deepQuery(mapped.el, "voltems-settings-battery")).not.toBeNull();
        expect(deepQuery(mapped.el, "voltems-settings-tariff")).not.toBeNull();
        expect(deepText(mapped.el)).toContain("Podłączenie odbiorów domu");
        expect(deepQuery(mapped.el, "voltems-dock")).toBeNull();
    });

    it("after the last required step setup stays until the user opens the panel (10.12)", async () => {
        // The optional PV forecast was the last card: saving the load connection switched to the
        // panel before it could be filled.
        const { el, emit } = await mount({
            v: 1,
            configured: false,
            setup: { inverter: true, battery: true, tariff: true, installation: false },
        });
        emit(PAYLOAD); // the last required step saved: configured
        await settle(el);
        expect(deepText(el)).toContain("Gotowe");
        expect(deepQuery(el, "voltems-settings-forecast")).not.toBeNull();
        expect(deepQuery(el, "voltems-dock")).toBeNull();

        const open = [
            ...(deepQuery(el, "voltems-view-setup")?.shadowRoot?.querySelectorAll("button") ?? []),
        ].find((b) => b.textContent?.includes("Przejdź do VoltEMS"));
        expect(open).toBeDefined();
        open?.click();
        await settle(el);
        expect(deepQuery(el, "voltems-view-setup")).toBeNull();
        expect(deepQuery(el, "voltems-dock")).not.toBeNull();
    });

    it("setup: sticky progress in quarters, the save result next to the button (10.12)", async () => {
        const { el } = await mount({
            v: 1,
            configured: false,
            setup: { inverter: true, battery: true, tariff: false, installation: false },
        });
        expect(deepText(el)).toContain("Konfiguracja: 50%");
        expect(deepText(el)).toContain("2 z 4 kroków");
        expect(deepText(el)).toContain("Prognoza PV · opcjonalnie");

        deepQuery(el, "voltems-settings-battery")?.dispatchEvent(
            new CustomEvent("save", { detail: { capacity_kwh: 30, reserve_soc: 20 } }),
        );
        await settle(el);
        const status =
            deepQuery(el, "voltems-settings-battery voltems-save-status") ??
            deepQuery(deepQuery(el, "voltems-settings-battery") as Element, "voltems-save-status");
        expect(status?.getAttribute("status")).toBe("saved");
        expect(deepText(el)).toContain("Zapisano");
        expect(deepText(el)).not.toContain("Zapisano. VoltEMS"); // no message at the top any more
    });

    it("settings: the save result is next to the button, not at the top (10.12)", async () => {
        const { el } = await mount(PAYLOAD, { path: "/settings/battery" });
        const form = deepQuery(el, "voltems-settings-battery");
        expect(form).not.toBeNull();
        form?.dispatchEvent(
            new CustomEvent("save", { detail: { capacity_kwh: 30, reserve_soc: 20 } }),
        );
        await settle(el);
        const status = deepQuery(form as Element, "voltems-save-status");
        expect(status?.getAttribute("status")).toBe("saved");
        expect(
            deepQuery(el, "voltems-view-settings")?.shadowRoot?.querySelector(".note.ok"),
        ).toBeNull();
    });

    it("a configured panel opens straight away, without the setup screen", async () => {
        const { el } = await mount(PAYLOAD);
        expect(deepQuery(el, "voltems-view-setup")).toBeNull();
        expect(deepQuery(el, "voltems-dock")).not.toBeNull();
    });

    it("a save's entry reload keeps the screen; only a lasting unload shows (10.12)", async () => {
        // Every save reloads the integration: the feed briefly says no entry is loaded. The
        // setup screen used to turn into "connecting" and back, jumping to the top of the page.
        const setup = { inverter: true, battery: true, tariff: false, installation: false };
        const { el, emit } = await mount({ v: 1, configured: false, setup });
        const battery = deepQuery(el, "voltems-settings-battery");
        expect(battery).not.toBeNull();
        vi.useFakeTimers();
        try {
            emit({ v: 1, configured: false, setup: null });
            await el.updateComplete;
            expect(deepQuery(el, "voltems-settings-battery")).toBe(battery); // the same form
            emit({ v: 1, configured: false, setup: { ...setup, tariff: true } });
            await el.updateComplete;
            vi.advanceTimersByTime(RELOAD_GRACE_MS);
            await el.updateComplete;
            expect(deepQuery(el, "voltems-settings-battery")).toBe(battery); // reload done

            emit({ v: 1, configured: false, setup: null }); // and this time it stays unloaded
            vi.advanceTimersByTime(RELOAD_GRACE_MS);
            await el.updateComplete;
            expect(deepText(el)).toContain("Łączenie");
        } finally {
            vi.useRealTimers();
        }
    });

    it("follows HA's light theme", async () => {
        const { el } = await mount(PAYLOAD, { darkMode: false });
        expect(el.getAttribute("theme")).toBe("light");
    });

    it("a theme chosen in VoltEMS overrides HA's and applies at once (D-142)", async () => {
        localStorage.setItem("voltems.theme", "light");
        const { el } = await mount(PAYLOAD, { darkMode: true });
        expect(el.getAttribute("theme")).toBe("light");
        rememberTheme("auto");
        await el.updateComplete;
        expect(el.getAttribute("theme")).toBe("dark");
        expect(localStorage.getItem("voltems.theme")).toBeNull();
        rememberTheme("dark");
        el.hass = { ...el.hass, themes: { darkMode: false } } as HomeAssistant;
        await el.updateComplete;
        expect(el.getAttribute("theme")).toBe("dark");
        localStorage.removeItem("voltems.theme");
    });

    it("phone: compact dock, 'more' opens the sheet, other items navigate", async () => {
        const push = vi.spyOn(window.history, "pushState");
        const { el } = await mount(PAYLOAD, { narrow: true });
        const dock = deepQuery<HTMLElement>(el, "voltems-dock");
        expect(dock?.hasAttribute("compact")).toBe(true);
        const buttons = dock?.shadowRoot?.querySelectorAll("button") ?? [];
        expect(buttons.length).toBe(5);

        const replace = vi.spyOn(window.history, "replaceState");
        (buttons[4] as HTMLButtonElement).click(); // more
        await settle(el);
        expect(deepQuery(el, "voltems-overlay[open]")).not.toBeNull();
        // The sheet's own history entry: back closes it (review 20.12, 5.4).
        expect(push).toHaveBeenCalledWith(
            { voltemsOverlay: expect.any(Number) },
            "",
            location.href,
        );

        // Navigating from the open sheet replaces its entry instead of stacking on it.
        (buttons[1] as HTMLButtonElement).click(); // prices
        expect(replace).toHaveBeenCalledWith(null, "", "/voltems/prices");
        await settle(el);
        expect(deepQuery(el, "voltems-overlay[open]")).toBeNull();

        (buttons[2] as HTMLButtonElement).click(); // schedule: no sheet, a new entry
        expect(push).toHaveBeenCalledWith(null, "", "/voltems/schedule");
    });

    it("watches the header again after the panel comes back (review 20.12, 5.11)", async () => {
        const { el } = await mount(PAYLOAD);
        const observer = (el as unknown as { headerObserver: ResizeObserver }).headerObserver;
        const observe = vi.spyOn(observer, "observe");
        el.remove();
        document.body.appendChild(el);
        await settle(el);
        expect(observe).toHaveBeenCalledWith(deepQuery(el, "voltems-header"));
    });

    it("desktop: the same dock with all seven views, no side column", async () => {
        const { el } = await mount(PAYLOAD, { narrow: false });
        const dock = deepQuery<HTMLElement>(el, "voltems-dock");
        expect(dock?.hasAttribute("compact")).toBe(false);
        expect(dock?.shadowRoot?.querySelectorAll("button").length).toBe(7);
        expect(deepQuery(el, "aside")).toBeNull();
    });

    it("stats: fetches the day and shows tiles, chart, hour details on tap", async () => {
        localStorage.clear();
        const { el, hass } = await mount(PAYLOAD, { path: "/stats" });
        expect(hass.connection.sendMessagePromise).toHaveBeenCalledWith({
            type: "voltems/stats/get",
            period: "day",
        });
        const text = deepText(el);
        expect(text).toContain("Sprzedaż");
        expect(text).toContain("Bilans");
        expect(text).toContain("czw., 5 lis 2026");
        expect(deepQuery(el, "voltems-stats-chart")).not.toBeNull();
        const chart = deepQuery<HTMLElement>(el, "voltems-stats-chart");
        chart?.dispatchEvent(
            new CustomEvent("bucket-select", {
                detail: { index: 17 },
                bubbles: true,
                composed: true,
            }),
        );
        await settle(el);
        expect(deepText(el)).toContain("17:00-18:00");
    });

    it("HA in English: dates and numbers stay Polish, an explicit number format wins (D-143)", async () => {
        localStorage.clear();
        const en = { language: "en", number_format: "language", time_format: "24" };
        const { el } = await mount(PAYLOAD, { path: "/stats", locale: en });
        const text = deepText(el);
        expect(text).toContain("czw., 5 lis 2026");
        expect(text).not.toContain("Thu");
        expect(text).toMatch(/\d,\d{2} zł/);
        document.body.innerHTML = "";
        const dot = { ...en, number_format: "comma_decimal" };
        const explicit = await mount(PAYLOAD, { path: "/stats", locale: dot });
        const shown = deepText(explicit.el);
        expect(shown).toContain("czw., 5 lis 2026");
        expect(shown).toMatch(/\d\.\d{2} zł/);
        setNumberLocale("pl-PL");
    });

    it("prices: fetches today's rows and renders tiles, chart and table", async () => {
        const { el, hass } = await mount(PAYLOAD, { path: "/prices" });
        expect(hass.connection.sendMessagePromise).toHaveBeenCalledWith({
            type: "voltems/prices/get",
            day: "today",
        });
        const text = deepText(el);
        expect(text).toContain("G12w · Mój weekend");
        expect(text).toContain("Ceny godzinowe");
        expect(text).toContain("Średnia sprzedaż");
        const table = deepQuery<HTMLElement>(el, "voltems-prices-table");
        expect(table?.shadowRoot?.querySelectorAll("tbody tr")).toHaveLength(24);
    });

    it("prices: tapping an hour opens the breakdown", async () => {
        const { el } = await mount(PAYLOAD, { path: "/prices" });
        const table = deepQuery<HTMLElement>(el, "voltems-prices-table");
        table?.shadowRoot?.querySelectorAll<HTMLElement>("tbody tr")[10]?.click();
        await settle(el);
        const text = deepText(el);
        expect(text).toContain("Szczegóły ceny");
        expect(text).toContain("10:00-11:00");
        expect(text).toContain("1,1937 zł/kWh");
    });

    it("prices: chart is the default view, the list choice is remembered", async () => {
        localStorage.removeItem("voltems.prices.view");
        const { el } = await mount(PAYLOAD, { path: "/prices" });
        expect(deepQuery(el, "voltems-price-chart")).not.toBeNull();
        expect(deepQuery(el, "voltems-prices-ribbon")).toBeNull();

        const toggle = deepQuery<HTMLElement>(el, "voltems-segmented[small]");
        toggle?.shadowRoot?.querySelectorAll<HTMLElement>("button")[1]?.click();
        await settle(el);
        expect(deepQuery(el, "voltems-prices-ribbon")).not.toBeNull();
        expect(deepQuery(el, "voltems-price-chart")).toBeNull();
        expect(localStorage.getItem("voltems.prices.view")).toBe("list");
        localStorage.removeItem("voltems.prices.view");
    });

    it("forecast: shows the day total, learning note, chart and the source", async () => {
        const { el, hass } = await mount(PAYLOAD, { path: "/forecast" });
        expect(hass.connection.sendMessagePromise).toHaveBeenCalledWith({
            type: "voltems/forecast/get",
            day: "today",
        });
        const text = deepText(el);
        expect(text).toContain("7,88 kWh");
        expect(text).toContain("Prognoza na dziś");
        expect(text).toContain("Realizacja do teraz");
        expect(text).toContain("Uczę się zużycia (3 dni danych)");
        expect(text).toContain("Źródło prognozy");
        expect(text).toContain("1 / 4");
        expect(deepQuery(el, "voltems-forecast-chart")).not.toBeNull();
    });

    it("today card shows approximate PLN when available", async () => {
        const { el } = await mount({
            ...PAYLOAD,
            prices: {
                revision: 1,
                tariff_configured: true,
                now: null,
                today_money: {
                    bought_pln: 8.21,
                    sold_pln: 3.95,
                    balance_pln: -4.26,
                    bought_kwh: 11.4,
                    sold_kwh: 2.3,
                    complete: true,
                },
            },
        });
        const text = deepText(el);
        expect(text).toContain("≈ 8,21 zł");
        expect(text).toContain("≈ −4,26 zł");
    });

    it("lists data issues in the modal", async () => {
        const { el } = await mount({
            ...PAYLOAD,
            status: "data_unavailable",
            issues: ["field_status:battery_soc:unavailable", "stale"],
        });
        el.issuesOpen = true;
        await settle(el);
        const text = deepText(el);
        expect(text).toContain("SOC baterii: encja niedostępna");
        expect(text).toContain("Brak nowych danych z falownika od ponad 2 minut");
    });

    it("unsubscribes when removed", async () => {
        const { el, unsubscribe } = await mount(PAYLOAD);
        el.remove();
        await new Promise((r) => setTimeout(r, 0));
        expect(unsubscribe).toHaveBeenCalledTimes(1);
    });
});
