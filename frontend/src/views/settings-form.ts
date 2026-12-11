/** Styles shared by the settings forms (battery, tariff, forecast). */
import { css } from "lit";

export const settingsForm = css`
    :host {
        display: block;
        font-size: 14px;
    }
    .intro {
        margin: 0 0 var(--vem-space-2);
        font-size: 13px;
        color: var(--vem-text-2);
    }
    .actions {
        margin-top: var(--vem-space-4);
    }
    .error {
        display: block;
        margin-top: 2px;
        font-size: 12px;
        color: var(--vem-error);
    }
    .field > span:first-child {
        min-width: 0;
    }
    input.text {
        min-height: 40px;
        max-width: 100%;
        box-sizing: border-box;
        padding: 0 var(--vem-space-2);
        border-radius: var(--vem-radius-inner);
        border: 1px solid var(--vem-border);
        background: var(--vem-surface-2);
        color: var(--vem-text);
        font: inherit;
    }
    .stacked {
        display: grid;
        gap: 6px;
        padding: var(--vem-space-2) 0;
        border-bottom: 1px solid var(--vem-border);
    }
    .stacked select,
    .stacked input.text {
        width: 100%;
    }
    .stacked .hint {
        font-size: 12px;
        color: var(--vem-text-3);
    }
    input[type="checkbox"] {
        width: 20px;
        height: 20px;
        accent-color: var(--vem-accent);
    }
    details {
        margin-top: var(--vem-space-2);
    }
    summary {
        cursor: pointer;
        padding: var(--vem-space-2) 0;
        color: var(--vem-text-2);
        font-size: 13px;
    }
`;
