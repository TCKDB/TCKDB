import { describe, expect, it } from "vitest"
import {
    furtherDownChain,
    notApprovedBreakdown,
    requiredSourcesRefusal,
    sourceRoleWords,
    sourceStatusWords,
    waitingOnWords,
} from "./restsOnWording"
import { CALC_REF, STATMECH_REF, refusalContext, restsOnNotApproved } from "../test/restsOnFixtures"
import { restsOnSchema } from "../types/restsOn"

describe("requiredSourcesRefusal", () => {
    it("counts distinct sources, not source-and-role entries", () => {
        const parsed = requiredSourcesRefusal(refusalContext())
        // Three context entries: calc/opt, calc/freq, statmech/composite.
        expect(parsed.count).toBe(2)
        expect(parsed.sources.map((s) => s.ref)).toEqual([CALC_REF, STATMECH_REF])
    })

    it("lists every role a source is required in, as words", () => {
        const [calc] = requiredSourcesRefusal(refusalContext()).sources
        expect(calc.roles).toEqual([sourceRoleWords("opt"), sourceRoleWords("freq")])
        expect(calc.roles.join(" ")).not.toMatch(/_/)
        expect(calc.status).toBe("not_reviewed")
    })

    it("reads a context with nothing usable as no sources", () => {
        expect(requiredSourcesRefusal(undefined).count).toBe(0)
        expect(requiredSourcesRefusal({ required_sources: "x" }).count).toBe(0)
        expect(requiredSourcesRefusal({ required_sources: [{ record_type: 3 }, null] }).count).toBe(0)
    })
})

describe("wording", () => {
    it("says 'source' for one and 'sources' for the rest", () => {
        expect(waitingOnWords(1)).toBe("Waiting on 1 source")
        expect(waitingOnWords(2)).toBe("Waiting on 2 sources")
    })

    it("spells an unfamiliar role or status out as words", () => {
        expect(sourceRoleWords("some_new_role")).toBe("some new role")
        expect(sourceStatusWords("some_new_status")).toBe("some new status")
        expect(sourceStatusWords("under_review")).toBe("under review")
    })

    it("breaks the not-approved count down by status", () => {
        const parsed = restsOnSchema.parse(restsOnNotApproved())
        expect(notApprovedBreakdown(parsed)).toBe("1 not reviewed, 1 under review")
    })

    it("claims a root is further down only when it says so, and never for a deprecated one", () => {
        expect(furtherDownChain({ ref: "r", kind: "calculation", status: "rejected", direct: false })).toBe(true)
        expect(furtherDownChain({ ref: "r", kind: "calculation", status: "rejected", direct: true })).toBe(false)
        expect(furtherDownChain({ ref: "r", kind: "calculation", status: "rejected" })).toBe(false)
        expect(furtherDownChain({ ref: "r", kind: "calculation", status: "deprecated", direct: false })).toBe(false)
    })
})
