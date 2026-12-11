/**
 * Minimal subset of the Home Assistant frontend objects we rely on.
 * HA ships no public typings; extend only with what we actually use.
 */

export interface HassConnection {
    sendMessagePromise<T>(message: { type: string; [key: string]: unknown }): Promise<T>;
    /** Resubscribes automatically after a reconnect (home-assistant-js-websocket). */
    subscribeMessage<T>(
        callback: (message: T) => void,
        subscribeMessage: { type: string; [key: string]: unknown },
    ): Promise<() => Promise<void>>;
}

export interface HassLocale {
    language: string;
    number_format: string;
    time_format: string;
}

export interface HomeAssistant {
    connection: HassConnection;
    connected: boolean;
    language: string;
    locale: HassLocale;
    user?: { id: string; name: string; is_admin: boolean };
    config?: { time_zone: string };
    themes?: { darkMode?: boolean };
}

/** Route object HA passes to custom panels. */
export interface PanelRoute {
    prefix: string;
    path: string;
}

/** Panel config passed from the backend (`panel.py`). */
export interface VoltemsPanelConfig {
    version: string;
    dev: boolean;
    /** The voltems.pl simulator: no Home Assistant around the panel (D-148). */
    demo?: boolean;
}

export interface PanelInfo<C = Record<string, unknown>> {
    component_name: string;
    url_path: string;
    title: string | null;
    config: C;
}
