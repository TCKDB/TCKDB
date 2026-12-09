import { describe, expect, it } from "vitest"
import { z } from "zod"
import {
    evidenceBasisLabel,
    listRequestEchoSchema,
    paginationSchema,
    referenceListMetaOf,
    referenceTierOf,
    reportedAsLabel,
    withReferenceList,
} from "./listEnvelope"

const itemSchema = z.object({ thermo_ref: z.string() }).passthrough()
const responseSchema = withReferenceList(z.object({
    records: z.array(itemSchema),
    pagination: paginationSchema,
    request: listRequestEchoSchema.optional(),
}).passthrough(), itemSchema)

const base = { records: [{ thermo_ref: "thm_a" }], pagination: { offset: 0, limit: 50, returned: 1, total: 1 } }
const echo = { not_shown: 3, include_with: "include_reference=true", counted: "records", mode: "offset" }

describe("reference-tier keys in a list response", () => {
    it("parses reference_tier, reference_records and reference_pagination", () => {
        const parsed = responseSchema.parse({
            ...base,
            request: { reference_tier: echo },
            reference_records: [{ thermo_ref: "thm_r", tier: "reference", reported_as: "experimental", evidence_basis: "none" }],
            reference_pagination: { offset: 0, limit: 50, returned: 1, total: 3, mode: "offset", next_cursor: null },
        })
        expect(referenceTierOf(parsed)).toEqual(expect.objectContaining({ not_shown: 3, counted: "records" }))
        expect(parsed.reference_records?.[0]).toEqual(expect.objectContaining({ thermo_ref: "thm_r", tier: "reference", reported_as: "experimental" }))
        expect(referenceListMetaOf(parsed)?.pagination).toEqual(expect.objectContaining({ offset: 0, limit: 50, returned: 1, total: 3 }))
        expect(referenceListMetaOf(parsed)).toEqual(expect.objectContaining({ sort: null, hiddenByDefault: null }))
    })

    it("reads absent reference keys as null, never as a default count or an empty list", () => {
        const parsed = responseSchema.parse(base)
        expect(referenceTierOf(parsed)).toBeNull()
        expect(referenceListMetaOf(parsed)).toBeNull()
        expect(parsed.reference_records).toBeUndefined()
    })

    it("reads a null reference_tier as null", () => {
        const parsed = responseSchema.parse({ ...base, request: { reference_tier: null } })
        expect(referenceTierOf(parsed)).toBeNull()
    })

    it("keeps a zero count as a count, so the caller can tell 0 from absent", () => {
        const parsed = responseSchema.parse({ ...base, request: { reference_tier: { ...echo, not_shown: 0 } } })
        expect(referenceTierOf(parsed)?.not_shown).toBe(0)
    })

    it("accepts an origin or basis token it does not know and words it from a fixed fallback", () => {
        const parsed = responseSchema.parse({
            ...base,
            reference_records: [{ thermo_ref: "thm_r", tier: "reference", reported_as: "future_origin", evidence_basis: "future_basis" }],
            reference_pagination: { offset: 0, limit: 50, returned: 1, total: 1 },
        })
        expect(parsed.reference_records).toHaveLength(1)
        expect(reportedAsLabel("future_origin")).toBe("future origin")
        expect(evidenceBasisLabel("future_basis")).toBe("future basis")
        expect(reportedAsLabel("computed")).toBe("computed")
        expect(evidenceBasisLabel("partial_calculations")).toBe("some calculations cited")
    })

    it("refuses an item that is not marked as reference tier", () => {
        const parsed = responseSchema.safeParse({
            ...base,
            reference_records: [{ thermo_ref: "thm_r", tier: "scientific", reported_as: "computed", evidence_basis: "none" }],
            reference_pagination: { offset: 0, limit: 50, returned: 1, total: 1 },
        })
        expect(parsed.success).toBe(false)
    })
})
