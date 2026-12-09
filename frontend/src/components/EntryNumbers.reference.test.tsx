import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { EntryNumbers } from "./EntryNumbers"
import { referenceTierEcho } from "../test/referenceTier"
import "../design-system.css"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.resetHandlers()
    cleanup()
})
afterAll(() => server.close())

const entryRef = "spe_numbers_ref"
const summary = { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }
const empty = { records: [], pagination: { offset: 0, limit: 50, returned: 0, total: 0 } }

/** The three entry lists, each empty; `notShown` is what each one's echo says the wall left out (null: no echo). */
function serve(notShown: { thermo: number | null; statmech: number | null; transport: number | null }) {
    for (const kind of ["thermo", "statmech", "transport"] as const) {
        const left = notShown[kind]
        server.use(http.get(`/api/v1/scientific/species-entries/${entryRef}/${kind}`, () => HttpResponse.json({
            species_entry_ref: entryRef,
            review_summary: summary,
            ...empty,
            ...(left === null ? {} : { request: { reference_tier: referenceTierEcho(left) } }),
        })))
    }
}

function page() {
    return render(
        <MemoryRouter>
            <EntryNumbers entryRef={entryRef} entryPath={`/species-entries/${entryRef}`} conformerQuery="" conformers={[]} />
        </MemoryRouter>,
    )
}

describe("EntryNumbers reference tier", () => {
    it("does not claim nothing was deposited when only reference records exist", async () => {
        serve({ thermo: 0, statmech: 7, transport: 0 })
        page()
        expect(await screen.findByText("No TCKDB scientific thermochemistry, statistical mechanics or transport records for this entry.")).toBeVisible()
        expect(screen.queryByText(/records are deposited/)).not.toBeInTheDocument()
    })

    it("names the reference gap when any one of the three lists left records out", async () => {
        serve({ thermo: 0, statmech: 0, transport: 1 })
        page()
        expect(await screen.findByText(/^No TCKDB scientific /)).toBeVisible()
    })

    it("keeps the plain sentence when nothing was left out", async () => {
        serve({ thermo: 0, statmech: 0, transport: 0 })
        page()
        expect(await screen.findByText("No thermochemistry, statistical mechanics or transport records are deposited for this entry.")).toBeVisible()
    })

    it("keeps the plain sentence when the routes make no statement", async () => {
        serve({ thermo: null, statmech: null, transport: null })
        page()
        expect(await screen.findByText("No thermochemistry, statistical mechanics or transport records are deposited for this entry.")).toBeVisible()
    })
})
