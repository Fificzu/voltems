import "@fontsource-variable/schibsted-grotesk/wght.css";
import "./styles/site.css";
import { wireGalleryTabs, wireLightbox } from "./gallery";
import type { HeroPlan } from "./plan-day";
import { wireThemeToggle } from "./theme";

wireThemeToggle();
wireGalleryTabs();
wireLightbox();

const planHost = document.getElementById("plan-day");
if (planHost) {
    void Promise.all([import("./plan-day"), import("./data/hero-plan.json")]).then(
        ([{ mountPlanDay }, data]) => mountPlanDay(planHost, data.default as unknown as HeroPlan),
    );
}

// Someone heading to the simulator: fetch its Python in the background (HTTP cache), so the
// simulator starts sooner. Only after a pointer or focus on a link to it, never on page load.
let prefetched = false;
function prefetchSimulator(): void {
    if (prefetched) return;
    prefetched = true;
    const python = ["pyodide.mjs", "pyodide.asm.mjs", __VOLTEMS_PACKAGE__];
    for (const file of [...python, ...Object.keys(__PYODIDE_FILES__)]) {
        const link = document.createElement("link");
        link.rel = "prefetch";
        link.href = `${__PYODIDE_BASE__}${file}`;
        document.head.append(link);
    }
}
for (const link of document.querySelectorAll<HTMLAnchorElement>('a[href="/symulator/"]')) {
    link.addEventListener("pointerenter", prefetchSimulator, { once: true });
    link.addEventListener("focus", prefetchSimulator, { once: true });
}
