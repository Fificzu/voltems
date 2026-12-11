import { mdiThemeLightDark, mdiWeatherNight, mdiWhiteBalanceSunny } from "@mdi/js";
import { css, html, LitElement } from "lit";
import "../components/voltems-segmented";
import type { SegmentOption } from "../components/voltems-segmented";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { rememberTheme, storedTheme, THEME_CHOICES, type ThemeChoice } from "../lib/theme";

const ICONS: Record<ThemeChoice, string> = {
    auto: mdiThemeLightDark,
    dark: mdiWeatherNight,
    light: mdiWhiteBalanceSunny,
};

/** Appearance (D-142): the panel theme, as in HA or chosen; applied at once, per browser. */
export class VoltemsSettingsAppearance extends LitElement {
    static override properties = { choice: { state: true } };

    declare choice: ThemeChoice;

    constructor() {
        super();
        this.choice = storedTheme();
    }

    private select(value: string): void {
        const choice = THEME_CHOICES.find((c) => c === value);
        if (!choice) return;
        this.choice = choice;
        rememberTheme(choice);
    }

    override render() {
        const options: SegmentOption[] = THEME_CHOICES.map((c) => ({
            value: c,
            label: t(`settings.appearance.choice.${c}`),
            icon: ICONS[c],
        }));
        return html`<voltems-segmented
                .options=${options}
                .value=${this.choice}
                .label=${t("settings.appearance.theme")}
                @value-changed=${(e: CustomEvent<{ value: string }>) => this.select(e.detail.value)}
            ></voltems-segmented>
            <p class="note">${t("settings.appearance.hint")}</p>`;
    }

    static override styles = css`
        :host {
            display: block;
            font-size: 14px;
        }
        .note {
            margin: var(--vem-space-3) 0 0;
            font-size: 13px;
            color: var(--vem-text-2);
        }
    `;
}

defineOnce("voltems-settings-appearance", VoltemsSettingsAppearance);
