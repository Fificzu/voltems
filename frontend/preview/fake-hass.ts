/**
 * A stand-in for Home Assistant around the panel: the UI preview (`npm run preview:ui`) and the
 * voltems.pl simulator (D-148) both mount the real panel with it. Messages go to a router the
 * caller provides; errors reject like home-assistant-js-websocket ({ code, message }).
 */
import type { HomeAssistant, VoltemsPanelConfig } from "../src/types/hass";
import type { VoltemsPayload } from "../src/types/payload";
import "../src/voltems-panel";
import type { VoltemsPanel } from "../src/voltems-panel";

export type Message = { type: string; [key: string]: unknown };
export type Router = (msg: Message) => Promise<unknown> | unknown;

/** A command error with the integration's code, as the websocket client rejects it. */
export class CommandError extends Error {
    constructor(
        readonly code: string,
        message = code,
    ) {
        super(message);
    }
}

export interface FakeHassOptions {
    route: Router;
    /** Called with the push function when the panel subscribes; push a payload on every change. */
    onSubscribe: (push: (payload: VoltemsPayload) => void) => void;
    dark: boolean;
}

export function createFakeHass({ route, onSubscribe, dark }: FakeHassOptions): HomeAssistant {
    return {
        connection: {
            sendMessagePromise: async <T>(msg: Message): Promise<T> => (await route(msg)) as T,
            subscribeMessage: async <T>(callback: (message: T) => void) => {
                onSubscribe((payload) => callback(payload as T));
                return async () => undefined;
            },
        },
        connected: true,
        language: "pl",
        locale: { language: "pl", number_format: "language", time_format: "24" },
        themes: { darkMode: dark },
        config: { time_zone: "Europe/Warsaw" },
    } as unknown as HomeAssistant;
}

export interface MountOptions {
    narrow: boolean;
    view: string;
    config: VoltemsPanelConfig;
    parent?: HTMLElement;
}

/** Mount the panel and stand in for HA's router (follow the panel's navigate() calls). */
export function mountPanel(hass: HomeAssistant, options: MountOptions): VoltemsPanel {
    const panel = document.createElement("voltems-panel") as VoltemsPanel;
    panel.hass = hass;
    panel.narrow = options.narrow;
    panel.route = { prefix: "/voltems", path: options.view ? `/${options.view}` : "" };
    panel.panel = {
        component_name: "custom",
        url_path: "voltems",
        title: "VoltEMS",
        config: options.config,
    };
    (options.parent ?? document.body).appendChild(panel);
    window.addEventListener("location-changed", () => {
        panel.route = { prefix: "/voltems", path: location.pathname.replace(/^\/voltems/, "") };
    });
    return panel;
}
