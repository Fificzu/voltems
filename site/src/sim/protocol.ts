/**
 * Messages of the simulator (D-148): page (bar) <-> panel frame, panel frame <-> Python worker.
 */

/** The bar's fields (sim/voltems_sim/config.py, SimConfig). */
export interface SimConfig {
    house: string;
    latitude: number;
    longitude: number;
    pv_kwp: number;
    tilt: number;
    azimuth: number;
    inverter: string;
    export_limit_w: number;
    battery_kwh: number;
    reserve_soc: number;
    annual_kwh: number;
    profile: string;
    addons: string[];
    osd: string;
    product: string;
    weather: "live" | "sunny" | "variable" | "cloudy";
}

export type Stage = "python" | "data" | "plan" | "ready" | "error";

/** Frame -> page. */
export type FrameMessage =
    | { type: "sim/ready" }
    | {
          type: "sim/status";
          stage: Stage;
          detail?: string;
          /** Python download progress, 0..1 (stage "python"). */
          progress?: number;
          fallbackPrices?: boolean;
          noWeather?: boolean;
          noTomorrow?: boolean;
      }
    | { type: "sim/config"; config: SimConfig }
    | { type: "sim/invalid"; field: string }
    | { type: "sim/products"; osd: string; products: ProductChoice[] };

/** Page -> frame. */
export type PageMessage =
    /** ``reset``: start from the house preset (only ``house`` is kept from ``config``). */
    | { type: "sim/configure"; config: Partial<SimConfig>; reset?: boolean }
    | { type: "sim/products"; osd: string }
    | { type: "sim/theme"; dark: boolean }
    /** Move the simulated clock (ISO time), or back to now (``null``). */
    | { type: "sim/time"; at: string | null };

export interface ProductChoice {
    value: string;
    seller: string;
    tariff: string;
    product: string;
    verified: boolean;
}

/** Frame -> worker. */
export type WorkerRequest =
    | {
          id: number;
          kind: "configure";
          config: string;
          data: string | null;
          now: string;
          today: string;
      }
    | { id: number; kind: "handle"; message: string }
    | { id: number; kind: "subscribe" }
    | { id: number; kind: "config" };

/** Worker -> frame. */
export type WorkerResponse =
    | { id: number; ok: true; value: string }
    | { id: number; ok: false; error: string }
    | { kind: "progress"; stage: "python"; progress: number }
    | { kind: "progress"; stage: "ready" }
    | { kind: "progress"; stage: "error"; detail: string };
