/**
 * The panel's design tokens as global CSS for the site (D-148).
 *
 * `frontend/src/styles/tokens.ts` scopes them to the panel host (`:host`, `:host([theme=light])`).
 * The site reads that file at build time and rewrites the selectors to the document root, so the
 * landing and the simulator use exactly the panel's colours without a copy to keep in sync.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

export const PANEL_TOKENS = fileURLToPath(
    new URL("../../frontend/src/styles/tokens.ts", import.meta.url),
);

const LIGHT = /:host\(\[theme="light"\]\)(?=\s*\{)/g;
const DARK = /:host(?=\s*\{)/g;

/** CSS text of the `tokens` template literal in the panel's source. */
export function extractTokens(source: string): string {
    const match = /export const tokens = css`([\s\S]*?)`;/.exec(source);
    if (!match?.[1]) throw new Error("tokens template not found in the panel source");
    return match[1];
}

/** Rewrite the two host selectors to the document root; any other host selector throws. */
export function toGlobalCss(css: string): string {
    const out = css.replace(LIGHT, ':root[data-theme="light"]').replace(DARK, ":root");
    if (out.includes(":host")) throw new Error("unsupported :host selector in the panel tokens");
    return out.replace(/var\(--ha-font-family-body,\s*/g, "var(--site-font, ");
}

export function siteTokensCss(path = PANEL_TOKENS): string {
    return toGlobalCss(extractTokens(readFileSync(path, "utf-8"))).trim();
}
