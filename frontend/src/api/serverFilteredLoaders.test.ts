import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { loadReactionKineticsPage } from "./reactionKineticsApi"
import { loadSpeciesStatmech, loadSpeciesThermo } from "./speciesValuesApi"
import { loadEntryStatmech } from "./statmechApi"
import { loadEntryThermo } from "./thermoApi"
import { splitServerFilters, withServerFilters } from "./listFilters"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

const PAGINATION = { offset: 0, limit: 50, returned: 0, total: 0 }
const SUMMARY = { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }
const BASE = "/api/v1/scientific"

/** Answers `path` with an empty list and records the URL it was asked at. */
function answer(path: string, body: Record<string, unknown>) {
    const seen: URL[] = []
    server.use(http.get(`${BASE}${path}`, ({ request }) => {
        seen.push(new URL(request.url))
        return HttpResponse.json({ records: [], pagination: PAGINATION, review_summary: SUMMARY, ...body })
    }))
    return seen
}

const ALL = { level_of_theory_ref: "lot_x", software: "ORCA", workflow_tool: "ARC", min_review_status: "approved" }

describe("a list ref that carries server filters", () => {
    it("keeps the filters through the page window and gives them back", () => {
        const filtered = withServerFilters("spe_1", { software: "ORCA", min_review_status: "approved" })
        expect(filtered).toBe("spe_1?min_review_status=approved&software=ORCA")
        expect(splitServerFilters(filtered)).toEqual({ ref: "spe_1", filters: { min_review_status: "approved", software: "ORCA" } })
        expect(splitServerFilters(`${filtered}#50:200`.split("#")[0])).toEqual({ ref: "spe_1", filters: { min_review_status: "approved", software: "ORCA" } })
    })

    it("is the plain ref when there is nothing to send", () => {
        expect(withServerFilters("spe_1", {})).toBe("spe_1")
        expect(splitServerFilters("spe_1")).toEqual({ ref: "spe_1", filters: {} })
    })
})

describe("loaders put the filters in the request", () => {
    it("loadEntryThermo sends all four", async () => {
        const seen = answer("/species-entries/spe_1/thermo", { species_entry_ref: "spe_1" })
        await loadEntryThermo(withServerFilters("spe_1", ALL))
        expect(seen).toHaveLength(1)
        for (const [key, value] of Object.entries(ALL)) expect(seen[0].searchParams.get(key)).toBe(value)
    })

    it("loadEntryThermo asks nothing extra of a plain ref", async () => {
        const seen = answer("/species-entries/spe_1/thermo", { species_entry_ref: "spe_1" })
        await loadEntryThermo("spe_1")
        for (const key of Object.keys(ALL)) expect(seen[0].searchParams.has(key)).toBe(false)
    })

    it("loadSpeciesThermo sends all four to the search", async () => {
        const seen = answer("/thermo/search", {})
        await loadSpeciesThermo(withServerFilters("spc_1", ALL) + "#0:200")
        expect(seen[0].searchParams.get("species_ref")).toBe("spc_1")
        expect(seen[0].searchParams.get("limit")).toBe("200")
        for (const [key, value] of Object.entries(ALL)) expect(seen[0].searchParams.get(key)).toBe(value)
    })

    it("loadSpeciesStatmech never sends level_of_theory_ref, which that search does not take", async () => {
        const seen = answer("/statmech/search", {})
        await loadSpeciesStatmech(withServerFilters("spc_1", ALL))
        expect(seen[0].searchParams.has("level_of_theory_ref")).toBe(false)
        expect(seen[0].searchParams.get("software")).toBe("ORCA")
        expect(seen[0].searchParams.get("workflow_tool")).toBe("ARC")
        expect(seen[0].searchParams.get("min_review_status")).toBe("approved")
    })

    it("loadReactionKineticsPage sends software and workflow tool", async () => {
        const seen = answer("/kinetics/search", {})
        await loadReactionKineticsPage(withServerFilters("rxn_1", ALL))
        expect(seen[0].searchParams.get("reaction_ref")).toBe("rxn_1")
        expect(seen[0].searchParams.get("software")).toBe("ORCA")
        expect(seen[0].searchParams.get("workflow_tool")).toBe("ARC")
        expect(seen[0].searchParams.get("level_of_theory_ref")).toBe("lot_x")
        expect(seen[0].searchParams.get("min_review_status")).toBe("approved")
    })
})

describe("loadEntryStatmech", () => {
    it("sends the floor to the entry's own list", async () => {
        const seen = answer("/species-entries/spe_1/statmech", {})
        await loadEntryStatmech(withServerFilters("spe_1", { min_review_status: "approved" }))
        expect(seen[0].searchParams.get("min_review_status")).toBe("approved")
    })

    it("switches to the statmech search when asked for a program or tool, keeping the entry and the floor", async () => {
        const seen = answer("/statmech/search", {})
        await loadEntryStatmech(withServerFilters("spe_1", { software: "ORCA", workflow_tool: "ARC", min_review_status: "approved", level_of_theory_ref: "lot_x" }))
        expect(seen).toHaveLength(1)
        expect(seen[0].searchParams.get("species_entry_ref")).toBe("spe_1")
        expect(seen[0].searchParams.get("software")).toBe("ORCA")
        expect(seen[0].searchParams.get("workflow_tool")).toBe("ARC")
        expect(seen[0].searchParams.get("min_review_status")).toBe("approved")
        expect(seen[0].searchParams.has("level_of_theory_ref")).toBe(false)
        expect(seen[0].searchParams.getAll("include")).toEqual(["trust", "assessments"])
    })
})
