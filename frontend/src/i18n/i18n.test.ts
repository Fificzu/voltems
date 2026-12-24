import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it, vi } from "vitest";
import { createTranslator, has, interpolate, lookup, type Messages, tOr, tp } from "./i18n";
import pl from "./pl.json";

const messages: Messages = {
    a: { b: "Hello {name}", c: { d: "deep" } },
    flat: "x",
};

describe("lookup", () => {
    it("resolves dotted keys", () => {
        expect(lookup(messages, "a.c.d")).toBe("deep");
        expect(lookup(messages, "flat")).toBe("x");
    });

    it("returns undefined for branches and unknown keys", () => {
        expect(lookup(messages, "a")).toBeUndefined();
        expect(lookup(messages, "a.zzz")).toBeUndefined();
        expect(lookup(messages, "flat.deeper")).toBeUndefined();
    });
});

describe("interpolate", () => {
    it("substitutes params and keeps unknown placeholders", () => {
        expect(interpolate("{a} / {b}", { a: 1 })).toBe("1 / {b}");
    });

    it("does not read inherited properties", () => {
        expect(interpolate("{toString}", {})).toBe("{toString}");
    });
});

describe("createTranslator", () => {
    it("translates with params", () => {
        const t = createTranslator(messages);
        expect(t("a.b", { name: "Ala" })).toBe("Hello Ala");
    });

    it("returns the key and reports a missing key once", () => {
        const onMissing = vi.fn();
        const t = createTranslator(messages, onMissing);
        expect(t("nope.key")).toBe("nope.key");
        expect(t("nope.key")).toBe("nope.key");
        expect(onMissing).toHaveBeenCalledTimes(1);
    });
});

describe("has / tOr", () => {
    it("tells known keys and falls back to a generic text for unknown codes", () => {
        expect(has("overlay.close")).toBe(true);
        expect(has("overlay")).toBe(false);
        expect(has("control.blocked.no_such_code")).toBe(false);
        expect(tOr("overlay.close", "schedule.error")).toBe("Zamknij");
        expect(tOr("control.blocked.no_such_code", "overlay.close")).toBe("Zamknij");
    });
});

describe("tp (Polish plurals)", () => {
    it("picks the form by the number", () => {
        expect(tp("forecast.source.learning", 1)).toBe("uczę się (1 dzień)");
        expect(tp("forecast.source.learning", 3)).toBe("uczę się (3 dni)");
        expect(tp("forecast.source.history", 1)).toBe("z 1 dnia historii");
        expect(tp("forecast.source.history", 12)).toBe("z 12 dni historii");
        const merged = (n: number) => tp("schedule.preview.merged", n, { loss: "1 zł" });
        expect(merged(1)).toContain("1 scalenie zakresów");
        expect(merged(3)).toContain("3 scalenia zakresów");
        expect(merged(5)).toContain("5 scaleń zakresów");
        expect(merged(22)).toContain("22 scalenia zakresów");
    });
});

/** Every literal `t("...")` key used in src must exist in pl.json. */
describe("pl.json coverage", () => {
    const srcDir = fileURLToPath(new URL("..", import.meta.url));

    const sources = (dir: string): string[] =>
        readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
            const path = join(dir, entry.name);
            if (entry.isDirectory()) return sources(path);
            return entry.name.endsWith(".ts") && !entry.name.endsWith(".test.ts") ? [path] : [];
        });

    // t("key"), and the generic fallback of tOr(`code.${x}`, "fallback").
    const usedKeys = sources(srcDir).flatMap((file) => {
        const text = readFileSync(file, "utf-8");
        return [
            ...text.matchAll(/\bt\(\s*["'`]([\w.]+)["'`]/g),
            ...text.matchAll(/\btOr\([^,]+,\s*["']([\w.]+)["']/g),
        ].map((m) => ({ file, key: m[1] ?? "" }));
    });

    it("finds keys in the sources", () => {
        expect(usedKeys.length).toBeGreaterThan(0);
    });

    it("has every used key", () => {
        const missing = usedKeys.filter(({ key }) => lookup(pl, key) === undefined);
        expect(missing).toEqual([]);
    });

    // tp("key", n): every Polish form (one, few, many) and the fallback (other).
    const pluralKeys = sources(srcDir).flatMap((file) =>
        [...readFileSync(file, "utf-8").matchAll(/\btp\(\s*["'`]([\w.]+)["'`]/g)].map((m) => ({
            file,
            key: m[1] ?? "",
        })),
    );

    it("has every plural form of tp() keys", () => {
        expect(pluralKeys.length).toBeGreaterThan(0);
        const missing = pluralKeys.flatMap(({ file, key }) =>
            ["one", "few", "many", "other"]
                .filter((form) => lookup(pl, `${key}.${form}`) === undefined)
                .map((form) => ({ file, key: `${key}.${form}` })),
        );
        expect(missing).toEqual([]);
    });
});

/** Keys built at runtime (template literals) are invisible to the scan above. */
describe("pl.json dynamic keys", () => {
    const views = ["status", "prices", "forecast", "schedule", "stats", "log", "settings", "more"];
    const statuses = ["ok", "stale", "data_unavailable", "mapping_error"];
    const fieldStatuses = [
        "ok",
        "missing",
        "unavailable",
        "wrong_unit",
        "unknown_options",
        "wrong_domain",
        "missing_polarity",
    ];
    const readFields = [
        "battery_soc",
        "battery_power",
        "pv_power",
        "grid_power",
        "load_power",
        "pv_energy",
        "load_energy",
        "grid_import_energy",
        "grid_export_energy",
        "battery_charge_energy",
        "battery_discharge_energy",
    ];
    const keys = [
        ...views.map((v) => `nav.${v}`),
        ...statuses.map((s) => `status.data.${s}`),
        ...statuses.filter((s) => s !== "ok").map((s) => `status.banner.${s}`),
        ...["manual", "auto"].flatMap((m) => [`header.mode.${m}`, `now.mode_short.${m}`]),
        ...["pv", "grid", "home", "battery"].map((n) => `flow.${n}`),
        ...["charging", "discharging", "idle"].map((a) => `battery.activity.${a}`),
        "battery.to_full",
        "battery.to_reserve",
        ...fieldStatuses.map((s) => `field_status.${s}`),
        ...readFields.map((f) => `field.${f}`),
        ...["stale", "not_numeric", "out_of_range"].map((k) => `issues.${k}`),
        ...["inverter", "statistics", "mixed"].map((s) => `today.note.${s}`),
        ...["normal", "charge", "sell"].flatMap((m) => [
            `schedule.mode.${m}`,
            `schedule.mode_short.${m}`,
            `schedule.mode_hint.${m}`,
        ]),
        "schedule.mode_short.pv_export",
        ...["by_price", "always", "never"].map((v) => `schedule.editor.pv_export_option.${v}`),
        ...["in_sync", "out_of_sync", "no_expected", "unreadable"].flatMap((s) => [
            `schedule.sync.${s}`,
            `schedule.sync_help.${s}`,
        ]),
        ...["manual", "auto"].flatMap((m) => [
            `schedule.mode_switch.confirm.title_${m}`,
            `schedule.mode_switch.confirm.body_${m}`,
        ]),
        "schedule.preview.undo",
        "schedule.actions.undo_reset_inverter",
        "schedule.actions.undo_reset_applied",
        ...[
            "too_many_ranges",
            "soc_out_of_range",
            "charge_current_out_of_range",
            "discharge_current_out_of_range",
            "export_limit_out_of_range",
            "min_sell_price_negative",
            "grid_charge_current_missing",
            "grid_charge_current_out_of_range",
            "sell_stop_soc_out_of_range",
            "sell_stop_soc_below_floor",
            "normal_variant_missing",
            "slot_power_unknown",
            "profiles_unreadable",
            "cannot_fill_slots",
        ].map((c) => `schedule.issue.${c}`),
        ...[
            "work_mode",
            "solar_export",
            "export_limit_power",
            "battery_max_charge_current",
            "battery_max_discharge_current",
            "grid_charge_enabled",
            "grid_charge_battery_current",
            "use_timer",
            "priority_load",
        ].map((c) => `schedule.control.${c}`),
        ...["selling_first", "zero_export_load", "zero_export_ct"].map(
            (w) => `schedule.work_mode.${w}`,
        ),
        ...["none", "grid", "gen", "grid_gen"].map((c) => `schedule.instruction.charge_value.${c}`),
        ...["zero_export_load", "zero_export_ct"].flatMap((v) => [
            `schedule.profiles.variant_option.${v}`,
            `schedule.profiles.variant_hint.${v}`,
        ]),
        ...["start", "soc", "power", "charge"].map((p) => `schedule.instruction.${p}`),
        ...["waiting", "auth_error", "rate_limited", "busy", "error"].map(
            (st) => `forecast.status.${st}`,
        ),
        ...["all", "external", "auto", "config", "problems"].map((f) => `log.filters.${f}`),
        ...["info", "warning", "error"].map((v) => `log.severity.${v}`),
        ...["inverter", "battery", "tariff", "forecast", "auto", "notify", "backups", "about"].map(
            (v) => `settings.sections.${v}`,
        ),
        ...["safety", "balanced", "max_profit"].flatMap((v) => [
            `settings.auto.strategy.${v}`,
            `settings.auto.strategy_hint.${v}`,
        ]),
        ...[
            "errors",
            "plan_change",
            "control_change",
            "stale_data",
            "write_limit",
            "battery_care",
            "daily_summary",
        ].map((c) => `settings.notify.category.${c}`),
        ...[
            "first",
            "settings",
            "soc_drift",
            "grid_sale",
            "reserve_short",
            "better",
            "storm_reserve",
            "full_charge",
            "horizon",
        ].map((r) => `schedule.auto.reason_adopt.${r}`),
        ...[
            "first",
            "settings",
            "soc_drift",
            "better",
            "grid_sale",
            "reserve_short",
            "storm_reserve",
            "full_charge",
            "horizon",
        ].map((r) => `schedule.review.reason.${r}`),
        ...[
            "horizon_truncated",
            "pv_missing",
            "sell_estimated",
            "sell_unknown",
            "reserve_incomplete",
            "fit_reserve_short",
            "fit_deviates",
            "storm_reserve",
            "full_charge",
            "full_charge_incomplete",
            "fit_full_short",
        ].map((n) => `schedule.auto.note.${n}`),
        ...["self_use", "hold", "grid_charge", "battery_sell", "pv_export"].map(
            (a) => `plan.action.${a}`,
        ),
        ...[
            "grid_charge",
            "battery_sell",
            "pv_export",
            "hold",
            "hold_for_sale",
            "hold_wear",
            "reserve_hold",
            "reserve_charge",
            "full_charge",
            "full_hold",
            "self_use_export",
            "export_blocked",
            "self_use",
        ].map((r) => `plan.reason.${r}`),
        ...["manual", "auto"].map((m) => `schedule.mode_switch.${m}`),
    ];

    it.each(keys)("%s", (key) => {
        expect(lookup(pl, key)).toBeDefined();
    });
});
