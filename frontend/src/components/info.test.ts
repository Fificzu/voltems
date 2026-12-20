// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from "vitest";
import "./voltems-info";
import type { VoltemsInfo } from "./voltems-info";

afterEach(() => {
    document.body.innerHTML = "";
});

describe("info toggle (review 20.12, 5.9)", () => {
    it("shows the explanation on tap and hides it on a tap outside or Escape", async () => {
        const el = document.createElement("voltems-info") as VoltemsInfo;
        el.text = "Brak wzorca: nic do porównania.";
        document.body.appendChild(el);
        await el.updateComplete;
        const q = el.shadowRoot?.querySelector<HTMLButtonElement>(".q");
        expect(q?.getAttribute("aria-label")).toBe("Co to znaczy?");
        expect(el.shadowRoot?.querySelector(".tip")).toBeNull();
        q?.click();
        await el.updateComplete;
        expect(el.shadowRoot?.querySelector(".tip")?.textContent).toBe(
            "Brak wzorca: nic do porównania.",
        );
        expect(q?.getAttribute("aria-expanded")).toBe("true");
        document.body.click();
        await el.updateComplete;
        expect(el.shadowRoot?.querySelector(".tip")).toBeNull();
        q?.click();
        await el.updateComplete;
        q?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
        await el.updateComplete;
        expect(el.open).toBe(false);
    });
});
