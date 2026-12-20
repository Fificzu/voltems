import type { ReactiveController, ReactiveControllerHost } from "lit";
import type { ActionErrors } from "../lib/action-errors";
import type { AutoPreview } from "../lib/auto-preview";
import type { HourSetting } from "../types/schedule";
import type { ScheduleAction, ScheduleData } from "./schedule-data";

const PREVIEW_KEY = "voltems.schedule.autoPreview";

/** What replaced the draft, for the undo button's label. */
export type UndoKind = "auto" | "inverter" | "applied";

const UNDO_LABEL: Record<UndoKind, string> = {
    auto: "schedule.preview.undo",
    inverter: "schedule.actions.undo_reset_inverter",
    applied: "schedule.actions.undo_reset_applied",
};

function storedOn(): boolean {
    try {
        return localStorage.getItem(PREVIEW_KEY) !== "0";
    } catch {
        return true;
    }
}

/**
 * AUTO preview in Manual (D-125): on/off (remembered), the last result and its dialog, "Wczytaj
 * do szkicu", and the one undo of a change that replaced the whole draft (AUTO loaded, the
 * inverter read, the draft discarded) until the next change.
 */
export class PreviewController implements ReactiveController {
    private readonly host: ReactiveControllerHost;
    private readonly data: ScheduleData;
    private readonly errors: ActionErrors<ScheduleAction>;
    /** Manual mode, the Plan tab, connected: the preview is worth computing. */
    private readonly active: () => boolean;

    on: boolean = storedOn();
    preview: AutoPreview | undefined = undefined;
    open = false;
    /** The draft before something replaced it. */
    undoDraft: HourSetting[] | undefined = undefined;
    private undoKind: UndoKind = "auto";
    private key = "";

    constructor(
        host: ReactiveControllerHost,
        data: ScheduleData,
        errors: ActionErrors<ScheduleAction>,
        active: () => boolean,
    ) {
        this.host = host;
        this.data = data;
        this.errors = errors;
        this.active = active;
        host.addController(this);
    }

    hostConnected(): void {}

    /** i18n key of the undo button, or undefined without an undo. */
    get undoLabel(): string | undefined {
        return this.undoDraft ? UNDO_LABEL[this.undoKind] : undefined;
    }

    /** Fetch the AUTO preview for a new draft or a new hour. */
    refresh(force = false): void {
        const v = this.data.view;
        if (!v || !this.on || !this.active()) return;
        const key = `${v.draft.map((h) => `${h.mode}${h.tou_soc}`).join(",")}|${new Date().getHours()}`;
        if (!force && key === this.key) return;
        this.key = key;
        void this.errors.run("preview", async () => {
            const preview = await this.data.call<AutoPreview>({ type: "voltems/auto/preview" });
            if (preview) this.preview = preview;
            this.host.requestUpdate();
            return preview !== undefined;
        });
    }

    setOn(on: boolean): void {
        this.on = on;
        this.key = "";
        if (!on) this.open = false;
        try {
            localStorage.setItem(PREVIEW_KEY, on ? "1" : "0");
        } catch {
            // Private mode: the choice is just not remembered.
        }
        this.host.requestUpdate();
    }

    setOpen(open: boolean): void {
        this.open = open;
        this.host.requestUpdate();
    }

    /** Keep the draft before a change that replaced it, for one undo. */
    keep(before: HourSetting[], kind: UndoKind): void {
        this.undoDraft = before;
        this.undoKind = kind;
        this.host.requestUpdate();
    }

    /** Any other change to the draft ends the undo. */
    clearUndo(): void {
        this.undoDraft = undefined;
    }

    /** "Wczytaj do szkicu": AUTO's hours replace the draft (one undo kept). */
    loadIntoDraft(): Promise<boolean> {
        return this.errors.run("load_preview", async () => {
            const view = this.data.view;
            const hours = this.preview?.schedule;
            if (!view || !hours) return true;
            const before = view.draft.map((h) => ({ ...h }));
            const saved = await this.data.command({ type: "voltems/schedule/save", hours });
            if (saved) {
                this.keep(before, "auto");
                this.setOpen(false);
            }
            return saved !== undefined;
        });
    }

    undo(): Promise<boolean> {
        return this.errors.run("draft", async () => {
            const hours = this.undoDraft;
            if (!hours) return true;
            const saved = await this.data.command({ type: "voltems/schedule/save", hours });
            if (saved) this.undoDraft = undefined;
            this.host.requestUpdate();
            return saved !== undefined;
        });
    }
}
