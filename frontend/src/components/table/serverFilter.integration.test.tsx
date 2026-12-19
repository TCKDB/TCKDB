import { cleanup, render, screen, waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { MemoryRouter } from "react-router-dom"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { walk } from "../../api/entryNumbersApi"
import { FILTERS_OF_PROVENANCE_LISTS } from "../../api/listFilters"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import { loadEntryThermo, type ThermoRecord } from "../../api/thermoApi"
import { thermoRow, type NumberRow } from "../../domain/entryNumbers"
import { useServerFilteredWalk } from "../../hooks/useServerFilteredWalk"
import { useWalked } from "../../hooks/useWalked"
import { recordColumn } from "./columns"
import { THERMO_FACETS } from "./numberFacets"
import { RecordTable } from "./RecordTable"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup() })
afterAll(() => server.close())

const lot = { method: "ccsdt", basis: "ccpvtz", level_of_theory_ref: "lot_e1", display: "ccsdt/ccpvtz" } as LevelOfTheory
const record = (ref: string, review: string): ThermoRecord => ({
    thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: review }, h298_kj_mol: 1, s298_j_mol_k: 2,
    levels: { geometry: lot, frequency: lot, energy: lot, energy_source: "sp" },
    provenance: { primary_calculation: { calculation_ref: `c_${ref}`, calculation_type: "sp", geometry_validation_status: "ok", scf_stability_status: "ok", software: { software_release_ref: "s", software: "ORCA", version: "6" } } },
}) as unknown as ThermoRecord

const SUMMARY = { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }
const PREVIEW = 2

/** The list's own first window, as `walk` asks for it: a page of two out of ten, so the list reads as cut short. */
function Page() {
    const first = useWalked("spe_1", (ref, control) => walk(ref, loadEntryThermo, control, PREVIEW))
    if (first.status !== "ready") return <p>Loading</p>
    return <Table unfiltered={first.data} />
}

function Table({ unfiltered }: { unfiltered: Awaited<ReturnType<typeof walk<ThermoRecord>>> }) {
    const rows = unfiltered.records.map(thermoRow)
    const { list, server: serverNote } = useServerFilteredWalk<ThermoRecord>({
        ref: "spe_1", tableId: "thermo", facets: THERMO_FACETS.map((facet) => facet.id), unfiltered, rows,
        load: (ref, control) => walk(ref, loadEntryThermo, control, PREVIEW), accepts: FILTERS_OF_PROVENANCE_LISTS,
    })
    const shown = list.records.map(thermoRow)
    return (
        <RecordTable<NumberRow>
            rows={shown} columns={[recordColumn<NumberRow>({ header: "Record", priority: 1, cell: (row) => row.ref })]}
            facets={THERMO_FACETS} rowId={(row) => row.ref} caption="Values" label="Values table" tableId="thermo" server={serverNote}
        />
    )
}

function serve() {
    const asked: URL[] = []
    server.use(http.get("/api/v1/scientific/species-entries/spe_1/thermo", ({ request }) => {
        const url = new URL(request.url)
        asked.push(url)
        const floor = url.searchParams.get("min_review_status")
        const records = floor === "approved" ? [record("t_ok", "approved")] : [record("t_a", "not_reviewed"), record("t_b", "approved")]
        return HttpResponse.json({
            species_entry_ref: "spe_1", review_summary: SUMMARY, records,
            pagination: { offset: 0, limit: PREVIEW, returned: records.length, total: floor === "approved" ? 1 : 10 },
        })
    }))
    return asked
}

const show = (search: string) => render(<MemoryRouter initialEntries={[`/${search}`]}><Page /></MemoryRouter>)

describe("a capped list with a filter the server can answer", () => {
    it("asks the server with the filter and says the filters search all the records there", async () => {
        const asked = serve()
        show("?thermo.status=approved")
        expect(await screen.findByText("The filters above search all 10 records on the server.")).toBeInTheDocument()
        const filtered = asked.filter((url) => url.searchParams.get("min_review_status") === "approved")
        expect(filtered.length).toBeGreaterThan(0)
        expect(screen.getByText("t_ok")).toBeInTheDocument()
    })

    it("asks nothing of the server, and says nothing of it, when no filter is set", async () => {
        const asked = serve()
        show("")
        expect(await screen.findByText("t_a")).toBeInTheDocument()
        await waitFor(() => expect(asked).toHaveLength(1))
        expect(screen.queryByText(/on the server/)).toBeNull()
        expect(asked[0].searchParams.has("min_review_status")).toBe(false)
    })
})
