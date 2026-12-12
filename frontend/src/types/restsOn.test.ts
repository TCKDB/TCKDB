import { describe, expect, it } from "vitest"
import { restsOnSchema } from "./restsOn"
import { recordReviewSchema } from "../api/scientificSchemas"
import { restsOn } from "../test/restsOnFixtures"

describe("restsOnSchema", () => {
    it("reads a payload that has no withdrawn_roots as an empty list", () => {
        const without: Record<string, unknown> = restsOn()
        delete without.withdrawn_roots
        expect(restsOnSchema.parse(without).withdrawn_roots).toEqual([])
    })

    it("reads curated counts, where rejected and deprecated are null", () => {
        const parsed = restsOnSchema.parse(
            restsOn({ required: { approved: 1, under_review: 0, not_reviewed: 0, rejected: null, deprecated: null, withheld: 1 } }),
        )
        expect(parsed.required.rejected).toBeNull()
        expect(parsed.required.withheld).toBe(1)
    })

    it("keeps an unfamiliar kind and status as strings", () => {
        const parsed = restsOnSchema.parse(restsOn({ withdrawn_roots: [{ ref: "x_1", kind: "new_kind", status: "new_status" }] }))
        expect(parsed.withdrawn_roots[0]).toMatchObject({ kind: "new_kind", status: "new_status" })
    })
})

describe("recordReviewSchema", () => {
    it("carries rests_on, and has null when the payload has none", () => {
        expect(recordReviewSchema.parse({ status: "approved", rests_on: restsOn() }).rests_on?.sources_withdrawn).toBe(false)
        expect(recordReviewSchema.parse({ status: "approved" }).rests_on ?? null).toBeNull()
        expect(recordReviewSchema.parse({ status: "approved", rests_on: null }).rests_on).toBeNull()
    })
})
