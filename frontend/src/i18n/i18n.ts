import pl from "./pl.json";

/** Nested translation tree, leaves are templates with `{param}` placeholders. */
export interface Messages {
    [key: string]: string | Messages;
}

export type Params = Readonly<Record<string, string | number>>;

export type Translate = (key: string, params?: Params) => string;

export type MissingKeyHandler = (key: string) => void;

const PLACEHOLDER = /\{(\w+)\}/g;

export function lookup(messages: Messages, key: string): string | undefined {
    let node: string | Messages | undefined = messages;
    for (const part of key.split(".")) {
        if (typeof node !== "object") {
            return undefined;
        }
        node = node[part];
    }
    return typeof node === "string" ? node : undefined;
}

/** Substitute `{name}` placeholders; unknown params stay visible instead of disappearing. */
export function interpolate(template: string, params: Params = {}): string {
    return template.replace(PLACEHOLDER, (match, name: string) =>
        Object.hasOwn(params, name) ? String(params[name]) : match,
    );
}

export function createTranslator(messages: Messages, onMissing?: MissingKeyHandler): Translate {
    const reported = new Set<string>();
    return (key, params) => {
        const template = lookup(messages, key);
        if (template === undefined) {
            if (onMissing && !reported.has(key)) {
                reported.add(key);
                onMissing(key);
            }
            // Missing key is rendered as the key itself: visible, never silently empty.
            return key;
        }
        return interpolate(template, params);
    };
}

/** Locale of the UI text: dates and default number format follow it (D-143). Polish only in v1;
 * selection by `hass.language` comes with EN. */
export function uiLocale(): string {
    return "pl-PL";
}

/** Catalogue of the UI language: Polish is the only one in v1; `hass.language` picks with EN. */
const active: Messages = pl;

/** Polish is the only language in v1; selection by `hass.language` comes with EN. */
export const t: Translate = createTranslator(active, (key) =>
    console.warn(`[voltems] missing translation key: ${key}`),
);

/** A text exists for `key` in the UI language (e.g. a code sent by the backend). */
export function has(key: string): boolean {
    return lookup(active, key) !== undefined;
}

/**
 * `key` translated, or the generic `fallback` key when there is no text for it: a code the
 * panel does not know yet reads as words, never as the raw code.
 */
export function tOr(key: string, fallback: string, params?: Params): string {
    return t(has(key) ? key : fallback, params);
}

const plurals = new Intl.PluralRules(uiLocale());

/**
 * A text with a number that changes the noun: `key.one|few|many|other` picked by Intl.PluralRules
 * ("1 dzień", "2 dni", "5 dni"; "1 scalenie", "3 scalenia", "7 scaleń"). A missing form falls back
 * to `other`. `count` is also a param.
 */
export function tp(key: string, count: number, params: Params = {}): string {
    const form = `${key}.${plurals.select(count)}`;
    return t(has(form) ? form : `${key}.other`, { count, ...params });
}
