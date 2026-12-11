/**
 * Number formatting in the HA user's locale. Missing values render as an em dash, never as 0
 * (docs/06-ui.md).
 */
import { uiLocale } from "../i18n/i18n";
import type { HassLocale } from "../types/hass";

export const MISSING = "—";

/**
 * BCP-47 locale for Intl from HA's number_format preference (D-143). "language" (HA's default)
 * means the UI language, not HA's: a Polish panel never mixes in "0.59" because HA is in English.
 * An explicit choice in the HA profile wins; "system" leaves it to the browser.
 */
export function numberLocale(locale: HassLocale | undefined): string | undefined {
    switch (locale?.number_format) {
        case "comma_decimal":
            return "en-US";
        case "decimal_comma":
            return "de-DE";
        case "space_comma":
            return "fr-FR";
        case "system":
            return undefined;
        default:
            return uiLocale();
    }
}

/** Number locale of the open panel, set by the panel from HA's profile (D-143). */
let panelNumberLocale: string | undefined = uiLocale();

export function setNumberLocale(locale: string | undefined): void {
    panelNumberLocale = locale;
}

/** Up to `maxDigits` decimals, no trailing zeros ("32", "30,7"), in the panel's number locale. */
export function formatUpTo(value: number, maxDigits = 1): string {
    return new Intl.NumberFormat(panelNumberLocale, { maximumFractionDigits: maxDigits }).format(
        value,
    );
}

/** A plain number with fixed decimals in the panel's number locale; missing -> "—". */
export function formatNumber(
    value: number | null | undefined,
    digits: number,
    locale: string | undefined = panelNumberLocale,
): string {
    return isNumber(value) ? fmt(value, locale, digits) : MISSING;
}

function fmt(value: number, locale: string | undefined, digits: number): string {
    return new Intl.NumberFormat(locale, {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
    }).format(value);
}

const isNumber = (v: number | null | undefined): v is number =>
    typeof v === "number" && Number.isFinite(v);

/** "850 W" below 1 kW, "5,3 kW" above. Sign is dropped: direction is shown by arrows/colour. */
export function formatPower(watts: number | null | undefined, locale?: string): string {
    if (!isNumber(watts)) return MISSING;
    const abs = Math.abs(watts);
    if (abs < 1000) return `${fmt(Math.round(abs), locale, 0)} W`;
    return `${fmt(abs / 1000, locale, abs < 10_000 ? 2 : 1)} kW`;
}

export function formatEnergy(kwh: number | null | undefined, locale?: string): string {
    if (!isNumber(kwh)) return MISSING;
    return `${fmt(kwh, locale, kwh < 10 ? 2 : 1)} kWh`;
}

export function formatPercent(value: number | null | undefined, locale?: string): string {
    if (!isNumber(value)) return MISSING;
    return `${fmt(Math.round(value), locale, 0)} %`;
}

export function formatTemperature(celsius: number | null | undefined, locale?: string): string {
    if (!isNumber(celsius)) return MISSING;
    return `${fmt(celsius, locale, 1)} °C`;
}
