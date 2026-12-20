import { mdiChevronRight } from "@mdi/js";
import { css, html, LitElement } from "lit";
import "../components/voltems-icon";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import {
    GROUPS,
    ICONS,
    type SectionData,
    type SectionId,
    sectionSummary,
} from "./settings-sections";

/**
 * The settings sections in groups, each with a one-line summary (D-080). A row fires
 * `section-open` with `{ id }`; `selected` marks the open one (desktop, 17.11).
 */
export class VoltemsSettingsList extends LitElement {
    static override properties = {
        data: { attribute: false },
        selected: { attribute: false },
    };

    declare data: SectionData | undefined;
    declare selected: SectionId | undefined;

    constructor() {
        super();
        this.data = undefined;
        this.selected = undefined;
    }

    private open(id: SectionId): void {
        this.dispatchEvent(
            new CustomEvent("section-open", { detail: { id }, bubbles: true, composed: true }),
        );
    }

    override render() {
        const data = this.data;
        return GROUPS.map(
            (g) => html`<h3 class="group">${t(`settings.groups.${g.id}`)}</h3>
                <div class="list">
                    ${g.sections.map(
                        (id) => html`<button
                            class=${`row ${id === this.selected ? "selected" : ""}`}
                            aria-current=${id === this.selected ? "page" : "false"}
                            @click=${() => this.open(id)}
                        >
                            <voltems-icon class="icon" .path=${ICONS[id]}></voltems-icon>
                            <span class="text">
                                <span class="title">${t(`settings.sections.${id}`)}</span>
                                <span class="summary">${data ? sectionSummary(id, data) : ""}</span>
                            </span>
                            <voltems-icon class="chevron" .path=${mdiChevronRight}></voltems-icon>
                        </button>`,
                    )}
                </div>`,
        );
    }

    static override styles = css`
        :host {
            display: block;
        }
        .group {
            margin: var(--vem-space-4) 0 var(--vem-space-2);
            font-size: 12px;
            font-weight: 600;
            letter-spacing: 0.04em;
            text-transform: uppercase;
            color: var(--vem-text-3);
        }
        .group:first-of-type {
            margin-top: var(--vem-space-1);
        }
        .list {
            border-radius: var(--vem-radius-card);
            background: var(--vem-surface-1);
            border: 1px solid var(--vem-border);
            overflow: hidden;
        }
        .row {
            display: flex;
            align-items: center;
            gap: var(--vem-space-3);
            width: 100%;
            padding: var(--vem-space-3) var(--vem-space-4);
            border: 0;
            border-top: 1px solid var(--vem-border);
            background: transparent;
            color: var(--vem-text);
            font: inherit;
            text-align: left;
            cursor: pointer;
        }
        .row:first-child {
            border-top: 0;
        }
        .row:hover {
            background: var(--vem-surface-2);
        }
        .row .icon {
            --vem-icon-size: 22px;
            color: var(--vem-accent);
        }
        .row .text {
            display: grid;
            flex: 1;
            min-width: 0;
            font-size: 14px;
        }
        .row .title {
            font-weight: 600;
        }
        .row .summary {
            font-size: 13px;
            color: var(--vem-text-2);
            overflow: hidden;
            text-overflow: ellipsis;
            white-space: nowrap;
        }
        .row .chevron {
            --vem-icon-size: 20px;
            color: var(--vem-text-3);
        }
        .row.selected {
            background: var(--vem-surface-3);
            box-shadow: inset 3px 0 0 var(--vem-accent);
        }
    `;
}

defineOnce("voltems-settings-list", VoltemsSettingsList);
