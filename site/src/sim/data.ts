/**
 * Live data for the simulator, fetched by the browser (both APIs allow any origin, D-148):
 * PSE RCE for the last week, today and tomorrow, and Open-Meteo irradiance for the roof.
 * Finished days are cached in localStorage; the weather for 30 minutes.
 */

const PSE = "https://api.raporty.pse.pl/api/rce-pln";
const METEO = "https://api.open-meteo.com/v1/forecast";
const MODELS = "icon_seamless,ecmwf_ifs025,gfs_seamless";
const MAX_PAGES = 10;
const MIN_QUARTERS = 92; // a DST day in spring has 92 quarters
const METEO_TTL_MS = 30 * 60_000;
const HISTORY_DAYS = 7;
const KEY = "voltems.sim";

export type RceRecord = Record<string, unknown>;

export interface SimData {
    rce: Record<string, RceRecord[]>;
    meteo: unknown | null;
}

/** Local (Europe/Warsaw) date of ``moment`` shifted by ``days``, as YYYY-MM-DD. */
export function warsawDay(moment: Date, days = 0): string {
    const parts = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Europe/Warsaw",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
    }).format(moment);
    const [y, m, d] = parts.split("-").map(Number) as [number, number, number];
    const shifted = new Date(Date.UTC(y, m - 1, d + days));
    return shifted.toISOString().slice(0, 10);
}

export function rceUrl(day: string): string {
    const filter = `$filter=business_date eq '${day}'`;
    return `${PSE}?${filter}&$select=dtime_utc,rce_pln,business_date,publication_ts`;
}

function cached<T>(key: string): T | undefined {
    try {
        const raw = localStorage.getItem(`${KEY}.${key}`);
        return raw === null ? undefined : (JSON.parse(raw) as T);
    } catch {
        return undefined;
    }
}

function store(key: string, value: unknown): void {
    try {
        localStorage.setItem(`${KEY}.${key}`, JSON.stringify(value));
    } catch {
        // storage full or disabled: fetch again next time
    }
}

/** All quarters of one business day (follows paging only within the PSE API). */
export async function fetchRceDay(day: string): Promise<RceRecord[]> {
    const hit = cached<RceRecord[]>(`rce.${day}`);
    if (hit) return hit;
    const records: RceRecord[] = [];
    let url: string | null = rceUrl(day);
    for (let page = 0; url !== null && page < MAX_PAGES; page++) {
        if (!url.startsWith(PSE)) break; // never follow a link to another host
        const response: Response = await fetch(url);
        if (!response.ok) throw new Error(`PSE HTTP ${response.status}`);
        const body = (await response.json()) as { value?: RceRecord[]; nextLink?: string };
        records.push(...(body.value ?? []));
        url = typeof body.nextLink === "string" && body.nextLink ? body.nextLink : null;
    }
    if (records.length >= MIN_QUARTERS) store(`rce.${day}`, records);
    return records;
}

export interface Roof {
    latitude: number;
    longitude: number;
    tilt: number;
    azimuth: number;
}

export function meteoUrl(roof: Roof): string {
    const params = new URLSearchParams({
        latitude: roof.latitude.toFixed(1),
        longitude: roof.longitude.toFixed(1),
        hourly: "global_tilted_irradiance,temperature_2m",
        tilt: String(roof.tilt),
        azimuth: String(roof.azimuth),
        timezone: "GMT",
        // The replayed week; its first local midnight is the evening before in UTC.
        past_days: String(HISTORY_DAYS + 1),
        forecast_days: "3",
        models: MODELS,
    });
    return `${METEO}?${params}`;
}

export async function fetchMeteo(roof: Roof): Promise<unknown> {
    const url = meteoUrl(roof);
    const hit = cached<{ at: number; url: string; body: unknown }>("meteo");
    if (hit && hit.url === url && Date.now() - hit.at < METEO_TTL_MS) return hit.body;
    const response = await fetch(url);
    if (!response.ok) throw new Error(`Open-Meteo HTTP ${response.status}`);
    const body: unknown = await response.json();
    store("meteo", { at: Date.now(), url, body });
    return body;
}

export interface Fetched {
    data: SimData;
    /** PSE did not answer for today: the simulator runs on a sample day of prices. */
    fallbackPrices: boolean;
    /** Open-Meteo did not answer: the simulator uses its clear-sky model. */
    noWeather: boolean;
    /** PSE has not published tomorrow yet (around 14:00): its sale prices are estimated. */
    noTomorrow: boolean;
}

/** Prices of the last week, today and tomorrow, and the weather for ``roof``. */
export async function fetchAll(roof: Roof, now = new Date(), weather = true): Promise<Fetched> {
    const days = Array.from({ length: HISTORY_DAYS + 2 }, (_, i) =>
        warsawDay(now, i - HISTORY_DAYS),
    );
    const results = await Promise.allSettled(days.map((d) => fetchRceDay(d)));
    const rce: Record<string, RceRecord[]> = {};
    results.forEach((r, i) => {
        if (r.status === "fulfilled" && r.value.length) rce[days[i] as string] = r.value;
    });
    const today = warsawDay(now);
    let fallbackPrices = false;
    if (!rce[today]) {
        const sample = (await import("./sample-rce.json")).default as {
            day: string;
            value: RceRecord[];
        };
        rce[today] = shiftDay(sample.value, sample.day, today);
        fallbackPrices = true;
    }
    let meteo: unknown | null = null;
    let noWeather = false;
    if (weather) {
        try {
            meteo = await fetchMeteo(roof);
        } catch {
            noWeather = true;
        }
    }
    const noTomorrow = !rce[warsawDay(now, 1)];
    return { data: { rce, meteo }, fallbackPrices, noWeather, noTomorrow };
}

/** A sample day's records re-dated from ``from`` to ``to`` (same quarters, same prices). */
export function shiftDay(records: RceRecord[], from: string, to: string): RceRecord[] {
    const offset = Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`);
    return records.map((r) => {
        const moved = new Date(
            Date.parse(`${String(r.dtime_utc ?? "").replace(" ", "T")}Z`) + offset,
        );
        return { ...r, dtime_utc: moved.toISOString().slice(0, 19).replace("T", " ") };
    });
}
