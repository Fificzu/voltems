/** Preview stand-in for the settings commands (D-080). */
import type {
    DynamicCandidate,
    ProductOption,
    RhythmKind,
    RhythmView,
    SaveResult,
    SettingsView,
} from "../src/types/admin";

const PRODUCTS: Record<string, ProductOption[]> = {
    enea: [
        { value: "enea/g11", seller: "Enea", tariff: "G11", product: "Taryfa G11", verified: true },
        {
            value: "enea/g12w",
            seller: "Enea",
            tariff: "G12w",
            product: "Taryfa G12w",
            verified: true,
        },
        {
            value: "enea/g13a",
            seller: "Enea",
            tariff: "G13active",
            product: "Energia+ Active",
            verified: false,
        },
    ],
    pge: [
        {
            value: "pge/g11",
            seller: "PGE Obrót",
            tariff: "G11",
            product: "Taryfa G11",
            verified: true,
        },
    ],
};

export class SettingsMock {
    view: SettingsView = {
        ready: { inverter: true, battery: true, tariff: true, installation: true },
        installation: { normal_variant: "zero_export_load", slot_power_w: null },
        inverter: { preset: "sunsynk_kellerza", fields: 47, soc_min: 10 },
        battery: {
            capacity_kwh: 30.7,
            reserve_soc: 20,
            wear_cost_pln_kwh: 0.142,
            price_pln: 26000,
            cycles: 6000,
            sell_margin_pln_kwh: 0.3,
            deposit_auto: true,
            deposit_value: 0.8,
        },
        tariff: {
            osd: "enea",
            product: "enea/g12w",
            meter_clock: "local",
            tariff: "G12w",
            osd_name: "Enea Operator",
            seller_name: "Enea",
            product_name: "Taryfa G12w",
        },
        heating: {
            electric: true,
            measure: "sensor.ariston_outside_temp",
            forecast: "weather.dom",
        },
        sell: { multiplier: 1.23, negative_as_zero: true },
        dynamic: null,
        solcast: { configured: true, sites: ["Dach południe", "Dach zachód"], daily_budget: 10 },
        osds: [
            { id: "enea", name: "Enea Operator" },
            { id: "pge", name: "PGE Dystrybucja" },
        ],
        meter_clocks: ["local", "winter"],
        roles: ["all_in", "energy_only"],
        max_daily_budget: 50,
    };

    rhythm: RhythmView = {
        enabled: true,
        ready: true,
        morning_days: 9,
        evening_days: 7,
        needed: 2,
        today: { source: "recognized", rhythm: "evening", morning: 0.13 },
        today_date: "2026-11-25",
        days: Array.from({ length: 21 }, (_, k) => {
            const day = new Date(Date.UTC(2026, 10, 16 + k)).toISOString().slice(0, 10);
            const labels: Record<string, RhythmKind> = {
                "2026-11-17": "morning",
                "2026-11-18": "evening",
                "2026-11-19": "morning",
                "2026-11-23": "evening",
                "2026-11-24": "evening",
                "2026-11-26": "morning",
                "2026-11-27": "morning",
                "2026-12-01": "evening",
            };
            return { day, rhythm: labels[day] ?? null };
        }),
    };

    handle(msg: { type: string; [key: string]: unknown }): unknown {
        switch (msg.type) {
            case "voltems/rhythm/get":
                return this.rhythm;
            case "voltems/rhythm/set": {
                if (typeof msg.enabled === "boolean")
                    this.rhythm = { ...this.rhythm, enabled: msg.enabled };
                if (typeof msg.day === "string") {
                    const days = this.rhythm.days.map((d) =>
                        d.day === msg.day
                            ? { ...d, rhythm: (msg.rhythm as RhythmKind | null) ?? null }
                            : d,
                    );
                    this.rhythm = { ...this.rhythm, days };
                }
                return this.rhythm;
            }
            case "voltems/settings/get":
                return this.view;
            case "voltems/settings/products":
                return PRODUCTS[msg.osd as string] ?? [];
            case "voltems/settings/dynamic_candidates":
                return [
                    { entity_id: "sensor.pstryk_buy_price", name: "Pstryk cena zakupu" },
                ] as DynamicCandidate[];
            case "voltems/settings/battery": {
                const b = msg.battery as { capacity_kwh: number | null };
                if (!b.capacity_kwh) {
                    return {
                        saved: false,
                        errors: { capacity_kwh: "invalid_capacity" },
                    } as SaveResult;
                }
                return { saved: true, errors: {} } as SaveResult;
            }
            case "voltems/settings/solcast":
                return (msg.api_key as string) === "bad"
                    ? { saved: false, errors: { base: "solcast_invalid_auth" } }
                    : { saved: true, errors: {} };
            case "voltems/settings/temperature_candidates":
                return {
                    measure: [
                        {
                            entity_id: "sensor.ariston_outside_temp",
                            name: "Ariston Outside temp",
                            value: 3,
                        },
                        { entity_id: "weather.dom", name: "Dom", value: 3.6 },
                    ],
                    forecast: [
                        { entity_id: "weather.dom", name: "Dom", value: 3.6 },
                        { entity_id: "open_meteo", name: "Open-Meteo", value: null },
                    ],
                    suggested: { measure: "sensor.ariston_outside_temp", forecast: "weather.dom" },
                };
            case "voltems/settings/heating":
            case "voltems/settings/installation":
            case "voltems/settings/tariff":
                return { saved: true, errors: {} };
            default:
                return undefined;
        }
    }
}
