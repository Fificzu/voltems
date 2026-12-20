/** What the cards of the Prices view share: the day's rows and the hour events. */
import { LitElement } from "lit";
import { t } from "../i18n/i18n";
import type { PriceRow } from "../types/payload";

export type PricesDay = "today" | "tomorrow";

export function zoneLabel(zone: string | null): string {
    return zone ? t(`prices.zone.${zone}`) : "";
}

/** A tap or Enter on an hour: the view opens (phone) or pins (desktop) its breakdown. */
export function selectHour(el: HTMLElement, index: number): void {
    el.dispatchEvent(
        new CustomEvent("hour-select", { detail: { index }, bubbles: true, composed: true }),
    );
}

/** Mouse over an hour (-1: left the list): the side panel follows it on desktop. */
export function hoverHour(el: HTMLElement, index: number): void {
    el.dispatchEvent(
        new CustomEvent("hour-hover", { detail: { index }, bubbles: true, composed: true }),
    );
}

/** Base of the cards that take the day's price rows. */
export abstract class RowsElement extends LitElement {
    static override properties = {
        rows: { attribute: false },
        current: { type: Number },
        timeZone: { attribute: false },
        locale: {},
    };

    declare rows: PriceRow[];
    declare current: number;
    declare timeZone: string | undefined;
    declare locale: string | undefined;

    constructor() {
        super();
        this.rows = [];
        this.current = -1;
        this.timeZone = undefined;
        this.locale = undefined;
    }
}
