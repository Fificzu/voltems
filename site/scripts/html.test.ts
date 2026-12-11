import { describe, expect, it } from "vitest";
import { expandHtml, icon } from "./html";

describe("site html expansion", () => {
    it("inserts partials, icons and the version", () => {
        const html = expandHtml(
            "<body><!-- @include header --><!-- @icon mdiGithub --> v%VOLTEMS_VERSION%</body>",
            {
                version: "1.0.0",
                readPartial: (name) => `<header>${name}</header>\n`,
            },
        );
        expect(html).toContain("<header>header</header>");
        expect(html).toContain('<svg viewBox="0 0 24 24"');
        expect(html).toContain("v1.0.0");
        expect(html).not.toContain("@include");
    });

    it("refuses unknown icons", () => {
        expect(() => icon("mdiNoSuchIcon")).toThrow();
    });

    it("finds the real partials", () => {
        expect(expandHtml("<!-- @include footer -->", { version: "x" })).toContain("GPL-3.0");
    });
});
