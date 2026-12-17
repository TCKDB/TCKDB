import { describe, expect, it } from "vitest"
import {
    formatKjMol,
    formatSigned,
    formatU,
    parseReferenceEnthalpy,
    parseToolJson,
    timeline,
} from "./machineReviewToolSteps"
import { AdminJobEventSchema } from "../types/machineReviewJob"
import * as fx from "../test/machineReviewFixtures"

const events = (raw: Record<string, unknown>[]) => raw.map((e) => AdminJobEventSchema.parse(e))

describe("timeline", () => {
    it("pairs a tool call with its result and keeps other steps in order", () => {
        const items = timeline(
            events([
                fx.adminJobEvent({ seq: 1, kind: "claimed" }),
                ...fx.toolStepEvents("get_record", { a: 1 }, { ok: true }, 2),
                fx.adminJobEvent({ seq: 4, kind: "final_output" }),
            ]),
        )
        expect(items.map((i) => i.kind)).toEqual(["event", "tool", "event"])
        const tool = items[1]
        if (tool.kind !== "tool") throw new Error("expected a tool step")
        expect(tool.step.name).toBe("get_record")
        expect(tool.step.call?.seq).toBe(2)
        expect(tool.step.result?.seq).toBe(3)
    })

    it("keeps a call whose result never came, and pairs by name when calls overlap", () => {
        const [callA, resultA] = fx.toolStepEvents("a", {}, { x: 1 }, 1)
        const [callB] = fx.toolStepEvents("b", {}, {}, 3)
        const items = timeline(events([callA, callB, resultA]))
        const tools = items.flatMap((i) => (i.kind === "tool" ? [i.step] : []))
        expect(tools.map((t) => [t.name, t.call?.seq, t.result?.seq ?? null])).toEqual([
            ["a", 1, 2],
            ["b", 3, null],
        ])
    })

    it("shows a result with no call as its own step", () => {
        const [, result] = fx.toolStepEvents("a", {}, {}, 5)
        const items = timeline(events([result]))
        expect(items).toHaveLength(1)
        const only = items[0]
        if (only.kind !== "tool") throw new Error("expected a tool step")
        expect(only.step.call).toBeNull()
        expect(only.step.result?.seq).toBe(6)
    })

    it("names a step from the tool name when no detail was stored", () => {
        const items = timeline(
            events([
                fx.adminJobEvent({ seq: 1, kind: "tool_call", tool_name: "search_guidance" }),
                fx.adminJobEvent({ seq: 2, kind: "tool_result", tool_name: "search_guidance" }),
            ]),
        )
        const tool = items[0]
        if (tool.kind !== "tool") throw new Error("expected a tool step")
        expect(tool.step.name).toBe("search_guidance")
        expect(tool.step.result?.seq).toBe(2)
    })
})

describe("parseToolJson", () => {
    it("parses JSON text and falls back to the raw text for clipped or non-string input", () => {
        expect(parseToolJson('{"a":1}')).toEqual({ ok: true, value: { a: 1 } })
        expect(parseToolJson('{"record_ref": "1", "tex')).toEqual({ ok: false, raw: '{"record_ref": "1", "tex' })
        expect(parseToolJson({ a: 1 })).toEqual({ ok: true, value: { a: 1 } })
        expect(parseToolJson(undefined)).toBeNull()
    })
})

describe("parseReferenceEnthalpy", () => {
    it("reads a full result", () => {
        const parsed = parseReferenceEnthalpy(fx.referenceEnthalpyOutput())
        expect(parsed?.kind).toBe("ok")
        if (parsed?.kind !== "ok") return
        expect(parsed.source).toBe("TEST-TABLE ver. 0.0")
        expect(parsed.reference.dfh_298k_kj_mol).toBe(10.5)
        expect(parsed.reference.uncertainty_kind).toBe("95% confidence limits")
        expect(parsed.records.map((r) => r.public_ref)).toEqual([fx.THERMO_REF_REVIEWED, fx.THERMO_REF_SIBLING, fx.THERMO_REF_SKIPPED])
        expect(parsed.records[0]).toMatchObject({ comparable: true, reviewed: true, difference_in_u: 1 })
        expect(parsed.records[2]).toMatchObject({ comparable: false, reason: "enthalpy_reference_not_stated" })
        expect(parsed.omitted).toBe(0)
    })

    it("counts the records a truncated result left out", () => {
        const parsed = parseReferenceEnthalpy(fx.referenceEnthalpyOutput({ truncated: true, records_omitted: 4 }))
        expect(parsed?.kind === "ok" && parsed.omitted).toBe(4)
    })

    it("reads a result whose records were all cut as an empty list", () => {
        const parsed = parseReferenceEnthalpy({
            source: "T",
            reference: { dfh_298k_kj_mol: 1 },
            truncated: true,
            records_omitted: 3,
        })
        expect(parsed).toMatchObject({ kind: "ok", records: [], omitted: 3 })
    })

    it("reads a not-available result and a bare error, and refuses other shapes", () => {
        expect(parseReferenceEnthalpy({ error: "not_available", reason: "no_reference_row", row_count: 2 })).toEqual({
            kind: "not_available",
            reason: "no_reference_row",
        })
        expect(parseReferenceEnthalpy({ error: "unknown_tool" })).toEqual({ kind: "error", code: "unknown_tool" })
        expect(parseReferenceEnthalpy({ something: "else" })).toBeNull()
        expect(parseReferenceEnthalpy("text")).toBeNull()
        expect(parseReferenceEnthalpy({ source: "S", reference: { dfh_298k_kj_mol: "x" }, records: [] })).toBeNull()
    })

    it("treats an exact reference as having no uncertainty", () => {
        const parsed = parseReferenceEnthalpy(
            fx.referenceEnthalpyOutput({
                reference: { dfh_298k_kj_mol: 0, uncertainty_kj_mol: null, uncertainty_exact: true, temperature_k: 298.15, phase: "gas" },
            }),
        )
        expect(parsed?.kind === "ok" && parsed.reference.uncertainty_exact).toBe(true)
    })
})

describe("number words", () => {
    it("rounds to two decimals and signs differences", () => {
        expect(formatKjMol(12.5)).toBe("12.50")
        expect(formatKjMol(-3.456)).toBe("-3.46")
        expect(formatSigned(2)).toBe("+2.00")
        expect(formatSigned(-1.25)).toBe("-1.25")
        expect(formatSigned(0)).toBe("0.00")
        expect(formatU(-0.625)).toBe("-0.63")
        expect(formatU(1)).toBe("+1.00")
    })
})
