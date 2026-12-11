// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from "vitest";
import "../views/settings-appearance";
import type { VoltemsSettingsAppearance } from "../views/settings-appearance";
import { isDark, rememberTheme, storedTheme, THEME_EVENT, THEME_KEY } from "./theme";

describe("panel theme (D-142)", () => {
    afterEach(() => {
        localStorage.clear();
        document.body.innerHTML = "";
        vi.restoreAllMocks();
    });

    it("follows HA unless a theme is chosen; unknown HA mode means dark", () => {
        expect(isDark("auto", true)).toBe(true);
        expect(isDark("auto", false)).toBe(false);
        expect(isDark("auto", undefined)).toBe(true);
        expect(isDark("dark", false)).toBe(true);
        expect(isDark("light", true)).toBe(false);
    });

    it("remembers the choice per browser; auto and junk mean no choice", () => {
        expect(storedTheme()).toBe("auto");
        rememberTheme("light");
        expect(localStorage.getItem(THEME_KEY)).toBe("light");
        expect(storedTheme()).toBe("light");
        rememberTheme("auto");
        expect(localStorage.getItem(THEME_KEY)).toBeNull();
        localStorage.setItem(THEME_KEY, "neon");
        expect(storedTheme()).toBe("auto");
    });

    it("without storage the choice still applies to the open panel", () => {
        vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
            throw new Error("private mode");
        });
        const seen: unknown[] = [];
        const listener = (e: Event) => seen.push((e as CustomEvent).detail);
        window.addEventListener(THEME_EVENT, listener);
        rememberTheme("dark");
        window.removeEventListener(THEME_EVENT, listener);
        expect(seen).toEqual(["dark"]);
    });

    it("settings: the segmented choice saves and announces the theme", async () => {
        localStorage.setItem(THEME_KEY, "dark");
        const el = document.createElement(
            "voltems-settings-appearance",
        ) as VoltemsSettingsAppearance;
        document.body.appendChild(el);
        await el.updateComplete;
        const segmented = el.shadowRoot?.querySelector("voltems-segmented") as HTMLElement & {
            updateComplete: Promise<boolean>;
        };
        await segmented.updateComplete;
        const buttons = [...(segmented.shadowRoot?.querySelectorAll("button") ?? [])];
        expect(buttons.map((b) => b.textContent?.trim())).toEqual(["Jak HA", "Ciemny", "Jasny"]);
        expect(buttons[1]?.getAttribute("aria-checked")).toBe("true");
        buttons[2]?.click();
        await el.updateComplete;
        expect(localStorage.getItem(THEME_KEY)).toBe("light");
        expect(el.choice).toBe("light");
    });
});
