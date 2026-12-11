import type { ReactiveController, ReactiveControllerHost } from "lit";
import type { SaveStatus } from "../components/voltems-save-status";

/** How long "Saved" stays next to the button. */
export const SAVED_MS = 4000;

/**
 * Result of each form's last save, shown next to its Save button (``voltems-save-status``):
 * "saving", then "saved" for a few seconds, or "error" until the next try.
 */
export class SaveStatusController implements ReactiveController {
    private readonly host: ReactiveControllerHost;
    private values: Record<string, SaveStatus> = {};
    private readonly timers = new Map<string, number>();

    constructor(host: ReactiveControllerHost) {
        this.host = host;
        host.addController(this);
    }

    get(key: string): SaveStatus {
        return this.values[key] ?? "";
    }

    set(key: string, status: SaveStatus): void {
        window.clearTimeout(this.timers.get(key));
        this.timers.delete(key);
        this.values = { ...this.values, [key]: status };
        if (status === "saved") {
            this.timers.set(
                key,
                window.setTimeout(() => {
                    this.timers.delete(key);
                    this.values = { ...this.values, [key]: "" };
                    this.host.requestUpdate();
                }, SAVED_MS),
            );
        }
        this.host.requestUpdate();
    }

    hostDisconnected(): void {
        for (const timer of this.timers.values()) window.clearTimeout(timer);
        this.timers.clear();
    }
}
