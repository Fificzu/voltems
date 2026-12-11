/**
 * Energy flow (D-037, D-038): node geometry, decomposition of the four power readings into
 * source -> sink flows, routes like Power Flow Card Plus around the inverter hub, and comet
 * parameters. Pure and testable.
 *
 * Sources: PV, grid import, battery discharge. Sinks: home, grid export, battery charge.
 * Home is always a sink. Sign convention (D-026): grid > 0 import, battery > 0 discharge.
 */

export type FlowNode = "pv" | "grid" | "home" | "battery";

/** SVG coordinates; labels sit outside the nodes, so the box is taller than wide. */
export const FLOW_VIEWBOX = { width: 320, height: 360 } as const;
export const HUB = { x: 160, y: 170, r: 24 } as const;
export const NODE_RADIUS = 38;
export const NODE_POSITIONS: Record<FlowNode, { x: number; y: number }> = {
    pv: { x: 160, y: 62 },
    grid: { x: 52, y: 170 },
    home: { x: 268, y: 170 },
    battery: { x: 160, y: 278 },
};

export type FlowSource = "pv" | "grid" | "battery";
export type FlowSink = "home" | "grid" | "battery";

export interface EnergyFlow {
    from: FlowSource;
    to: FlowSink;
    powerW: number;
}

export interface FlowReadings {
    pvW: number;
    gridW: number;
    batteryW: number;
    loadW: number;
}

/** Same idle band as V1: below this a route is drawn empty. */
export const FLOW_THRESHOLD_W = 20;

/**
 * Greedy allocation in the order an inverter actually prioritises energy: PV feeds the home
 * first, then the battery, then the grid; the battery covers the rest of the home before the
 * grid does. Conversion losses make the readings not balance exactly; flows are clamped so no
 * route ever exceeds what its source or sink reported.
 */
export function decomposeFlows(r: FlowReadings): EnergyFlow[] {
    const pv = Math.max(0, r.pvW);
    const load = Math.max(0, r.loadW);
    const gridImport = Math.max(0, r.gridW);
    const gridExport = Math.max(0, -r.gridW);
    const discharge = Math.max(0, r.batteryW);
    const charge = Math.max(0, -r.batteryW);

    const pvHome = Math.min(pv, load);
    const pvBattery = Math.min(pv - pvHome, charge);
    const pvGrid = Math.min(pv - pvHome - pvBattery, gridExport);

    const batteryHome = Math.min(discharge, load - pvHome);
    const batteryGrid = Math.min(discharge - batteryHome, gridExport - pvGrid);

    const gridHome = Math.min(gridImport, load - pvHome - batteryHome);
    const gridBattery = Math.min(gridImport - gridHome, charge - pvBattery);

    const flows: EnergyFlow[] = [
        { from: "pv", to: "home", powerW: pvHome },
        { from: "pv", to: "battery", powerW: pvBattery },
        { from: "pv", to: "grid", powerW: pvGrid },
        { from: "battery", to: "home", powerW: batteryHome },
        { from: "battery", to: "grid", powerW: batteryGrid },
        { from: "grid", to: "home", powerW: gridHome },
        { from: "grid", to: "battery", powerW: gridBattery },
    ];
    return flows.filter((f) => f.powerW >= FLOW_THRESHOLD_W);
}

// ── geometry (same node positions as V1) ─────────────────────────────────────

export type RouteId =
    | "pv-home"
    | "pv-grid"
    | "pv-battery"
    | "grid-home"
    | "grid-battery"
    | "battery-home";

/**
 * Routes like Power Flow Card Plus: straight routes cross through the inverter hub; the other
 * routes are wide, smooth quarter curves between neighbouring nodes. Each curve leaves the
 * PV/battery node vertically and enters the grid/home node horizontally, at a small offset from
 * the axes, with its control point in the corner, so it stays well clear of the hub.
 */
const LANE = 20; // offset of the curves from the axes
const P = NODE_POSITIONS;
const fmt = (n: number) => Number(n.toFixed(1));
/** Where a lane at LANE from the node centre leaves the node circle. */
const EXIT = Math.sqrt(NODE_RADIUS ** 2 - LANE ** 2);

function curve(from: FlowNode, to: FlowNode): string {
    const vertical = from === "pv" || from === "battery" ? from : to;
    const horizontal = vertical === from ? to : from;
    const sx = P[horizontal].x > HUB.x ? 1 : -1;
    const sy = P[vertical].y < HUB.y ? -1 : 1;
    const v = { x: HUB.x + sx * LANE, y: P[vertical].y - sy * EXIT };
    const h = { x: P[horizontal].x - sx * EXIT, y: HUB.y + sy * LANE };
    const corner = { x: v.x, y: h.y };
    const [a, b] = vertical === from ? [v, h] : [h, v];
    return `M ${fmt(a.x)} ${fmt(a.y)} Q ${fmt(corner.x)} ${fmt(corner.y)} ${fmt(b.x)} ${fmt(b.y)}`;
}

/** SVG path per route; each is drawn from its first node to its second node. */
export const ROUTES: Record<RouteId, string> = {
    "grid-home": `M ${P.grid.x + NODE_RADIUS} ${P.grid.y} L ${P.home.x - NODE_RADIUS} ${P.home.y}`,
    "pv-battery": `M ${P.pv.x} ${P.pv.y + NODE_RADIUS} L ${P.battery.x} ${P.battery.y - NODE_RADIUS}`,
    "pv-home": curve("pv", "home"),
    "pv-grid": curve("pv", "grid"),
    "battery-home": curve("battery", "home"),
    "grid-battery": curve("grid", "battery"),
};

/** Route for a flow, and whether particles travel against the route's drawing direction. */
export function routeFor(flow: EnergyFlow): { route: RouteId; reverse: boolean } {
    const key = `${flow.from}-${flow.to}`;
    if (key in ROUTES) return { route: key as RouteId, reverse: false };
    const back = `${flow.to}-${flow.from}`;
    if (back in ROUTES) return { route: back as RouteId, reverse: true };
    throw new Error(`No route for ${key}`);
}

/** Share of each source in what the home consumes (for the segmented home ring). */
export function homeShares(flows: readonly EnergyFlow[]): { source: FlowSource; share: number }[] {
    const toHome = flows.filter((f) => f.to === "home");
    const total = toHome.reduce((sum, f) => sum + f.powerW, 0);
    if (total <= 0) return [];
    return toHome.map((f) => ({ source: f.from, share: f.powerW / total }));
}

// ── comets on LED-dot routes ─────────────────────────────────────────────────

export interface CometParams {
    /** Distance between comets along the route (px in viewBox units). */
    period: number;
    durationS: number;
    /** Head dot diameter. */
    head: number;
}

/** Tail: dots behind the head, each smaller and fainter (spacing in px). */
export const COMET_TAIL = { dots: 5, spacing: 3.4 } as const;

/**
 * More power: denser, faster, slightly bigger comets, in five steps only: the panel updates every
 * few seconds and changing SMIL timing on every small power change would make the comets jump.
 */
export function cometParams(powerW: number): CometParams {
    const lo = Math.log10(FLOW_THRESHOLD_W);
    const hi = Math.log10(12_000);
    const raw = Math.min(1, Math.max(0, (Math.log10(Math.max(powerW, 1)) - lo) / (hi - lo)));
    const step = Math.round(raw * 4); // 0..4
    const period = [40, 33, 27, 23, 20][step] as number; // tail is 17 px: comets never overlap
    const speed = [30, 42, 58, 78, 100][step] as number; // px per second
    return { period, durationS: Number((period / speed).toFixed(2)), head: 2.6 + step * 0.2 };
}

/** Per tail dot (0 = head): stroke width and opacity. */
export function tailDot(index: number, head: number): { width: number; opacity: number } {
    const k = index / COMET_TAIL.dots;
    return {
        width: Number((head * (1 - 0.55 * k)).toFixed(2)),
        opacity: Number((1 - 0.85 * k).toFixed(2)),
    };
}
