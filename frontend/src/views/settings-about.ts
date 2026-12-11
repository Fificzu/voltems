import { css, html, LitElement } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";

export const REPO_URL = "https://github.com/Fificzu/voltems";
/** Voluntary support (D-089). */
export const SUPPORT_URL = "https://buycoffee.to/fificzu";

/** About VoltEMS (D-089): version, GPL-3.0, no warranty, the repository and support. */
export class VoltemsSettingsAbout extends LitElement {
    static override properties = { version: {} };

    declare version: string | undefined;

    constructor() {
        super();
        this.version = undefined;
    }

    override render() {
        return html`<dl>
                <dt>${t("settings.about.version")}</dt>
                <dd>${this.version ?? "—"}</dd>
                <dt>${t("settings.about.license")}</dt>
                <dd>
                    <a href=${`${REPO_URL}/blob/master/LICENSE`} target="_blank" rel="noopener"
                        >GPL-3.0</a
                    >
                </dd>
                <dt>${t("settings.about.repo")}</dt>
                <dd><a href=${REPO_URL} target="_blank" rel="noopener">GitHub</a></dd>
            </dl>
            <p class="note">${t("settings.about.warranty")}</p>
            <p class="note">
                ${t("settings.about.support")}
                <a href=${SUPPORT_URL} target="_blank" rel="noopener"
                    >${t("settings.about.support_link")}</a
                >
            </p>`;
    }

    static override styles = css`
        :host {
            display: block;
            font-size: 14px;
        }
        dl {
            display: grid;
            grid-template-columns: auto 1fr;
            gap: var(--vem-space-2) var(--vem-space-4);
            margin: 0;
        }
        dt {
            color: var(--vem-text-2);
        }
        dd {
            margin: 0;
            text-align: right;
        }
        a {
            color: var(--vem-accent);
        }
        .note {
            margin: var(--vem-space-3) 0 0;
            font-size: 13px;
            color: var(--vem-text-2);
        }
    `;
}

defineOnce("voltems-settings-about", VoltemsSettingsAbout);
