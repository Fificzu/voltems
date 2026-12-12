// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from "vitest";
import {
    type EntityOption,
    filterOptions,
    fold,
    SEARCH_FROM,
    type VoltemsEntityPicker,
} from "./voltems-entity-picker";

const ALERT: EntityOption = {
    entity_id: "binary_sensor.imgw_burze",
    name: "Ostrzeżenie IMGW: burze",
    suggested: true,
};
const OTHERS: EntityOption[] = Array.from({ length: SEARCH_FROM }, (_, i) => ({
    entity_id: `binary_sensor.door_${i}`,
    name: i === 0 ? "Łazienka: okno" : `Drzwi ${i}`,
    suggested: false,
}));

async function picker(options: EntityOption[], value: string | null): Promise<VoltemsEntityPicker> {
    const el = document.createElement("voltems-entity-picker") as VoltemsEntityPicker;
    el.options = options;
    el.value = value;
    el.offLabel = "Wyłączona";
    document.body.appendChild(el);
    await el.updateComplete;
    return el;
}

function optionValues(el: VoltemsEntityPicker): string[] {
    return [...(el.shadowRoot?.querySelectorAll("option") ?? [])].map((o) => o.value);
}

async function search(el: VoltemsEntityPicker, query: string): Promise<void> {
    const input = el.shadowRoot?.querySelector("input");
    if (!input) throw new Error("no search box");
    input.value = query;
    input.dispatchEvent(new Event("input"));
    await el.updateComplete;
}

afterEach(() => {
    document.body.innerHTML = "";
});

describe("fold / filterOptions", () => {
    it("ignores case and Polish diacritics", () => {
        expect(fold("Ostrzeżenie ŁAZIENKA")).toBe("ostrzezenie lazienka");
    });

    it("matches every word in the name or the entity id", () => {
        const all = [ALERT, ...OTHERS];
        expect(filterOptions(all, "ostrzez").map((o) => o.entity_id)).toEqual([ALERT.entity_id]);
        expect(filterOptions(all, "imgw burze")).toEqual([ALERT]);
        expect(filterOptions(all, "lazienka")).toEqual([OTHERS[0]]);
        expect(filterOptions(all, "door_3").map((o) => o.name)).toEqual(["Drzwi 3"]);
        expect(filterOptions(all, "  ")).toHaveLength(all.length);
        expect(filterOptions(all, "burze drzwi")).toEqual([]);
    });
});

describe("voltems-entity-picker", () => {
    it("short list: no search box, no groups without suggestions", async () => {
        const el = await picker(OTHERS.slice(0, 3), null);
        expect(el.shadowRoot?.querySelector("input")).toBeNull();
        expect(el.shadowRoot?.querySelector("optgroup")).toBeNull();
        expect(optionValues(el)).toEqual(["", ...OTHERS.slice(0, 3).map((o) => o.entity_id)]);
    });

    it("long list: suggestions in their own group, search narrows the list", async () => {
        const el = await picker([ALERT, ...OTHERS], null);
        const groups = [...(el.shadowRoot?.querySelectorAll("optgroup") ?? [])];
        expect(groups.map((g) => g.label)).toEqual(["Sugerowane", "Pozostałe"]);
        expect(groups[0]?.querySelectorAll("option")).toHaveLength(1);
        await search(el, "drzwi 2");
        expect(optionValues(el)).toEqual(["", "binary_sensor.door_2"]);
        expect(el.shadowRoot?.textContent).toContain(`Pasuje 1 z ${SEARCH_FROM + 1}`);
        await search(el, "nic takiego");
        expect(optionValues(el)).toEqual([""]);
        expect(el.shadowRoot?.textContent).toContain("Nic nie pasuje");
    });

    it("keeps the chosen entity when the search hides it or HA no longer has it", async () => {
        const el = await picker([ALERT, ...OTHERS], ALERT.entity_id);
        await search(el, "drzwi 2");
        expect(optionValues(el)).toEqual(["", ALERT.entity_id, "binary_sensor.door_2"]);
        expect(el.shadowRoot?.querySelector("select")?.value).toBe(ALERT.entity_id);
        const gone = await picker([ALERT], "binary_sensor.removed");
        expect(optionValues(gone)).toContain("binary_sensor.removed");
        expect(gone.shadowRoot?.querySelector("select")?.value).toBe("binary_sensor.removed");
    });

    it("fires change with the entity, or null for off", async () => {
        const el = await picker([ALERT, ...OTHERS], null);
        const got: (string | null)[] = [];
        el.addEventListener("change", (e) =>
            got.push((e as CustomEvent<{ value: string | null }>).detail.value),
        );
        const select = el.shadowRoot?.querySelector("select");
        if (!select) throw new Error("no select");
        select.value = ALERT.entity_id;
        select.dispatchEvent(new Event("change"));
        select.value = "";
        select.dispatchEvent(new Event("change"));
        expect(got).toEqual([ALERT.entity_id, null]);
    });
});
