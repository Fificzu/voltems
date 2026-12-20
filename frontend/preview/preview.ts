/**
 * Local UI preview without Home Assistant: `npm run preview:ui`, then open
 * http://localhost:5173/preview/?scenario=night&narrow=1&theme=dark
 * Scenarios use realistic numbers (night: a capture of 4.11.2026).
 */
import type {
    ConfiguredPayload,
    ExecutionView,
    ForecastResponse,
    ForecastRow,
    PriceRow,
    PricesResponse,
    StatsPeriod,
    VoltemsPayload,
} from "../src/types/payload";
import { createFakeHass, mountPanel } from "./fake-hass";
import { ScheduleMock } from "./schedule-mock";
import { SettingsMock } from "./settings-mock";
import { statsResponse } from "./stats-mock";

const base: ConfiguredPayload = {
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
        read_at: new Date().toISOString(),
        heartbeat_at: new Date().toISOString(),
        battery_soc: 72.1,
        battery_power_w: -5270.4,
        pv_power_w: 0,
        grid_power_w: 8744.8,
        load_power_w: 3272.2,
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
        since: new Date().toISOString(),
        pv_kwh: 7.3,
        load_kwh: 15.5,
        grid_import_kwh: 14,
        grid_export_kwh: 0,
        battery_charge_kwh: 13.3,
        battery_discharge_kwh: 9.3,
        source: "inverter",
    },
};

// Enea G12w and the real hourly SELL of 5.11.2026 (local 00:00..23:00).
const SELL_5_11 = [
    1.126, 1.074, 0.986, 0.977, 0.997, 1.138, 1.685, 1.829, 1.595, 1.062, 0.698, 0.568, 0.577,
    0.813, 1.392, 2.105, 2.07, 1.959, 1.889, 1.956, 1.87, 1.602, 1.365, 1.1,
];
const G12W = {
    peak: [0.6518, 0.005, 0.2702, 0.0332, 0.0073, 0.003],
    offpeak: [0.3465, 0.005, 0.0813, 0.0332, 0.0073, 0.003],
};
const COMPONENTS = ["energy", "excise", "network", "quality", "oze", "cogeneration"];

function priceRows(dayOffset: number, withSell: boolean): PriceRow[] {
    const midnight = new Date();
    midnight.setHours(0, 0, 0, 0);
    midnight.setDate(midnight.getDate() + dayOffset);
    const weekend = midnight.getDay() === 0 || midnight.getDay() === 6;
    return SELL_5_11.map((sell, hour) => {
        const start = new Date(midnight.getTime() + hour * 3_600_000);
        const zone = !weekend && hour >= 6 && hour < 21 ? "peak" : "offpeak";
        const parts = G12W[zone];
        const net = parts.reduce((a, b) => a + b, 0);
        return {
            start: start.toISOString(),
            zone,
            buy_source: "catalog",
            buy_components: COMPONENTS.map((id, i) => ({ id, pln_kwh: parts[i] ?? 0 })),
            buy_net_pln_kwh: net,
            buy_final_pln_kwh: net * 1.23,
            sell_source: withSell ? "rce" : null,
            rce_pln_kwh: withSell ? sell / 1.23 : null,
            sell_final_pln_kwh: withSell ? sell : null,
            estimated: false,
            complete: withSell,
        };
    });
}

function pricesResponse(day: string): PricesResponse {
    const tomorrow = day === "tomorrow";
    const noTariff = params.get("tariff") === "none";
    const rows = priceRows(tomorrow ? 1 : 0, !tomorrow).map((r) =>
        noTariff
            ? {
                  ...r,
                  zone: null,
                  buy_source: null,
                  buy_components: [],
                  buy_net_pln_kwh: null,
                  buy_final_pln_kwh: null,
              }
            : r,
    );
    return {
        day,
        revision: 1,
        rce_complete: !tomorrow,
        vat_rate: 0.23,
        tariff: noTariff
            ? null
            : {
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
        rows,
    };
}

// Bell-shaped November day (p50 peak ~2 kWh at noon), actual for past hours, flat-ish consumption.
function forecastResponse(day: string): ForecastResponse {
    const tomorrow = day === "tomorrow";
    const noSolcast = params.get("solcast") === "none";
    const midnight = new Date();
    midnight.setHours(0, 0, 0, 0);
    midnight.setDate(midnight.getDate() + (tomorrow ? 1 : 0));
    const nowHour = new Date().getHours();
    const rows: ForecastRow[] = Array.from({ length: 24 }, (_, hour) => {
        const sun = hour >= 7 && hour <= 16 ? Math.sin(((hour - 6.5) / 10.5) * Math.PI) : 0;
        const p50 = noSolcast ? null : Math.round(sun * (tomorrow ? 1.6 : 2.1) * 1000) / 1000;
        const past = !tomorrow && hour < nowHour;
        return {
            start: new Date(midnight.getTime() + hour * 3_600_000).toISOString(),
            pv_p50: p50,
            pv_p10: p50 === null ? null : p50 * 0.45,
            pv_p90: p50 === null ? null : p50 * 1.35,
            pv_actual: past ? sun * 1.8 : null,
            load: hour >= 17 && hour <= 21 ? 1.1 : hour < 6 ? 0.45 : 0.7,
            load_actual: past ? 0.7 : null,
        };
    });
    const sum = (k: keyof ForecastRow) =>
        rows.reduce((a, r) => a + ((r[k] as number | null) ?? 0), 0);
    return {
        day,
        revision: 1,
        solcast: noSolcast
            ? null
            : {
                  status: "ok",
                  last_fetch: new Date(Date.now() - 50 * 60_000).toISOString(),
                  next_update: new Date(Date.now() + 70 * 60_000).toISOString(),
                  used_today: 2,
                  daily_budget: 4,
                  sites: ["Dom"],
              },
        consumption: {
            history_days: 28,
            learning: false,
            full_days: 28,
            model: "v3",
            heating: true,
            temperature_source: "sensor.ariston_outside_temp",
            temperature_days: 28,
            temperature_needed: 14,
            open_meteo: false,
            accuracy: 0.87,
        },
        accuracy: noSolcast ? null : 0.93,
        summary: {
            pv_p50: noSolcast ? null : sum("pv_p50"),
            pv_p10: noSolcast ? null : sum("pv_p10"),
            pv_p90: noSolcast ? null : sum("pv_p90"),
            pv_complete: !noSolcast,
            load: sum("load"),
            produced: tomorrow ? null : sum("pv_actual"),
            remaining:
                tomorrow || noSolcast
                    ? null
                    : rows.slice(nowHour).reduce((a, r) => a + (r.pv_p50 ?? 0), 0),
            realization: tomorrow || noSolcast ? null : 0.86,
            expected_so_far: tomorrow || noSolcast ? null : (sum("pv_actual") ?? 0) / 0.86,
        },
        rows,
    };
}

const params = new URLSearchParams(location.search);
const todayRows = priceRows(0, true);
base.forecast = { revision: 1, configured: true };
base.prices = {
    revision: 1,
    tariff_configured: true,
    now: todayRows[new Date().getHours()] ?? null,
    today_money: {
        bought_pln: 8.21,
        sold_pln: 3.95,
        balance_pln: -4.26,
        bought_kwh: 11.4,
        sold_kwh: 2.3,
        complete: true,
    },
};

const scenarios: Record<string, VoltemsPayload> = {
    night: base,
    sunny: {
        ...base,
        state: base.state && {
            ...base.state,
            battery_soc: 64,
            battery_power_w: -2100,
            pv_power_w: 7820,
            grid_power_w: -4980,
            load_power_w: 740,
        },
        today: base.today && {
            ...base.today,
            pv_kwh: 28.8,
            grid_export_kwh: 13.6,
            grid_import_kwh: 0.4,
        },
    },
    cloudy: {
        ...base,
        state: base.state && {
            ...base.state,
            battery_soc: 48,
            battery_power_w: 1500,
            pv_power_w: 800,
            grid_power_w: 700,
            load_power_w: 3000,
        },
    },
    sell: {
        ...base,
        state: base.state && {
            ...base.state,
            battery_soc: 85,
            battery_power_w: 5000,
            pv_power_w: 1200,
            grid_power_w: -5100,
            load_power_w: 1100,
        },
    },
    unavailable: {
        ...base,
        status: "data_unavailable",
        issues: ["field_status:battery_soc:unavailable", "field_status:pv_energy:unavailable"],
        state: null,
        today: null,
    },
    mapping: {
        ...base,
        status: "mapping_error",
        issues: ["field_status:battery_soc:wrong_domain"],
        state: null,
    },
    unconfigured: {
        v: 1,
        configured: false,
        setup: { inverter: true, battery: false, tariff: false, installation: false },
    },
};

const schedule = new ScheduleMock();
// Like a released version: inverter writes unlocked, control still off.
schedule.unlocked = true;
const settings = new SettingsMock();
// ?mode=auto&control=on: AUTO controlling the inverter, as in the README screenshots.
if (params.get("mode") === "auto") schedule.mode = "auto";
const controlOn = params.get("control") === "on";

/** What the inverter runs, as the Now card's "Falownik" row reads it. */
function execution(controlled: boolean): ExecutionView {
    return {
        state: controlled ? "active" : "off",
        held: [],
        tou: "in_sync",
        work_mode: "zero_export_load",
        read_at: new Date().toISOString(),
        applied_source: controlled ? schedule.mode : null,
        applied_at: null,
        last_send_ok: controlled ? true : null,
        last_send_at: null,
        auto_pending: false,
        auto_decision: null,
    };
}

function mountPreview(): void {
    const payload = scenarios[params.get("scenario") ?? "night"] ?? base;
    const hass = createFakeHass({
        dark: params.get("theme") !== "light",
        route: (msg) =>
            msg.type === "voltems/prices/get"
                ? pricesResponse((msg.day as string | undefined) ?? "today")
                : msg.type === "voltems/forecast/get"
                  ? forecastResponse((msg.day as string | undefined) ?? "today")
                  : msg.type === "voltems/stats/get"
                    ? statsResponse(
                          (msg.period as StatsPeriod | undefined) ?? "day",
                          msg.date as string | undefined,
                      )
                    : msg.type.startsWith("voltems/settings/") ||
                        msg.type.startsWith("voltems/rhythm/")
                      ? settings.handle(msg)
                      : msg.type.startsWith("voltems/")
                        ? schedule.handle(msg)
                        : undefined,
        onSubscribe: (callback) => {
            const push = () =>
                callback(
                    payload.configured
                        ? {
                              ...payload,
                              control_enabled: controlOn || payload.control_enabled,
                              mode: schedule.mode,
                              execution: execution(controlOn || payload.control_enabled),
                              auto: {
                                  mode: schedule.mode,
                                  revision: Date.now(),
                                  error: null,
                                  vs_baseline_pln: 7.4,
                                  horizon_end: new Date(Date.now() + 30 * 3_600_000).toISOString(),
                              },
                          }
                        : payload,
                );
            schedule.onMode = push;
            push();
        },
    });
    mountPanel(hass, {
        narrow: params.get("narrow") === "1",
        view: params.get("view") ?? "",
        config: { version: __VOLTEMS_VERSION__, dev: false },
    });
}

// ?frame=380 renders the preview inside a phone-sized iframe, so media queries see 380 px.
const frame = params.get("frame");
if (frame) {
    params.delete("frame");
    const iframe = document.createElement("iframe");
    iframe.src = `${location.pathname}?${params.toString()}`;
    iframe.style.cssText = `width:${frame}px;height:860px;border:1px solid #333;display:block;margin:12px auto;background:#000`;
    document.body.appendChild(iframe);
} else {
    mountPreview();
}
