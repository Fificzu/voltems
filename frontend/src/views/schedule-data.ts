import type { ReactiveController, ReactiveControllerHost } from "lit";
import type { AutoResponse } from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import type { ScheduleView, TouResponse } from "../types/schedule";

export type Message = { type: string; [key: string]: unknown };

/** Actions of the Schedule screen whose failure is shown next to them, each with a retry. */
export type ScheduleAction =
    | "load"
    | "auto"
    | "preview"
    | "edit"
    | "draft"
    | "load_preview"
    | "mode"
    | "applied";

/**
 * What the Schedule screen shows from the backend: the draft view, the inverter's program and
 * AUTO's plan. Loads are numbered: an answer that arrives after a newer request (or after a
 * command that changed the draft) is dropped, so a late answer never brings back old data.
 */
export class ScheduleData implements ReactiveController {
    private readonly host: ReactiveControllerHost;
    private readonly hass: () => HomeAssistant | undefined;

    view: ScheduleView | undefined = undefined;
    tou: TouResponse | undefined = undefined;
    autoView: AutoResponse | undefined = undefined;
    /** A command is in flight: the buttons that change the draft or the mode wait. */
    busy = false;
    private loadSeq = 0;
    private autoSeq = 0;

    constructor(host: ReactiveControllerHost, hass: () => HomeAssistant | undefined) {
        this.host = host;
        this.hass = hass;
        host.addController(this);
    }

    hostConnected(): void {}

    /** A command's answer, or undefined when it failed (the caller's action shows the error). */
    async call<T>(message: Message): Promise<T | undefined> {
        const hass = this.hass();
        if (!hass) return undefined;
        try {
            return await hass.connection.sendMessagePromise<T>(message);
        } catch (err) {
            console.error("[voltems] schedule command failed", message.type, err);
            return undefined;
        }
    }

    /** The draft view and the physical program; false only when the latest load failed. */
    async load(): Promise<boolean> {
        const seq = ++this.loadSeq;
        const [view, tou] = await Promise.all([
            this.call<ScheduleView>({ type: "voltems/schedule/get" }),
            this.call<TouResponse>({ type: "voltems/tou/get" }),
        ]);
        if (seq !== this.loadSeq) return true; // a newer request answers for it
        if (view) this.view = view;
        if (tou) this.tou = tou;
        this.host.requestUpdate();
        return view !== undefined && tou !== undefined;
    }

    /** AUTO's plan; false only when the latest request failed. */
    async loadAuto(): Promise<boolean> {
        const seq = ++this.autoSeq;
        const auto = await this.call<AutoResponse>({ type: "voltems/auto/get" });
        if (seq !== this.autoSeq) return true;
        if (auto) this.autoView = auto;
        this.host.requestUpdate();
        return auto !== undefined;
    }

    async loadTou(): Promise<void> {
        const tou = await this.call<TouResponse>({ type: "voltems/tou/get" });
        if (tou) this.tou = tou;
        this.host.requestUpdate();
    }

    /** Run `fn` with the screen busy (the mode switch and the draft buttons wait). */
    async whileBusy<T>(fn: () => Promise<T>): Promise<T> {
        this.busy = true;
        this.host.requestUpdate();
        try {
            return await fn();
        } finally {
            this.busy = false;
            this.host.requestUpdate();
        }
    }

    /** A command answered with the new draft view (save, reset, mark applied). */
    command(message: Message): Promise<ScheduleView | undefined> {
        return this.whileBusy(async () => {
            const view = await this.call<ScheduleView>(message);
            if (view) {
                this.view = view;
                this.loadSeq += 1; // a load sent before it would bring back the old draft
            }
            return view;
        });
    }
}
