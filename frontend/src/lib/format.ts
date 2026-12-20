/**
 * Number formatting in the HA user's locale. Missing values render as an em dash, never as 0
 * (docs/06-ui.md).
 */
import { t, uiLocale } from "../i18n/i18n";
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

const formats = new Map<string, Intl.NumberFormat>();

/**
 * A cached Intl.NumberFormat: building one costs far more than formatting, and lists format
 * hundreds of numbers per render. `locale` undefined = the browser's own.
 */
export function numberFormat(
    locale: string | undefined,
    minDigits: number,
    maxDigits = minDigits,
): Intl.NumberFormat {
    const key = `${locale ?? ""}|${minDigits}|${maxDigits}`;
    let format = formats.get(key);
    if (!format) {
        format = new Intl.NumberFormat(locale, {
            minimumFractionDigits: minDigits,
            maximumFractionDigits: maxDigits,
        });
        formats.set(key, format);
    }
    return format;
}

const dateFormats = new Map<string, Intl.DateTimeFormat>();

/**
 * A cached Intl.DateTimeFormat, one per locale and options (an hour list asked for ~80 new ones
 * per render). `locale` defaults to the UI's.
 */
export function dateFormat(
    options: Intl.DateTimeFormatOptions,
    locale: string = uiLocale(),
): Intl.DateTimeFormat {
    const key = `${locale}|${JSON.stringify(options)}`;
    let format = dateFormats.get(key);
    if (!format) {
        format = new Intl.DateTimeFormat(locale, options);
        dateFormats.set(key, format);
    }
    return format;
}

/** Up to `maxDigits` decimals, no trailing zeros ("32", "30,7"), in the panel's number locale. */
export function formatUpTo(value: number, maxDigits = 1): string {
    return numberFormat(panelNumberLocale, 0, maxDigits).format(value);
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
    return numberFormat(locale, digits).format(value);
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

/**
 * Sign of an amount: "intl" as Intl writes it ("-0,20"), "abs" none (the caller says which way),
 * "minus" "−" for negatives only, "both" "+" or "−".
 */
export type MoneySign = "intl" | "abs" | "minus" | "both";

export interface MoneyOptions {
    /** Number locale; omitted = the panel's (HA's number format). */
    locale?: string | undefined;
    digits?: number;
    sign?: MoneySign;
    /** false: the number only, e.g. in a column whose heading has the unit. */
    unit?: boolean;
}

function signed(value: number, locale: string | undefined, digits: number, sign: MoneySign) {
    if (sign === "intl") return fmt(value, locale, digits);
    const text = fmt(Math.abs(value), locale, digits);
    if (sign === "abs") return text;
    if (value < 0) return `−${text}`;
    return sign === "both" && value > 0 ? `+${text}` : text;
}

/** "12,34 zł" ("−4,26 zł", "+8,16 zł" by `sign`); "—" when unknown. The unit is from i18n. */
export function formatMoney(value: number | null | undefined, options: MoneyOptions = {}): string {
    if (!isNumber(value)) return MISSING;
    const { locale = panelNumberLocale, digits = 2, sign = "minus", unit = true } = options;
    const text = signed(value, locale, digits, sign);
    return unit ? t("format.money", { value: text }) : text;
}

/** "1,19 zł/kWh"; "—" when unknown. */
export function formatPrice(
    value: number | null | undefined,
    locale: string | undefined = panelNumberLocale,
    digits = 2,
): string {
    return isNumber(value) ? t("format.price", { value: fmt(value, locale, digits) }) : MISSING;
}
