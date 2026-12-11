import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { extractTokens, PANEL_TOKENS, siteTokensCss, toGlobalCss } from "./tokens";

describe("site tokens from the panel", () => {
    it("rewrites both themes to the document root", () => {
        const css = siteTokensCss();
        expect(css).not.toContain(":host");
        expect(css).toContain(":root {");
        expect(css).toContain(':root[data-theme="light"] {');
        expect(css).toContain("--vem-accent:");
        expect(css).toContain("--vem-pv:");
    });

    it("keeps every token name of the panel", () => {
        const names = (s: string) => [...new Set(s.match(/--vem-[a-z0-9-]+(?=:)/g))].sort();
        const panel = names(extractTokens(readFileSync(PANEL_TOKENS, "utf-8")));
        expect(panel.length).toBeGreaterThan(30);
        expect(names(siteTokensCss())).toEqual(panel);
    });

    it("swaps the Home Assistant font for the site font", () => {
        expect(toGlobalCss(":host { --f: var(--ha-font-family-body, Roboto); }")).toBe(
            ":root { --f: var(--site-font, Roboto); }",
        );
    });

    it("fails loudly when the panel source changes shape", () => {
        expect(() => extractTokens("export const other = 1;")).toThrow();
        expect(() => toGlobalCss(":host(.x) { }")).toThrow();
    });
});
