/**
 * Site UI texts (`{param}` placeholders, missing keys shown as the key, like the panel's
 * translator). Kept separate from the panel's module on purpose: importing it would pull the
 * whole panel dictionary into the first page load; plan-day.ts loads it lazily for the reasons.
 */
import pl from "./pl.json";

type Messages = { [key: string]: string | Messages };
export type Params = Readonly<Record<string, string | number>>;

function lookup(messages: Messages, key: string): string | undefined {
    let node: string | Messages | undefined = messages;
    for (const part of key.split(".")) {
        if (typeof node !== "object") return undefined;
        node = node[part];
    }
    return typeof node === "string" ? node : undefined;
}

export function t(key: string, params: Params = {}): string {
    const template = lookup(pl, key);
    if (template === undefined) {
        console.warn(`[voltems.pl] missing translation key: ${key}`);
        return key;
    }
    return template.replace(/\{(\w+)\}/g, (match, name: string) =>
        Object.hasOwn(params, name) ? String(params[name]) : match,
    );
}
