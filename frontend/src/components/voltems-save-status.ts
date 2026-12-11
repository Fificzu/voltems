import { mdiAlertCircle, mdiCheckCircle } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import "./voltems-icon";

/** What a form's last save did; "" = nothing to say. */
export type SaveStatus = "" | "saving" | "saved" | "error";

/** Short status left of a form's Save button: saving, saved (fades), not saved. */
export class VoltemsSaveStatus extends LitElement {
    static override properties = { status: { reflect: true } };

    declare status: SaveStatus;

    constructor() {
        super();
        this.status = "";
    }

    override render() {
        switch (this.status) {
            case "saving":
                return html`<span role="status">${t("settings.save_status.saving")}</span>`;
            case "saved":
                return html`<span role="status"
                    ><voltems-icon .path=${mdiCheckCircle}></voltems-icon>${t("settings.save_status.saved")}</span
                >`;
            case "error":
                return html`<span role="alert"
                    ><voltems-icon .path=${mdiAlertCircle}></voltems-icon>${t("settings.save_status.error")}</span
                >`;
            default:
                return nothing;
        }
    }

    static override styles = css`
        :host {
            display: inline-flex;
            align-items: center;
            font-size: 14px;
            color: var(--vem-text-2);
        }
        :host([status="saved"]) {
            color: var(--vem-ok);
        }
        :host([status="error"]) {
            color: var(--vem-error);
        }
        span {
            display: inline-flex;
            align-items: center;
            gap: 6px;
        }
        voltems-icon {
            --vem-icon-size: 18px;
        }
    `;
}

defineOnce("voltems-save-status", VoltemsSaveStatus);
