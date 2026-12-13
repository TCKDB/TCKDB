import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, renderHook, waitFor } from "@testing-library/react"
import { EMPTY_BROWSE_FILTERS } from "../api/browseApi"
import { useBrowse } from "./useBrowse"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup() })
afterAll(() => server.close())

describe("useBrowse: a refused request", () => {
    it("carries the archive's code and the formula the refused request held", async () => {
        server.use(http.get("/api/v1/scientific/species/browse", () => HttpResponse.json(
            { code: "invalid_formula", detail: "Not a molecular formula." }, { status: 422 },
        )))

        const { result } = renderHook(() => useBrowse("species", { ...EMPTY_BROWSE_FILTERS, formula: "ch4" }, 0, 20))

        await waitFor(() => expect(result.current.status).toBe("invalid"))
        expect(result.current).toMatchObject({ status: "invalid", code: "invalid_formula", formula: "ch4", detail: "Not a molecular formula." })
    })
})
