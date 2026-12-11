/**
 * Dark or light, remembered per browser. The first paint is set by the inline script in each
 * page's <head> (same key), so there is no flash; this module only wires the toggle.
 */
import { t } from "./i18n/i18n";

export const THEME_KEY = "voltems.site.theme";
export type Theme = "dark" | "light";

export function currentTheme(root: HTMLElement = document.documentElement): Theme {
    return root.dataset.theme === "light" ? "light" : "dark";
}

export function applyTheme(theme: Theme, root: HTMLElement = document.documentElement): void {
    root.dataset.theme = theme;
    for (const button of document.querySelectorAll<HTMLButtonElement>("[data-theme-toggle]")) {
        button.setAttribute("aria-label", t(theme === "dark" ? "theme.to_light" : "theme.to_dark"));
        button.setAttribute("aria-pressed", String(theme === "light"));
    }
}

export function wireThemeToggle(): void {
    applyTheme(currentTheme());
    for (const button of document.querySelectorAll<HTMLButtonElement>("[data-theme-toggle]")) {
        button.addEventListener("click", () => {
            const next: Theme = currentTheme() === "dark" ? "light" : "dark";
            try {
                localStorage.setItem(THEME_KEY, next);
            } catch {
                // private mode: the choice lasts for this page only
            }
            applyTheme(next);
        });
    }
}
