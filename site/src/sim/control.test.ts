import { describe, expect, it } from "vitest";
import { ScheduleMock } from "../../../frontend/preview/schedule-mock";

/** The voltems.pl simulator lets visitors try control: it starts on and reaches no inverter. */
describe("simulator control (mock)", () => {
    const send = (mock: ScheduleMock) =>
        mock.handle({ type: "voltems/control/send" }) as { status: string; tou?: string };

    it("the UI preview stays before control is taken over", () => {
        const mock = new ScheduleMock();
        expect(mock.controlEnabled).toBe(false);
        expect(send(mock).status).toBe("blocked");
    });

    it("starts on, with the checklist met, and sends", () => {
        const mock = new ScheduleMock();
        mock.startControlled();
        const checklist = mock.handle({ type: "voltems/control/checklist" }) as {
            blocked: string[];
            enabled: boolean;
        };
        expect(checklist).toMatchObject({ blocked: [], enabled: true });
        const preview = mock.handle({ type: "voltems/control/preview", kind: "send" }) as {
            blocked: string[];
            enabled: boolean;
        };
        expect(preview).toMatchObject({ blocked: [], enabled: true });
        expect(send(mock)).toMatchObject({ status: "committed", tou: "committed" });
    });

    it("can be switched off and on again", () => {
        const mock = new ScheduleMock();
        mock.startControlled();
        mock.handle({ type: "voltems/control/disable", safe_profile: true });
        expect(mock.controlEnabled).toBe(false);
        expect(send(mock).status).toBe("blocked");
        expect(mock.handle({ type: "voltems/control/enable" })).toEqual({
            enabled: true,
            blocked: [],
        });
        expect(send(mock).status).toBe("committed");
    });

    it("test writes are restored at once or held until released", () => {
        const mock = new ScheduleMock();
        mock.startControlled();
        const probe = (hold: number) =>
            mock.handle({
                type: "voltems/control/probe",
                field: "prog1_capacity",
                value: 60,
                hold_min: hold,
            }) as { status: string; after?: unknown; restore_at?: string };
        expect(probe(0)).toMatchObject({ status: "restored", after: 60 });
        expect(probe(5).status).toBe("holding");
        const released = mock.handle({ type: "voltems/control/probe_release" }) as {
            result: { status: string } | null;
        };
        expect(released.result?.status).toBe("restored");
    });
});
