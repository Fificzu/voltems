import { describe, expect, it } from "vitest";
import { describeIssue } from "../lib/issues";
import type { PlannedHour } from "../types/admin";
import type { AuditEventPayload } from "../types/schedule";
import { reasonText } from "./schedule-auto";
import { sectionNames } from "./settings-backups";
import { presetName } from "./settings-sections";
import { eventText } from "./view-log";

/** Backend codes the panel does not know read as words, never as the raw code (review 5.6). */
describe("codes from the backend", () => {
    it("data issues", () => {
        expect(describeIssue("field_status:battery_soc:unavailable")).toBe(
            "SOC baterii: encja niedostępna",
        );
        expect(describeIssue("field_status:new_field:new_status")).toBe(
            "Pole falownika: nieznany stan",
        );
        expect(describeIssue("something_new")).toContain("Nieznany problem");
    });

    it("backup sections", () => {
        expect(sectionNames({ battery: "changed", tariff: "added" })).toBe("bateria, taryfa");
        expect(sectionNames({ x_new: "changed", y_new: "changed" })).toBe("inne ustawienia");
        expect(sectionNames({})).toBe("");
    });

    it("plan reasons, log events and presets", () => {
        const hour = { reason: "brand_new", reason_params: {} } as unknown as PlannedHour;
        expect(reasonText(hour)).not.toContain("brand_new");
        const event = { key: "brand_new", params: {} } as unknown as AuditEventPayload;
        expect(eventText(event)).toBe("Zdarzenie bez opisu w tej wersji panelu.");
        expect(presetName("ha_solarman")).toBe("Solarman (ha-solarman)");
        expect(presetName("brand_new")).toBe("Inny preset");
    });
});
