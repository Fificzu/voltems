import { html, nothing, type ReactiveController, type ReactiveControllerHost } from "lit";
import { t } from "../i18n/i18n";

/**
 * The last failure of each action of a view, with how to try it again. One shared "failed" flag
 * mixed them up (a successful preview cleared a save error) and showed the message at the top
 * of the page, away from the button: each action now keeps its own, shown next to it.
 */
export class ActionErrors<A extends string> implements ReactiveController {
    private readonly host: ReactiveControllerHost;
    private readonly retries = new Map<A, () => void>();

    constructor(host: ReactiveControllerHost) {
        this.host = host;
        host.addController(this);
    }

    /** Run `action` (resolves true when done); a failure keeps it as the action's retry. */
    async run(action: A, fn: () => Promise<boolean>): Promise<boolean> {
        this.clear(action);
        const done = await fn();
        if (!done) {
            this.retries.set(action, () => void this.run(action, fn));
            this.host.requestUpdate();
        }
        return done;
    }

    clear(action: A): void {
        if (this.retries.delete(action)) this.host.requestUpdate();
    }

    has(action: A): boolean {
        return this.retries.has(action);
    }

    /** The error next to the action: what happened and "Spróbuj ponownie"; nothing when fine. */
    render(action: A, options: { busy?: boolean; message?: string } = {}) {
        const retry = this.retries.get(action);
        if (!retry) return nothing;
        const { busy = false, message = t("common.action_failed") } = options;
        return html`<p class="note error action-error" role="alert">
            <span>${message}</span>
            <button type="button" class="btn small" ?disabled=${busy} @click=${retry}>
                ${t("common.retry")}
            </button>
        </p>`;
    }

    hostConnected(): void {}
}
