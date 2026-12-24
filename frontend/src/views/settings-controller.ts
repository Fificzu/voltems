import type { ReactiveController, ReactiveControllerHost } from "lit";
import { t } from "../i18n/i18n";
import { ActionErrors } from "../lib/action-errors";
import { SaveStatusController } from "../lib/save-status";
import type {
    AutoResponse,
    AutoSettings,
    BackupSummary,
    BatteryForm,
    HeatingForm,
    NotifySettings,
    NotifyView,
    SaveResult,
    SettingsView,
} from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import type { ScheduleView } from "../types/schedule";
import type { ProfilesSaveDetail } from "./schedule-profiles";
import type { ForecastDraft } from "./settings-forecast";
import type { SectionData, SectionId } from "./settings-sections";
import type { TariffDraft } from "./settings-tariff";

type Message = { type: string; [key: string]: unknown };
/** The entry reloads after a save; settings are read again after this delay. */
const RELOAD_MS = 3000;

export type SettingsAction = "load" | "notify" | "backups";
export type ImportPreview = { changes: Record<string, string> } | { error: string };

/**
 * Data and commands of the Settings screen (D-080): what the backend says about each section,
 * the saves (each form's status next to its button) and the other actions (their errors next to
 * them, with a retry). The view only renders.
 */
export class SettingsController implements ReactiveController {
    private readonly host: ReactiveControllerHost;
    private readonly hass: () => HomeAssistant | undefined;

    settings: SettingsView | undefined = undefined;
    schedule: ScheduleView | undefined = undefined;
    auto: AutoResponse | undefined = undefined;
    notify: NotifyView | undefined = undefined;
    backups: BackupSummary[] | undefined = undefined;
    /** Field errors of the last save, per section. */
    errors: Partial<Record<SectionId, Record<string, string>>> = {};
    preview: ImportPreview | undefined = undefined;
    /** What the last action did, at the top of the screen ("Wysłano powiadomienie testowe"). */
    message = "";
    busy = false;

    /** Each form's last save, next to its Save button. */
    readonly status: SaveStatusController;
    /** Other actions (loading, notification test, backups): the error next to them, with a retry. */
    readonly actions: ActionErrors<SettingsAction>;
    /** Reading the settings again after a save reloaded the entry; cleared when leaving. */
    private reloadTimer: number | undefined;

    constructor(host: ReactiveControllerHost, hass: () => HomeAssistant | undefined) {
        this.host = host;
        this.hass = hass;
        this.status = new SaveStatusController(host);
        this.actions = new ActionErrors<SettingsAction>(host);
        host.addController(this);
    }

    hostDisconnected(): void {
        window.clearTimeout(this.reloadTimer);
        this.reloadTimer = undefined;
    }

    /** What the section list summarises. */
    data(version: string | undefined): SectionData {
        return {
            settings: this.settings,
            auto: this.auto,
            notify: this.notify,
            backups: this.backups,
            schedule: this.schedule,
            version,
        };
    }

    private changed(): void {
        this.host.requestUpdate();
    }

    setMessage(message: string): void {
        this.message = message;
        this.changed();
    }

    /** A command's answer, or undefined when it failed (the caller shows where). */
    private async call<T>(message: Message): Promise<T | undefined> {
        const hass = this.hass();
        if (!hass) return undefined;
        try {
            return await hass.connection.sendMessagePromise<T>(message);
        } catch (err) {
            console.error("[voltems] settings command failed", message.type, err);
            return undefined;
        }
    }

    load(): Promise<boolean> {
        return this.actions.run("load", async () => {
            const [settings, schedule, auto, notify, backups] = await Promise.all([
                this.call<SettingsView>({ type: "voltems/settings/get" }),
                this.call<ScheduleView>({ type: "voltems/schedule/get" }),
                this.call<AutoResponse>({ type: "voltems/auto/get" }),
                this.call<NotifyView>({ type: "voltems/notify/get" }),
                this.call<{ backups: BackupSummary[] }>({ type: "voltems/backup/list" }),
            ]);
            if (settings) this.settings = settings;
            if (schedule) this.schedule = schedule;
            if (auto) this.auto = auto;
            if (notify) this.notify = notify;
            if (backups) this.backups = backups.backups;
            this.changed();
            return [settings, schedule, auto, notify, backups].every((r) => r !== undefined);
        });
    }

    async withBusy(action: () => Promise<void>): Promise<void> {
        this.busy = true;
        this.message = "";
        this.changed();
        try {
            await action();
        } finally {
            this.busy = false;
            this.changed();
        }
    }

    saveAuto(settings: AutoSettings): void {
        void this.withBusy(async () => {
            this.status.set("auto", "saving");
            const result = await this.call<AutoResponse>({
                type: "voltems/auto/settings",
                ...settings,
            });
            if (result && this.auto) {
                this.auto = {
                    ...this.auto,
                    settings: result.settings,
                    storm_active: result.storm_active,
                    full_charge: result.full_charge ?? null,
                    plan: result.plan,
                };
            }
            this.status.set("auto", result ? "saved" : "error");
        });
    }

    /** Battery, tariff, forecast: the entry reloads after a save, so everything is read again. */
    private saveSection(section: SectionId, message: Message): void {
        void this.withBusy(async () => {
            this.status.set(section, "saving");
            const result = await this.call<SaveResult>(message);
            this.status.set(section, result?.saved ? "saved" : "error");
            if (!result) return;
            this.errors = { ...this.errors, [section]: result.errors };
            if (!result.saved) return;
            window.clearTimeout(this.reloadTimer);
            this.reloadTimer = window.setTimeout(() => {
                this.reloadTimer = undefined;
                void this.load();
            }, RELOAD_MS);
        });
    }

    saveBattery(battery: BatteryForm): void {
        this.saveSection("battery", { type: "voltems/settings/battery", battery });
    }

    saveTariff(tariff: TariffDraft): void {
        this.saveSection("tariff", { type: "voltems/settings/tariff", ...tariff });
    }

    saveHeating(heating: HeatingForm): void {
        this.saveSection("heating", { type: "voltems/settings/heating", ...heating });
    }

    saveForecast(forecast: ForecastDraft): void {
        this.saveSection("forecast", { type: "voltems/settings/solcast", ...forecast });
    }

    /** Profiles and installation: stored without reloading VoltEMS (schedule/settings). */
    async saveProfiles(detail: ProfilesSaveDetail): Promise<boolean> {
        let saved = false;
        await this.withBusy(async () => {
            this.status.set("profiles", "saving");
            const view = await this.call<ScheduleView>({
                type: "voltems/schedule/settings",
                ...detail,
            });
            this.status.set("profiles", view ? "saved" : "error");
            if (!view) return;
            this.schedule = view;
            saved = true;
        });
        return saved;
    }

    saveNotify(settings: NotifySettings): void {
        void this.withBusy(async () => {
            this.status.set("notify", "saving");
            const result = await this.call<NotifyView>({ type: "voltems/notify/set", settings });
            this.status.set("notify", result ? "saved" : "error");
            if (result) this.notify = result;
        });
    }

    /** An action with its error next to it (`area`), run while the forms are busy. */
    private act(area: "notify" | "backups", action: () => Promise<boolean>): void {
        void this.actions.run(area, async () => {
            let done = false;
            await this.withBusy(async () => {
                done = await action();
            });
            return done;
        });
    }

    summaryNow(): void {
        this.act("notify", async () => {
            const result = await this.call<{ sent: boolean }>({ type: "voltems/notify/summary" });
            if (result) {
                this.message = t(
                    result.sent ? "settings.notify.summary_sent" : "settings.notify.summary_empty",
                );
            }
            return result !== undefined;
        });
    }

    testNotify(): void {
        this.act("notify", async () => {
            const sent = await this.call({ type: "voltems/notify/test" });
            if (sent !== undefined) this.message = t("settings.notify.test_sent");
            return sent !== undefined;
        });
    }

    restore(id: string): void {
        this.act("backups", async () => {
            const done = await this.call({ type: "voltems/backup/restore", backup_id: id });
            if (done !== undefined) this.message = t("settings.backups.applied");
            return done !== undefined;
        });
    }

    exportFile(includeSecrets: boolean): void {
        this.act("backups", async () => {
            const payload = await this.call<object>({
                type: "voltems/config/export",
                include_secrets: includeSecrets,
            });
            if (!payload) return false;
            const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
            const url = URL.createObjectURL(blob);
            const link = document.createElement("a");
            link.href = url;
            link.download = `voltems-${new Date().toISOString().slice(0, 10)}.json`;
            link.click();
            URL.revokeObjectURL(url);
            return true;
        });
    }

    /** Import a file: without `confirm` only what it would change; busy while it runs. */
    importFile(payload: unknown, confirm: boolean): void {
        void this.withBusy(async () => {
            const hass = this.hass();
            if (!hass) return;
            try {
                const result = await hass.connection.sendMessagePromise<{
                    applied: boolean;
                    changes: Record<string, string>;
                }>({ type: "voltems/config/import", payload, confirm });
                this.preview = { changes: result.changes };
                if (result.applied) {
                    this.preview = undefined;
                    this.message = t("settings.backups.applied");
                }
            } catch (err) {
                const code = (err as { code?: string }).code ?? "error";
                this.preview = { error: code };
            }
        });
    }
}
