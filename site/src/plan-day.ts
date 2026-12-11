/**
 * "Jeden dzień z VoltEMS": the hero plan computed by the real planner (sim/hero_plan.py, D-148).
 *
 * The SOC curve and the sell price are an SVG; the action strip is a row of hour buttons (one
 * per hour, arrow keys move between them) and the chosen hour shows the planner's own reason in
 * the panel's words. Colours and labels are the panel's.
 */
import { t as tPanel } from "../../frontend/src/i18n/i18n";
import { t } from "./i18n/i18n";

export interface PlanHour {
    hour: number;
    action: "self_use" | "hold" | "grid_charge" | "battery_sell" | "pv_export";
    soc_end: number;
    buy: number;
    sell: number | null;
    pv: number;
    load: number;
    reason: string;
    reason_params: Record<string, number | string>;
}

export interface HeroPlan {
    soc_start: number;
    hours: PlanHour[];
}

const W = 960;
const SOC_TOP = 12;
const SOC_BOTTOM = 150;
const PRICE_BOTTOM = 210;
const PRICE_HEIGHT = 44;
const SVG_NS = "http://www.w3.org/2000/svg";

/** Panel mode colours (frontend/src/styles/controls.ts). */
export const ACTION_TONE: Record<PlanHour["action"], string> = {
    self_use: "normal",
    hold: "normal",
    grid_charge: "charge",
    battery_sell: "sell",
    pv_export: "sell",
};

const number = (value: number, digits = 2) =>
    new Intl.NumberFormat("pl-PL", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
    }).format(value);

/** Reason sentence with the planner's parameters formatted like the panel does. */
export function reasonText(hour: PlanHour): string {
    const params: Record<string, string> = {};
    for (const [key, value] of Object.entries(hour.reason_params)) {
        if (typeof value === "number") params[key] = number(value, key === "soc" ? 0 : 2);
        else if (key === "at") params[key] = value.slice(11, 16);
        else params[key] = value;
    }
    return tPanel(`plan.reason.${hour.reason}`, params);
}

/** x of the start of an hour column; the curve passes through the end of each hour. */
const x = (i: number, count: number) => (i / count) * W;
const ySoc = (soc: number) => SOC_BOTTOM - (soc / 100) * (SOC_BOTTOM - SOC_TOP);

export function socPath(plan: HeroPlan): string {
    const n = plan.hours.length;
    const points = [`M0 ${ySoc(plan.soc_start).toFixed(1)}`];
    plan.hours.forEach((h, i) => {
        points.push(`L${x(i + 1, n).toFixed(1)} ${ySoc(h.soc_end).toFixed(1)}`);
    });
    return points.join(" ");
}

function svgEl<K extends keyof SVGElementTagNameMap>(
    tag: K,
    attrs: Record<string, string | number>,
): SVGElementTagNameMap[K] {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    return el;
}

function chart(plan: HeroPlan): { svg: SVGSVGElement; guide: SVGRectElement } {
    const n = plan.hours.length;
    const svg = svgEl("svg", {
        viewBox: `0 0 ${W} ${PRICE_BOTTOM}`,
        preserveAspectRatio: "none",
        class: "plan-chart",
        "aria-hidden": "true",
    });
    for (const soc of [0, 50, 100]) {
        svg.append(svgEl("line", { x1: 0, x2: W, y1: ySoc(soc), y2: ySoc(soc), class: "grid" }));
    }
    const guide = svgEl("rect", { x: 0, y: 0, width: W / n, height: PRICE_BOTTOM, class: "guide" });
    svg.append(guide);
    const maxSell = Math.max(...plan.hours.map((h) => h.sell ?? 0), 1);
    plan.hours.forEach((h, i) => {
        if (h.sell === null) return;
        const height = (Math.max(h.sell, 0) / maxSell) * PRICE_HEIGHT;
        svg.append(
            svgEl("rect", {
                x: x(i, n) + 3,
                y: PRICE_BOTTOM - height,
                width: W / n - 6,
                height,
                rx: 2,
                class: h.action === "battery_sell" ? "price sold" : "price",
            }),
        );
    });
    const line = socPath(plan);
    svg.append(
        svgEl("path", { d: `${line} L${W} ${SOC_BOTTOM} L0 ${SOC_BOTTOM} Z`, class: "soc-area" }),
    );
    svg.append(svgEl("path", { d: line, class: "soc-line", pathLength: 1 }));
    return { svg, guide };
}

export function mountPlanDay(host: HTMLElement, plan: HeroPlan, initialHour = 15): void {
    const n = plan.hours.length;
    const { svg, guide } = chart(plan);

    const strip = document.createElement("div");
    strip.className = "plan-strip";
    strip.setAttribute("role", "radiogroup");
    strip.setAttribute("aria-label", t("plan.chart_label"));

    const detail = document.createElement("div");
    detail.className = "plan-detail";
    detail.setAttribute("aria-live", "polite");

    const buttons = plan.hours.map((h, i) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = `hour tone-${ACTION_TONE[h.action]}`;
        b.setAttribute("role", "radio");
        b.setAttribute(
            "aria-label",
            t("plan.hour_button", { hour: h.hour, action: tPanel(`plan.action.${h.action}`) }),
        );
        if (h.hour % 3 === 0) b.dataset.label = String(h.hour).padStart(2, "0");
        b.addEventListener("click", () => select(i));
        b.addEventListener("keydown", (e) => {
            const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
            if (!step) return;
            e.preventDefault();
            select((i + step + n) % n, true);
        });
        strip.append(b);
        return b;
    });

    function select(i: number, focus = false): void {
        const h = plan.hours[i];
        if (!h) return;
        buttons.forEach((b, j) => {
            b.setAttribute("aria-checked", String(j === i));
            b.tabIndex = j === i ? 0 : -1;
        });
        if (focus) buttons[i]?.focus();
        guide.setAttribute("x", String(x(i, n)));
        const tone = ACTION_TONE[h.action];
        const facts = [
            t("plan.soc", { soc: number(h.soc_end, 0) }),
            t("plan.buy", { value: number(h.buy) }),
            h.sell === null ? null : t("plan.sell", { value: number(h.sell) }),
            t("plan.pv", { value: number(h.pv, 1) }),
            t("plan.load", { value: number(h.load, 1) }),
        ].filter((f): f is string => f !== null);
        detail.replaceChildren();
        const head = document.createElement("p");
        head.className = "plan-detail-head";
        const time = document.createElement("strong");
        time.textContent = t("plan.hour", {
            from: String(h.hour).padStart(2, "0"),
            to: String((h.hour + 1) % 24).padStart(2, "0"),
        });
        const chip = document.createElement("span");
        chip.className = `chip tone-${tone}`;
        chip.textContent = tPanel(`plan.action.${h.action}`);
        head.append(time, chip);
        const reason = document.createElement("p");
        reason.className = "plan-reason";
        reason.textContent = reasonText(h);
        const list = document.createElement("ul");
        list.className = "plan-facts";
        for (const fact of facts) {
            const li = document.createElement("li");
            li.textContent = fact;
            list.append(li);
        }
        detail.append(head, reason, list);
    }

    const figure = document.createElement("div");
    figure.className = "plan-figure";
    figure.append(svg, strip);
    host.replaceChildren(figure, detail);
    select(
        Math.max(
            0,
            plan.hours.findIndex((h) => h.hour === initialHour),
        ),
    );

    // The one orchestrated moment of the page: the SOC curve draws once, when first seen.
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!reduce && "IntersectionObserver" in window) {
        host.classList.add("will-draw");
        const io = new IntersectionObserver(
            (entries) => {
                if (entries.some((e) => e.isIntersecting)) {
                    host.classList.add("drawn");
                    io.disconnect();
                }
            },
            { threshold: 0.4 },
        );
        io.observe(host);
    }
}
