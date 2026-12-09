import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { loadSpeciesThermo } from "./speciesValuesApi"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

const page = (extra: Record<string, unknown>) => ({
    records: [{
        species: { species_ref: "spc_a", species_entry_ref: "spe_a" },
        thermo: { thermo_ref: "thm_a", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" } },
    }],
    pagination: { offset: 0, limit: 50, returned: 1, total: 1 },
    ...extra,
})

describe("the thermo search the compare page walks", () => {
    it("keeps the page's licence notices", async () => {
        server.use(http.get("/api/v1/scientific/thermo/search", () => HttpResponse.json(page({ license_notices: { k: "text" } }))))
        expect((await loadSpeciesThermo("spc_a", undefined as never, undefined as never)).license_notices).toEqual({ k: "text" })
    })

    it("refuses notices that are not text by key", async () => {
        server.use(http.get("/api/v1/scientific/thermo/search", () => HttpResponse.json(page({ license_notices: { k: 3 } }))))
        await expect(loadSpeciesThermo("spc_a", undefined as never, undefined as never)).rejects.toThrow()
    })
})
