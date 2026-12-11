/** Settings sections, their groups and one-line summaries (D-080). */
import {
    mdiBackupRestore,
    mdiBatteryHigh,
    mdiBellOutline,
    mdiCashMultiple,
    mdiInformationOutline,
    mdiRobotOutline,
    mdiSolarPower,
    mdiSolarPowerVariantOutline,
    mdiThemeLightDark,
    mdiThermometer,
    mdiTuneVariant,
} from "@mdi/js";
import { lookup, t } from "../i18n/i18n";
import pl from "../i18n/pl.json";
import { formatPower, formatUpTo } from "../lib/format";
import { storedTheme } from "../lib/theme";
import type { AutoResponse, BackupSummary, NotifyView, SettingsView } from "../types/admin";
import type { ScheduleView } from "../types/schedule";

export type SectionId =
    | "inverter"
    | "battery"
    | "tariff"
    | "forecast"
    | "heating"
    | "profiles"
    | "auto"
    | "notify"
    | "appearance"
    | "backups"
    | "about";
export type GroupId = "installation" | "operation" | "data";

export const GROUPS: { id: GroupId; sections: SectionId[] }[] = [
    {
        id: "installation",
        sections: ["inverter", "battery", "tariff", "forecast", "heating", "profiles"],
    },
    { id: "operation", sections: ["auto", "notify", "appearance"] },
    { id: "data", sections: ["backups", "about"] },
];

export const SECTIONS: readonly SectionId[] = GROUPS.flatMap((g) => g.sections);

export const ICONS: Record<SectionId, string> = {
    inverter: mdiSolarPowerVariantOutline,
    battery: mdiBatteryHigh,
    tariff: mdiCashMultiple,
    forecast: mdiSolarPower,
    heating: mdiThermometer,
    profiles: mdiTuneVariant,
    auto: mdiRobotOutline,
    notify: mdiBellOutline,
    appearance: mdiThemeLightDark,
    backups: mdiBackupRestore,
    about: mdiInformationOutline,
};

export function isSection(value: string | undefined): value is SectionId {
    return value !== undefined && (SECTIONS as readonly string[]).includes(value);
}

export interface SectionData {
    settings: SettingsView | undefined;
    auto: AutoResponse | undefined;
    notify: NotifyView | undefined;
    backups: BackupSummary[] | undefined;
    schedule: ScheduleView | undefined;
    version?: string | undefined;
}

function num(value: number): string {
    return formatUpTo(value, 1);
}

/** Preset name for display; unknown ids are shown as they are. */
export function presetName(id: string): string {
    const key = `settings.inverter.presets.${id}`;
    return lookup(pl, key) === undefined ? id : t(key);
}

/** One line under the section title ("32 kWh · rezerwa 20 %"); "" while loading. */
export function sectionSummary(id: SectionId, data: SectionData): string {
    const s = data.settings;
    switch (id) {
        case "inverter":
            return s?.inverter
                ? t("settings.summary.inverter", {
                      preset: presetName(s.inverter.preset),
                      fields: s.inverter.fields,
                  })
                : "";
        case "battery":
            return s
                ? s.battery
                    ? t("settings.summary.battery", {
                          capacity: num(s.battery.capacity_kwh),
                          reserve: s.battery.reserve_soc,
                      })
                    : t("settings.summary.missing")
                : "";
        case "tariff":
            return s
                ? s.tariff
                    ? `${s.tariff.tariff} · ${s.tariff.seller_name ?? s.tariff.osd_name ?? s.tariff.osd}`
                    : t("settings.summary.missing")
                : "";
        case "forecast":
            return s
                ? s.solcast.configured
                    ? t("settings.summary.forecast", { sites: s.solcast.sites.join(", ") })
                    : t("settings.summary.forecast_off")
                : "";
        case "heating":
            return s
                ? s.heating.electric
                    ? t("settings.summary.heating_on", { source: s.heating.measure ?? "—" })
                    : t("settings.summary.heating_off")
                : "";
        case "profiles": {
            const inst = data.schedule?.installation;
            if (!inst) return "";
            if (!inst.normal_variant) return t("settings.summary.profiles_missing");
            const power = inst.slot_power_w ?? inst.slot_power_effective_w;
            const variant = t(`schedule.profiles.variant_option.${inst.normal_variant}`);
            return power === null ? variant : `${variant} · ${formatPower(power)}`;
        }
        case "auto":
            return data.auto ? t(`settings.auto.strategy.${data.auto.settings.strategy}`) : "";
        case "notify":
            return data.notify
                ? data.notify.settings.target
                    ? `notify.${data.notify.settings.target}`
                    : t("settings.summary.notify_off")
                : "";
        case "appearance":
            return t(`settings.appearance.summary.${storedTheme()}`);
        case "backups":
            return data.backups
                ? t("settings.summary.backups", { count: data.backups.length })
                : "";
        case "about":
            return t("settings.summary.about", { version: data.version ?? "—" });
    }
}
