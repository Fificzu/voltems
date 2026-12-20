/** Buttons, form rows and mode colours shared by the schedule screen. */
import { css } from "lit";

export const controls = css`
    /* Own chevron instead of the native one: the native arrow sits on the very edge (D-081). */
    select {
        appearance: none;
        -webkit-appearance: none;
        min-height: 40px;
        max-width: 100%;
        box-sizing: border-box;
        padding: 0 36px 0 var(--vem-space-3);
        border-radius: var(--vem-radius-inner);
        border: 1px solid var(--vem-border);
        background-color: var(--vem-surface-2);
        background-image:
            linear-gradient(45deg, transparent 50%, currentColor 50%),
            linear-gradient(135deg, currentColor 50%, transparent 50%);
        background-position:
            calc(100% - 19px) 50%,
            calc(100% - 14px) 50%;
        background-size: 5px 5px;
        background-repeat: no-repeat;
        color: var(--vem-text);
        font: inherit;
        cursor: pointer;
    }
    select:focus-visible {
        outline: 2px solid var(--vem-accent);
        outline-offset: 1px;
    }
    select:disabled {
        opacity: 0.5;
        cursor: default;
    }
    .btn {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        gap: 6px;
        min-height: 40px;
        padding: 0 var(--vem-space-4);
        border-radius: var(--vem-radius-pill);
        border: 1px solid var(--vem-border);
        background: var(--vem-surface-3);
        color: var(--vem-text);
        font: inherit;
        font-size: 14px;
        font-weight: 500;
        cursor: pointer;
    }
    .btn:hover:not([disabled]) {
        filter: brightness(1.08);
    }
    .btn:focus-visible {
        outline: 2px solid var(--vem-accent);
        outline-offset: 2px;
    }
    .btn[disabled] {
        opacity: 0.45;
        cursor: default;
    }
    .btn.primary {
        background: var(--vem-accent);
        border-color: transparent;
        color: var(--vem-accent-contrast);
        font-weight: 600;
    }
    .btn.ghost {
        background: transparent;
    }
    .btn.small {
        position: relative;
        min-height: 32px;
        padding: 0 var(--vem-space-3);
        font-size: 13px;
    }
    /* 44 px to tap (WCAG 2.5.5), the button still looks 32 px. */
    .btn.small::after {
        content: "";
        position: absolute;
        inset: -6px 0;
    }
    .actions {
        display: flex;
        flex-wrap: wrap;
        gap: var(--vem-space-2);
    }
    .actions.end {
        justify-content: flex-end;
    }
    .field {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: var(--vem-space-3);
        padding: var(--vem-space-2) 0;
        border-bottom: 1px solid var(--vem-border);
        font-size: 14px;
    }
    .field:last-child {
        border-bottom: 0;
    }
    .field .hint {
        display: block;
        margin-top: 2px;
        font-size: 12px;
        color: var(--vem-text-3);
    }
    .num {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        flex: none;
    }
    .num input {
        width: 84px;
        box-sizing: border-box;
        min-height: 36px;
        padding: 0 var(--vem-space-2);
        border-radius: var(--vem-radius-inner);
        border: 1px solid var(--vem-border);
        background: var(--vem-surface-2);
        color: var(--vem-text);
        font: inherit;
        font-size: 15px;
        font-variant-numeric: tabular-nums;
        text-align: right;
    }
    .num input:focus-visible {
        outline: 2px solid var(--vem-accent);
        outline-offset: 1px;
    }
    .num .unit {
        min-width: 28px;
        font-size: 13px;
        color: var(--vem-text-2);
    }
    .mode-chip {
        display: inline-block;
        padding: 2px 8px;
        border-radius: var(--vem-radius-pill);
        font-size: 12px;
        font-weight: 600;
        white-space: nowrap;
        color: var(--mode-color);
        background: color-mix(in srgb, var(--mode-color) 16%, transparent);
        border: 1px solid color-mix(in srgb, var(--mode-color) 35%, transparent);
    }
    .m-normal {
        --mode-color: var(--vem-grid-import);
    }
    .m-charge {
        --mode-color: var(--vem-pv);
    }
    .m-sell {
        --mode-color: var(--vem-grid-export);
    }
    .note {
        margin: var(--vem-space-2) 0;
        padding: var(--vem-space-2) var(--vem-space-3);
        border-radius: var(--vem-radius-inner);
        background: var(--vem-surface-2);
        border: 1px solid var(--vem-border);
        font-size: 13px;
        color: var(--vem-text-2);
    }
    .note.warn {
        border-left: 4px solid var(--vem-warning);
    }
    .note.error {
        border-left: 4px solid var(--vem-error);
    }
    /* A failed action next to its button, with "Spróbuj ponownie" (lib/action-errors). */
    .note.action-error {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: var(--vem-space-2);
        color: var(--vem-text);
    }
`;
