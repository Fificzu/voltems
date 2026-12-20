/** Panel routes and navigation through HA's router (deep links: /voltems/<view>). */
import {
    mdiCalendarClock,
    mdiCash,
    mdiChartBar,
    mdiCog,
    mdiDotsHorizontal,
    mdiHomeLightningBolt,
    mdiNotebookOutline,
    mdiWeatherPartlyCloudy,
} from "@mdi/js";
import { afterOverlayBack, overlayOnTop } from "./overlay-history";

export type ViewId =
    | "status"
    | "prices"
    | "forecast"
    | "schedule"
    | "stats"
    | "log"
    | "settings"
    | "more";

export interface NavItem {
    id: ViewId;
    icon: string;
}

/** Phone bottom bar: five items, the rest lives under "more" (docs/06-ui.md). */
export const PHONE_NAV: readonly NavItem[] = [
    { id: "status", icon: mdiHomeLightningBolt },
    { id: "prices", icon: mdiCash },
    { id: "schedule", icon: mdiCalendarClock },
    { id: "stats", icon: mdiChartBar },
    { id: "more", icon: mdiDotsHorizontal },
];

export const MORE_ITEMS: readonly NavItem[] = [
    { id: "forecast", icon: mdiWeatherPartlyCloudy },
    { id: "log", icon: mdiNotebookOutline },
    { id: "settings", icon: mdiCog },
];

/** Desktop side bar: everything. */
export const DESKTOP_NAV: readonly NavItem[] = [
    PHONE_NAV[0] as NavItem,
    PHONE_NAV[1] as NavItem,
    MORE_ITEMS[0] as NavItem,
    PHONE_NAV[2] as NavItem,
    PHONE_NAV[3] as NavItem,
    MORE_ITEMS[1] as NavItem,
    MORE_ITEMS[2] as NavItem,
];

const VIEWS: ReadonlySet<string> = new Set<ViewId>([
    "status",
    "prices",
    "forecast",
    "schedule",
    "stats",
    "log",
    "settings",
    "more",
]);

/** View for HA's `route.path` ("", "/", "/prices", "/prices/extra" ...). Unknown -> status. */
export function viewFromPath(path: string | undefined): ViewId {
    const first = (path ?? "").split("/").filter(Boolean)[0] ?? "status";
    return VIEWS.has(first) ? (first as ViewId) : "status";
}

export function pathForView(prefix: string, view: ViewId): string {
    return view === "status" ? prefix : `${prefix}/${view}`;
}

/**
 * Navigate inside HA without a reload (same mechanism as HA's own `navigate()`). The history
 * entry of an open sheet (same URL, lib/overlay-history) is replaced rather than left under the
 * new page, and a sheet's pending back lands first so it cannot undo the navigation.
 */
export function navigate(path: string, replace = false): void {
    afterOverlayBack(() => {
        const sheet = overlayOnTop();
        if (replace || sheet) {
            window.history.replaceState(sheet ? null : window.history.state, "", path);
        } else {
            window.history.pushState(null, "", path);
        }
        window.dispatchEvent(
            new CustomEvent("location-changed", { detail: { replace: replace || sheet } }),
        );
    });
}
