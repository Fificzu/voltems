/**
 * Panel theme (D-142): follows Home Assistant by default, or a choice remembered per browser.
 *
 * The choice lives in localStorage like the other view choices (D-050): a phone and a desktop may
 * differ, as HA's own theme does. A change is announced on `window` so the open panel re-renders.
 */
export type ThemeChoice = "auto" | "dark" | "light";

export const THEME_CHOICES: readonly ThemeChoice[] = ["auto", "dark", "light"];
export const THEME_KEY = "voltems.theme";
/** Fired on `window` after the choice changes (detail: the new choice). */
export const THEME_EVENT = "voltems-theme-changed";

function isChoice(value: unknown): value is ThemeChoice {
    return (THEME_CHOICES as readonly unknown[]).includes(value);
}

/** The remembered choice; "auto" when none (or storage is unavailable). */
export function storedTheme(): ThemeChoice {
    try {
        const value = localStorage.getItem(THEME_KEY);
        return isChoice(value) ? value : "auto";
    } catch {
        return "auto";
    }
}

/** Remember the choice ("auto" clears it) and tell the open panel. */
export function rememberTheme(choice: ThemeChoice): void {
    try {
        if (choice === "auto") localStorage.removeItem(THEME_KEY);
        else localStorage.setItem(THEME_KEY, choice);
    } catch {
        // Private mode: the choice holds until the page is reloaded.
    }
    window.dispatchEvent(new CustomEvent<ThemeChoice>(THEME_EVENT, { detail: choice }));
}

/** Whether the panel is dark: the choice, or HA's dark mode for "auto" (dark when unknown). */
export function isDark(choice: ThemeChoice, haDarkMode: boolean | undefined): boolean {
    if (choice === "dark") return true;
    if (choice === "light") return false;
    return haDarkMode !== false;
}
