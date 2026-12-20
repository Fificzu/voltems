import { mdiBatteryHigh, mdiHomeOutline, mdiSolarPower, mdiTransmissionTower } from "@mdi/js";
import { css, html, LitElement, svg } from "lit";
import { repeat } from "lit/directives/repeat.js";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { batteryActivity } from "../lib/battery";
import {
    COMET_TAIL,
    cometParams,
    decomposeFlows,
    type EnergyFlow,
    FLOW_VIEWBOX,
    type FlowNode,
    type FlowSource,
    HUB,
    homeShares,
    NODE_POSITIONS,
    NODE_RADIUS,
    ROUTES,
    type RouteId,
    routeFor,
    tailDot,
} from "../lib/flow";
import { formatPercent, formatPower, MISSING } from "../lib/format";
import type { InverterStatePayload } from "../types/payload";

const ICONS: Record<FlowNode, string> = {
    pv: mdiSolarPower,
    grid: mdiTransmissionTower,
    home: mdiHomeOutline,
    battery: mdiBatteryHigh,
};
const NODES: readonly FlowNode[] = ["pv", "grid", "home", "battery"];

/** VoltEMS mark (assets/logo/*_mini.png traced, 600 x 600 canvas): the "V" and the bolt. */
const MARK_V = "M120 150H197L246 376L268 340H330L293 432L270 465H193Z";
const MARK_BOLT = "M485 42L287 313H368L268 555L487 244H403Z";
const MARK_CENTER = { x: 303.5, y: 298.5 };
const MARK_HEIGHT = 513;
const MARK_SIZE = 30; // hub disc radius 24
const RING = 2 * Math.PI * NODE_RADIUS;
const SOC_SEGMENTS = 10;

/**
 * Energy flow (D-038, chosen V3 of D-037): four nodes around a glowing inverter hub, routes like
 * Power Flow Card Plus drawn as strings of small LED dots, and energy moving as glowing comets
 * in the colour of the source (PV yellow, grid blue, battery green; home is always a sink).
 *
 * Each comet layer is a dashed path (one round dot per period) whose dash offset is animated with
 * SMIL, so all dots of a comet move together. The hub (the VoltEMS mark) pulses while energy flows.
 * Up to 25 animated, glowing paths: they stop while the page is hidden or the flow off screen.
 */
export class VoltemsEnergyFlow extends LitElement {
    static override properties = {
        state: { attribute: false },
        locale: {},
    };

    declare state: InverterStatePayload | null;
    declare locale: string | undefined;
    private onScreen = true;
    private observer: IntersectionObserver | undefined;

    constructor() {
        super();
        this.state = null;
        this.locale = undefined;
    }

    override connectedCallback(): void {
        super.connectedCallback();
        document.addEventListener("visibilitychange", this.syncMotion);
        if (typeof IntersectionObserver !== "undefined") {
            this.observer = new IntersectionObserver((entries) => {
                const entry = entries[entries.length - 1];
                if (entry) this.onScreen = entry.isIntersecting;
                this.syncMotion();
            });
            this.observer.observe(this);
        }
    }

    override disconnectedCallback(): void {
        document.removeEventListener("visibilitychange", this.syncMotion);
        this.observer?.disconnect();
        this.observer = undefined;
        this.onScreen = true;
        super.disconnectedCallback();
    }

    protected override firstUpdated(): void {
        this.syncMotion();
    }

    /** Run the comets (SMIL) and the hub pulse (CSS) only while someone can see them. */
    private readonly syncMotion = (): void => {
        const run = this.onScreen && !document.hidden;
        this.toggleAttribute("paused", !run);
        const svgRoot = this.renderRoot.querySelector("svg");
        if (!svgRoot) return;
        if (run) svgRoot.unpauseAnimations?.();
        else svgRoot.pauseAnimations?.();
    };

    private renderMark(height: number) {
        const k = height / MARK_HEIGHT;
        const x = HUB.x - MARK_CENTER.x * k;
        const y = HUB.y - MARK_CENTER.y * k;
        return svg`<g class="mark" transform=${`translate(${x} ${y}) scale(${k})`}>
            <path class="mark-v" d=${MARK_V}></path>
            <path class="hub-icon mark-bolt" d=${MARK_BOLT}></path>
        </g>`;
    }

    private flows(): EnergyFlow[] {
        const s = this.state;
        if (!s) return [];
        return decomposeFlows({
            pvW: s.pv_power_w,
            gridW: s.grid_power_w,
            batteryW: s.battery_power_w,
            loadW: s.load_power_w,
        });
    }

    private renderRoutes(flows: EnergyFlow[]) {
        const active = new Map<RouteId, FlowSource>();
        for (const f of flows) active.set(routeFor(f).route, f.from);
        return (Object.keys(ROUTES) as RouteId[]).map((id) => {
            const source = active.get(id);
            return svg`<path class=${source ? `string on src-${source}` : "string"} d=${ROUTES[id]}></path>`;
        });
    }

    private renderComets(flows: EnergyFlow[]) {
        return repeat(
            flows,
            (f) => `${f.from}>${f.to}`,
            (f) => {
                const { route, reverse } = routeFor(f);
                const c = cometParams(f.powerW);
                // Forward motion = decreasing dash offset; the tail sits behind the head.
                const step = reverse ? c.period : -c.period;
                const tailSign = reverse ? -1 : 1;
                const dots = Array.from({ length: COMET_TAIL.dots }, (_, i) => {
                    const dot = tailDot(i, c.head);
                    const from = i * COMET_TAIL.spacing * tailSign;
                    return svg`<path class=${i === 0 ? "comet head" : "comet"} d=${ROUTES[route]}
                        stroke-width=${dot.width} opacity=${dot.opacity}
                        stroke-dasharray=${`0.01 ${c.period - 0.01}`} stroke-dashoffset=${from}>
                        <animate attributeName="stroke-dashoffset" from=${from} to=${from + step}
                            dur=${`${c.durationS}s`} repeatCount="indefinite"></animate>
                    </path>`;
                });
                return svg`<g class=${`comets src-${f.from}`}>${dots}</g>`;
            },
        );
    }

    /** The VoltEMS mark in the hub disc (D-090): muted at rest, the bolt glows while energy flows. */
    private renderHub(active: boolean) {
        return svg`<g class=${active ? "hub active" : "hub"}>
            <circle class="hub-glow" cx=${HUB.x} cy=${HUB.y} r=${HUB.r + 4}></circle>
            <circle class="hub-core" cx=${HUB.x} cy=${HUB.y} r=${HUB.r}></circle>
            ${this.renderMark(MARK_SIZE)}
        </g>`;
    }

    private value(node: FlowNode): string {
        const s = this.state;
        if (!s) return MISSING;
        const watts = {
            pv: s.pv_power_w,
            grid: s.grid_power_w,
            home: s.load_power_w,
            battery: s.battery_power_w,
        }[node];
        return formatPower(watts, this.locale);
    }

    /** Small direction caption under the value (grid import/export, battery charge/discharge). */
    private caption(node: FlowNode): string {
        const s = this.state;
        if (!s) return "";
        if (node === "grid" && Math.abs(s.grid_power_w) >= 20) {
            return s.grid_power_w > 0 ? t("flow.caption.import") : t("flow.caption.export");
        }
        if (node === "battery") {
            const activity = batteryActivity(s.battery_power_w);
            return activity === "idle" ? "" : t(`battery.activity.${activity}`);
        }
        return "";
    }

    private renderHomeRing(flows: EnergyFlow[]) {
        const { x, y } = NODE_POSITIONS.home;
        let offset = 0;
        return homeShares(flows).map(({ source, share }) => {
            const length = share * RING;
            const arc = svg`<circle class=${`share src-${source}`} cx=${x} cy=${y} r=${NODE_RADIUS}
                stroke-dasharray=${`${Math.max(0, length - 2)} ${RING}`} stroke-dashoffset=${-offset}
                transform=${`rotate(-90 ${x} ${y})`}></circle>`;
            offset += length;
            return arc;
        });
    }

    private renderNode(node: FlowNode, flows: EnergyFlow[]) {
        const { x, y } = NODE_POSITIONS[node];
        const caption = this.caption(node);
        const labelY = {
            pv: y - NODE_RADIUS - 12,
            grid: y - NODE_RADIUS - 10,
            home: y - NODE_RADIUS - 10,
            battery: y + NODE_RADIUS + 36, // below the SOC bar
        }[node];
        return svg`<g class=${`node node-${node}`}>
            <circle class="disc" cx=${x} cy=${y} r=${NODE_RADIUS}></circle>
            ${
                node === "home"
                    ? this.renderHomeRing(flows)
                    : svg`<circle class="ring" cx=${x} cy=${y} r=${NODE_RADIUS}></circle>`
            }
            <path class="icon" transform=${`translate(${x - 11} ${y - (caption ? 34 : 25)}) scale(0.92)`} d=${ICONS[node]}></path>
            <text class="val" x=${x} y=${y + (caption ? 3 : 13)} text-anchor="middle">${this.value(node)}</text>
            ${caption ? svg`<text class="cap" x=${x} y=${y + 14} text-anchor="middle">${caption}</text>` : null}
            <text class="lbl" x=${x} y=${labelY} text-anchor="middle">${t(`flow.${node}`)}${
                node === "battery" ? this.socLabel() : null
            }</text>
        </g>`;
    }

    /** SOC next to the BATERIA label, so the bar has a number (it is also on the battery card). */
    private socLabel() {
        const soc = this.state?.battery_soc;
        if (soc === null || soc === undefined) return null;
        return svg`<tspan class="soc" dx="6">${formatPercent(soc, this.locale)}</tspan>`;
    }

    private renderSoc() {
        const soc = this.state?.battery_soc;
        const { x, y } = NODE_POSITIONS.battery;
        const width = 6;
        const gap = 3;
        const total = SOC_SEGMENTS * width + (SOC_SEGMENTS - 1) * gap;
        const filled = soc === undefined ? 0 : Math.round((soc / 100) * SOC_SEGMENTS);
        const top = y + NODE_RADIUS + 10;
        return svg`<g aria-hidden="true">${Array.from(
            { length: SOC_SEGMENTS },
            (_, i) =>
                svg`<rect x=${x - total / 2 + i * (width + gap)} y=${top} width=${width} height="9" rx="2" class=${i < filled ? "seg on" : "seg"}></rect>`,
        )}</g>`;
    }

    override render() {
        const flows = this.flows();
        const aria = this.state
            ? t("flow.aria", {
                  pv: this.value("pv"),
                  grid: this.value("grid"),
                  battery: this.value("battery"),
                  home: this.value("home"),
              })
            : t("flow.aria_no_data");
        return html`<svg viewBox="0 0 ${FLOW_VIEWBOX.width} ${FLOW_VIEWBOX.height}" role="img" aria-label=${aria}>
            ${this.renderRoutes(flows)} ${this.renderComets(flows)} ${this.renderHub(flows.length > 0)}
            ${NODES.map((n) => this.renderNode(n, flows))} ${this.renderSoc()}
        </svg>`;
    }

    static override styles = css`
        :host {
            display: block;
        }
        svg {
            display: block;
            width: 100%;
            max-width: 440px;
            margin: 0 auto;
            overflow: visible;
        }
        .src-pv {
            --c: var(--vem-flow-pv);
        }
        .src-grid {
            --c: var(--vem-flow-grid);
        }
        .src-battery {
            --c: var(--vem-flow-battery);
        }

        /* routes: strings of LED dots */
        .string {
            fill: none;
            stroke: var(--vem-surface-3);
            stroke-width: 1.6;
            stroke-linecap: round;
            stroke-dasharray: 0.01 5;
        }
        .string.on {
            stroke: var(--c);
            stroke-opacity: 0.45;
        }

        /* comets */
        .comets {
            filter: drop-shadow(0 0 1.5px var(--c)) drop-shadow(0 0 4px var(--c));
        }
        .comet {
            fill: none;
            stroke: var(--c);
            stroke-linecap: round;
        }
        .comet.head {
            stroke: color-mix(in srgb, var(--c) 55%, #fff);
        }

        /* inverter hub: glows and pulses while energy flows */
        .hub-core {
            fill: var(--vem-surface-2);
            stroke: var(--vem-border);
            stroke-width: 1;
        }
        .hub-glow {
            fill: var(--vem-accent);
            opacity: 0;
            transform-box: fill-box;
            transform-origin: center;
        }
        .hub-icon {
            fill: var(--vem-text-3);
        }
        .hub.active .hub-glow {
            filter: blur(6px);
            animation: pulse 2.4s ease-in-out infinite;
        }
        .hub.active .hub-core {
            stroke: color-mix(in srgb, var(--vem-accent) 70%, transparent);
        }
        .hub.active .hub-icon {
            fill: var(--vem-accent);
            filter: drop-shadow(0 0 3px var(--vem-accent));
            animation: icon-pulse 2.4s ease-in-out infinite;
        }
        /* VoltEMS mark: the V follows the text colour, the bolt is the hub icon */
        .mark-v {
            fill: var(--vem-text-3);
        }
        .hub.active .mark-v {
            fill: var(--vem-text);
        }
        @keyframes pulse {
            0%,
            100% {
                transform: scale(0.92);
                opacity: 0.14;
            }
            50% {
                transform: scale(1.25);
                opacity: 0.4;
            }
        }
        @keyframes icon-pulse {
            0%,
            100% {
                opacity: 0.75;
            }
            50% {
                opacity: 1;
            }
        }

        /* nodes */
        .disc {
            fill: var(--vem-surface-2);
        }
        .ring {
            fill: none;
            stroke-width: 1.5;
            stroke: var(--c, var(--vem-border));
        }
        .node-pv {
            --c: var(--vem-flow-pv);
        }
        .node-grid {
            --c: var(--vem-flow-grid);
        }
        .node-battery {
            --c: var(--vem-flow-battery);
        }
        .node-pv .icon,
        .node-grid .icon,
        .node-battery .icon {
            fill: var(--c);
        }
        .node-home .icon {
            fill: var(--vem-text);
        }
        .node-home .disc {
            stroke: var(--vem-surface-3);
            stroke-width: 1.5;
        }
        .share {
            fill: none;
            stroke: var(--c);
            stroke-width: 2;
            stroke-linecap: round;
        }
        .val {
            fill: var(--vem-text);
            font-size: 12px;
            font-weight: 700;
            font-variant-numeric: tabular-nums;
        }
        /* 10.6 user units: at least 10 px on a 360 px phone (the drawing is 302 px wide there);
           higher in the disc and a little tighter, so "Rozładowanie" stays inside the ring. */
        .cap {
            fill: var(--vem-text-2);
            font-size: 10.6px;
            font-weight: 500;
            letter-spacing: -0.02em;
        }
        .lbl {
            fill: var(--vem-text-2);
            font-size: 12px;
            font-weight: 500;
            letter-spacing: 0.04em;
            text-transform: uppercase;
        }
        .lbl .soc {
            fill: var(--vem-flow-battery);
            font-weight: 700;
            letter-spacing: 0;
        }
        .seg {
            fill: var(--vem-surface-3);
        }
        .seg.on {
            fill: var(--vem-flow-battery);
        }

        :host([paused]) .hub-glow,
        :host([paused]) .hub-icon {
            animation-play-state: paused;
        }

        @media (prefers-reduced-motion: reduce) {
            .comets {
                display: none;
            }
            .hub.active .hub-glow,
            .hub.active .hub-icon {
                animation: none;
            }
        }
    `;
}

defineOnce("voltems-energy-flow", VoltemsEnergyFlow);
