/**
 * Design tokens (docs/06a-design-inspiration.md, D-030). Applied on the panel host; custom
 * properties inherit through every child shadow root. Dark is primary; light is derived from the
 * same token names and switched with the `theme="light"` attribute (follows HA's dark mode).
 *
 * Contrast: text tokens are chosen for WCAG AA on --vem-surface-1/2 in both themes.
 */
import { css } from "lit";

export const tokens = css`
    :host {
        /* surfaces: depth from lightness steps, not heavy shadows */
        --vem-bg: #17181c;
        --vem-surface-1: #202227;
        --vem-surface-2: #292b31;
        --vem-surface-3: #33363d;
        --vem-border: rgb(255 255 255 / 0.08);
        --vem-glass: rgb(32 34 39 / 0.72);

        --vem-text: #f2f3f5;
        --vem-text-2: rgb(242 243 245 / 0.68);
        --vem-text-3: rgb(242 243 245 / 0.5);

        --vem-accent: #4fe3b0;
        --vem-accent-contrast: #05271c;

        /* energy (semantic) */
        --vem-pv: #f6c445;
        --vem-battery: #3cc8d4;
        --vem-grid-import: #7b86ff;
        --vem-grid-export: #4fd98a;
        --vem-home: #ae7bff;
        --vem-rhythm-morning: #ff9a3c;
        --vem-rhythm-evening: #a77bff;

        /* flow particles, coloured by source (home is always a sink) */
        --vem-flow-pv: #ffc93c;
        --vem-flow-grid: #4ea3ff;
        --vem-flow-battery: #43d17f;

        --vem-ok: #4fd98a;
        --vem-warning: #ffb547;
        --vem-error: #ff6b6b;

        --vem-glow: rgb(79 227 176 / 0.18);

        --vem-radius-card: 18px;
        --vem-radius-inner: 12px;
        --vem-radius-pill: 999px;
        --vem-space-1: 4px;
        --vem-space-2: 8px;
        --vem-space-3: 12px;
        --vem-space-4: 16px;
        --vem-space-5: 20px;
        --vem-space-6: 24px;

        --vem-font: var(--ha-font-family-body, Roboto, system-ui, sans-serif);
        --vem-dock-space: 104px; /* dock + gap kept free at the bottom of the content */
        --vem-header-height: 56px;

        color-scheme: dark;
        font-family: var(--vem-font);
        color: var(--vem-text);
        background: var(--vem-bg);
    }

    :host([theme="light"]) {
        --vem-bg: #f2f3f6;
        --vem-surface-1: #ffffff;
        --vem-surface-2: #f6f7f9;
        --vem-surface-3: #eceef2;
        --vem-border: rgb(0 0 0 / 0.08);
        --vem-glass: rgb(255 255 255 / 0.78);

        --vem-text: #15171b;
        --vem-text-2: rgb(21 23 27 / 0.68);
        --vem-text-3: rgb(21 23 27 / 0.55);

        --vem-accent: #0b8f66;
        --vem-accent-contrast: #ffffff;

        --vem-pv: #a87700;
        --vem-battery: #0a8590;
        --vem-grid-import: #4350d6;
        --vem-grid-export: #17904a;
        --vem-home: #7a3fdc;
        --vem-rhythm-morning: #c25a00;
        --vem-rhythm-evening: #7a3fdc;

        --vem-flow-pv: #b07f00;
        --vem-flow-grid: #1f6fd1;
        --vem-flow-battery: #13924a;

        --vem-ok: #17904a;
        --vem-warning: #a76200;
        --vem-error: #c62828;

        --vem-glow: rgb(11 143 102 / 0.12);

        color-scheme: light;
    }

    @media (min-width: 870px) {
        :host {
            --vem-radius-card: 14px;
        }
    }
`;

/** Shared bits for components (numbers: big & bold value, small unit). */
export const shared = css`
    .value {
        font-size: 28px;
        font-weight: 700;
        line-height: 1.1;
        font-variant-numeric: tabular-nums;
        letter-spacing: -0.01em;
    }
    .value-sm {
        font-size: 20px;
        font-weight: 700;
        font-variant-numeric: tabular-nums;
    }
    .label {
        font-size: 13px;
        color: var(--vem-text-2);
    }
    .muted {
        color: var(--vem-text-3);
    }
    .tone-pv {
        color: var(--vem-pv);
    }
    .tone-battery {
        color: var(--vem-battery);
    }
    .tone-grid_import {
        color: var(--vem-grid-import);
    }
    .tone-grid_export {
        color: var(--vem-grid-export);
    }
    .tone-home {
        color: var(--vem-home);
    }
    @media (prefers-reduced-motion: reduce) {
        * {
            animation: none !important;
            transition: none !important;
        }
    }
`;
