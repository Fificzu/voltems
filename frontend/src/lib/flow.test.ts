import { describe, expect, it } from "vitest";
import {
    COMET_TAIL,
    cometParams,
    decomposeFlows,
    homeShares,
    ROUTES,
    routeFor,
    tailDot,
} from "./flow";

const byRoute = (flows: ReturnType<typeof decomposeFlows>) =>
    Object.fromEntries(flows.map((f) => [`${f.from}>${f.to}`, Math.round(f.powerW)]));

describe("decomposeFlows", () => {
    it("night capture: grid feeds the home and charges the battery", () => {
        const flows = decomposeFlows({ pvW: 0, gridW: 8744.75, batteryW: -5270.4, loadW: 3272.2 });
        expect(byRoute(flows)).toEqual({ "grid>home": 3272, "grid>battery": 5270 });
    });

    it("sunny: PV feeds home first, then battery, then exports", () => {
        const flows = decomposeFlows({ pvW: 7820, gridW: -4980, batteryW: -2100, loadW: 740 });
        expect(byRoute(flows)).toEqual({ "pv>home": 740, "pv>battery": 2100, "pv>grid": 4980 });
    });

    it("evening: the battery covers the home", () => {
        expect(byRoute(decomposeFlows({ pvW: 0, gridW: 5, batteryW: 1200, loadW: 1200 }))).toEqual({
            "battery>home": 1200,
        });
    });

    it("selling from the battery: home first, the rest to the grid", () => {
        const flows = decomposeFlows({ pvW: 0, gridW: -4000, batteryW: 5000, loadW: 1000 });
        expect(byRoute(flows)).toEqual({ "battery>home": 1000, "battery>grid": 4000 });
    });

    it("cloudy noon: PV, battery and grid all feed the home", () => {
        const flows = decomposeFlows({ pvW: 800, gridW: 700, batteryW: 1500, loadW: 3000 });
        expect(byRoute(flows)).toEqual({ "pv>home": 800, "battery>home": 1500, "grid>home": 700 });
    });

    it("never invents energy: routes stay within what sources and sinks reported", () => {
        // losses: sources report more than the sinks
        const flows = decomposeFlows({ pvW: 0, gridW: 3500, batteryW: -3000, loadW: 300 });
        const total = flows.reduce((s, f) => s + f.powerW, 0);
        expect(total).toBeLessThanOrEqual(3500);
        expect(flows.every((f) => f.powerW >= 0)).toBe(true);
    });

    it("drops noise below the threshold", () => {
        expect(decomposeFlows({ pvW: 12, gridW: 3, batteryW: 0, loadW: 15 })).toEqual([]);
    });
});

describe("routes", () => {
    it("maps every possible flow to a route and direction", () => {
        expect(routeFor({ from: "pv", to: "home", powerW: 1 })).toEqual({
            route: "pv-home",
            reverse: false,
        });
        expect(routeFor({ from: "battery", to: "grid", powerW: 1 })).toEqual({
            route: "grid-battery",
            reverse: true,
        });
        expect(routeFor({ from: "battery", to: "home", powerW: 1 })).toEqual({
            route: "battery-home",
            reverse: false,
        });
    });

    it("has valid path data", () => {
        for (const d of Object.values(ROUTES)) expect(d).toMatch(/^M [\d.]+ [\d.]+ [LQ] /);
    });
});

describe("homeShares", () => {
    it("splits the home ring by source", () => {
        const flows = decomposeFlows({ pvW: 800, gridW: 700, batteryW: 1500, loadW: 3000 });
        const shares = Object.fromEntries(
            homeShares(flows).map((s) => [s.source, Number(s.share.toFixed(3))]),
        );
        expect(shares).toEqual({ pv: 0.267, battery: 0.5, grid: 0.233 });
        expect(homeShares([])).toEqual([]);
    });
});

describe("comets (V3)", () => {
    it("get denser and faster with power, in steps", () => {
        const small = cometParams(100);
        const big = cometParams(8000);
        expect(big.period).toBeLessThan(small.period);
        expect(big.period / big.durationS).toBeGreaterThan(small.period / small.durationS);
        expect(cometParams(4000)).toEqual(cometParams(4400));
    });

    it("tail dots shrink and fade behind the head", () => {
        const dots = Array.from({ length: COMET_TAIL.dots }, (_, i) => tailDot(i, 3));
        expect(dots[0]).toEqual({ width: 3, opacity: 1 });
        for (let i = 1; i < dots.length; i++) {
            expect(dots[i]?.width).toBeLessThan(dots[i - 1]?.width ?? 0);
            expect(dots[i]?.opacity).toBeLessThan(dots[i - 1]?.opacity ?? 0);
        }
    });
});
