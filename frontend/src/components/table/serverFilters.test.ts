import { describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { MethodSummary, Program } from "../../domain/methodSummary"
import { familyToken } from "../../domain/methodSummary"
import { serverFilterParams, type FilterableRow } from "./serverFilters"

const lot = (ref: string, method: string, basis: string, spin?: string): LevelOfTheory =>
    ({ method, basis, level_of_theory_ref: ref, display: `${method}/${basis}`, spin_treatment: spin ?? null }) as LevelOfTheory
const E1 = lot("lot_e1", "ccsdt", "ccpvtz")
const E2 = lot("lot_e2", "mp2", "ccpvdz")
const orca: Program = { name: "ORCA", version: "6.0.0", ref: "s_orca" }

function row(level: LevelOfTheory, extra: Partial<MethodSummary> = {}): FilterableRow {
    return {
        method: {
            roles: [{ role: "energy", level, program: orca, programState: "recorded" }], fitting: null, tool: null, composite: null,
            levelsFromProvenance: false, energySource: null, style: "stages", ...extra,
        } as MethodSummary,
    }
}

const arc: Program = { name: "ARC", version: null, ref: null }
const ORCA_ARC = [row(E1, { tool: arc })]
const ALL = new Set(["level_of_theory_ref", "software", "workflow_tool", "min_review_status"])
const STATMECH = new Set(["software", "workflow_tool", "min_review_status"])
const STATUS_ONLY = new Set(["min_review_status"])

describe("serverFilterParams: status", () => {
    it("sends a floor when the ticked statuses are exactly one", () => {
        expect(serverFilterParams({ status: ["approved"] }, [], ALL).params).toEqual({ min_review_status: "approved" })
        expect(serverFilterParams({ status: ["approved", "under_review"] }, [], ALL).params).toEqual({ min_review_status: "under_review" })
        expect(serverFilterParams({ status: ["not_reviewed", "approved", "under_review"] }, [], ALL).params).toEqual({ min_review_status: "not_reviewed" })
    })

    it("keeps a set that is not a floor in the browser", () => {
        for (const ticked of [["not_reviewed"], ["under_review"], ["approved", "not_reviewed"], ["rejected"]]) {
            const result = serverFilterParams({ status: ticked }, [], ALL)
            expect(result.params).toEqual({})
            expect(result.keptLocal).toEqual(["status"])
        }
    })

    it("sends nothing when the endpoint takes no floor", () => {
        const result = serverFilterParams({ status: ["approved"] }, [], new Set())
        expect(result.params).toEqual({})
        expect(result.keptLocal).toEqual(["status"])
    })
})

describe("serverFilterParams: level, program and tool", () => {
    it("sends the ref of a level whose loaded rows all share one", () => {
        const rows = [row(E1), row(E1), row(E2)]
        const result = serverFilterParams({ level: [familyToken(E1)] }, rows, ALL)
        expect(result.params).toEqual({ level_of_theory_ref: "lot_e1" })
        expect(result.sent).toEqual(["level"])
    })

    it("keeps a level in the browser when its family holds more than one ref, or two options are ticked", () => {
        const spin = lot("lot_e1u", "ccsdt", "ccpvtz", "unrestricted")
        expect(serverFilterParams({ level: [familyToken(E1)] }, [row(E1), row(spin)], ALL).params).toEqual({})
        const two = serverFilterParams({ level: [familyToken(E1), familyToken(E2)] }, [row(E1), row(E2)], ALL)
        expect(two.params).toEqual({})
        expect(two.keptLocal).toEqual(["level"])
    })

    it("sends one program, or one tool, by name", () => {
        expect(serverFilterParams({ program: ["ORCA"] }, ORCA_ARC, ALL).params).toEqual({ software: "ORCA" })
        expect(serverFilterParams({ tool: ["ARC"] }, ORCA_ARC, ALL).params).toEqual({ workflow_tool: "ARC" })
        expect(serverFilterParams({ program: ["ORCA", "Gaussian"] }, ORCA_ARC, ALL).params).toEqual({})
    })

    it("sends nothing for a name no loaded row has, such as a token from an older link", () => {
        expect(serverFilterParams({ program: ["s_orca.energy"] }, ORCA_ARC, ALL).params).toEqual({})
        expect(serverFilterParams({ tool: ["Other"] }, ORCA_ARC, ALL).params).toEqual({})
    })

    it("never sends 'none recorded' as a tool", () => {
        const result = serverFilterParams({ tool: ["~none"] }, [], ALL)
        expect(result.params).toEqual({})
        expect(result.keptLocal).toEqual(["tool"])
    })

    it("never sends the statmech program, which is not the program of a source calculation", () => {
        const result = serverFilterParams({ fitting: ["Arkane"] }, [], ALL)
        expect(result.params).toEqual({})
        expect(result.keptLocal).toEqual(["fitting"])
    })

    it("asks the server for one provenance parameter only, the level first, and keeps the others in the browser", () => {
        const result = serverFilterParams({ level: [familyToken(E1)], program: ["ORCA"], tool: ["ARC"], status: ["approved"] }, ORCA_ARC, ALL)
        expect(result.params).toEqual({ level_of_theory_ref: "lot_e1", min_review_status: "approved" })
        expect(result.sent).toEqual(["status", "level"])
        expect(result.keptLocal).toEqual(["program", "tool"])
    })

    it("falls to the program when the level cannot be sent", () => {
        const result = serverFilterParams({ level: [familyToken(E1), familyToken(E2)], program: ["ORCA"] }, [row(E1), row(E2)], ALL)
        expect(result.params).toEqual({ software: "ORCA" })
        expect(result.keptLocal).toEqual(["level"])
    })
})

describe("serverFilterParams: what an endpoint accepts", () => {
    it("never sends level_of_theory_ref to the statmech search", () => {
        const result = serverFilterParams({ level: [familyToken(E1)], program: ["ORCA"] }, [row(E1)], STATMECH)
        expect(result.params).toEqual({ software: "ORCA" })
        expect(result.keptLocal).toEqual(["level"])
    })

    it("sends only the floor to an endpoint that takes only that", () => {
        const result = serverFilterParams({ level: [familyToken(E1)], program: ["ORCA"], status: ["approved"] }, [row(E1)], STATUS_ONLY)
        expect(result.params).toEqual({ min_review_status: "approved" })
        expect(result.keptLocal).toEqual(["level", "program"])
    })

    it("ignores a facet with nothing ticked", () => {
        const result = serverFilterParams({ level: [], program: [] }, [], ALL)
        expect(result).toEqual({ params: {}, sent: [], keptLocal: [] })
    })
})
