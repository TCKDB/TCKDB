import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { EntryThermoSection } from "./EntryThermoSection"
import { PageShell } from "./PageShell"
import { referenceFacts, referencePagination, referenceTierEcho } from "../test/referenceTier"
import "../design-system.css"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.resetHandlers()
    cleanup()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
})
afterAll(() => server.close())

const entryRef = "spe_licence"
const ENDPOINT = `/api/v1/scientific/species-entries/${entryRef}/thermo`
const KEY = "orca-eula-2025-06"
const NOTICE = "This record contains data from the ORCA quantum chemistry program.\n\nCommercial use needs a separate licence."
const BY = { identifier: "CC-BY-4.0", notice_key: null, derived_from_programs: [] }
const NC = { identifier: "CC-BY-NC-4.0", notice_key: KEY, derived_from_programs: ["ORCA"] }

function record(ref: string, h298: number, license: unknown) {
    return {
        thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" },
        h298_kj_mol: h298, s298_j_mol_k: 200, license,
        provenance: { primary_calculation: null, level_of_theory: null, software_release: null, workflow_tool_release: null, statmech_ref: null, freq_calculation_ref: null, sp_calculation_ref: null },
    }
}

function serve(records: object[], notices: Record<string, string> | null) {
    server.use(http.get(ENDPOINT, () => HttpResponse.json({
        species_entry_ref: entryRef,
        review_summary: { approved: 0, under_review: 0, not_reviewed: records.length, deprecated: 0, rejected: 0, total: records.length },
        records,
        pagination: { offset: 0, limit: 50, returned: records.length, total: records.length },
        license_notices: notices,
    })))
}

function page() {
    return render(
        <MemoryRouter>
            <PageShell>
                <EntryThermoSection entryRef={entryRef} />
            </PageShell>
        </MemoryRouter>,
    )
}

describe("thermo records and licences", () => {
    it("labels each record by its own licence and shows the ORCA notice once", async () => {
        serve([record("thm_by", 100, BY), record("thm_nc1", 110, NC), record("thm_nc2", 120, NC)], { [KEY]: NOTICE })
        page()
        await screen.findByText("thm_by")
        expect(screen.getAllByRole("link", { name: "CC BY 4.0" })).toHaveLength(1)
        expect(screen.getAllByRole("link", { name: "CC BY-NC 4.0 (non-commercial)" })).toHaveLength(2)
        expect(screen.getAllByRole("link", { name: "Contains ORCA data" })).toHaveLength(2)
        expect(await screen.findAllByText(/ORCA quantum chemistry program/)).toHaveLength(1)
        const card = screen.getByText("thm_nc1").closest("article") as HTMLElement
        expect(within(card).getByRole("link", { name: "CC BY-NC 4.0 (non-commercial)" })).toBeInTheDocument()
        const byCard = screen.getByText("thm_by").closest("article") as HTMLElement
        expect(within(byCard).queryByText("Contains ORCA data")).toBeNull()
    })

    it("shows no notice when every record is CC BY", async () => {
        serve([record("thm_by", 100, BY)], null)
        page()
        await screen.findByText("thm_by")
        expect(screen.getByRole("link", { name: "CC BY 4.0" })).toBeInTheDocument()
        expect(screen.queryByText("ORCA notice")).toBeNull()
    })

    it("renders a record without a licence block unchanged, and prints no unknown identifier", async () => {
        serve([record("thm_none", 100, undefined), record("thm_odd", 100.5, { identifier: "Proprietary-X", notice_key: null })], null)
        page()
        await screen.findByText("thm_none")
        expect(screen.queryByRole("link", { name: /CC BY/ })).toBeNull()
        expect(document.body.textContent).not.toContain("Proprietary-X")
    })

    it("gives each member of an identical-values group its own licence cell, and one notice", async () => {
        serve([record("thm_g1", 100, BY), record("thm_g2", 100, NC), record("thm_g3", 100, NC)], { [KEY]: NOTICE })
        page()
        await screen.findByText(/3 records with identical values/)
        const table = screen.getByRole("table", { name: "Records sharing these identical values" })
        expect(within(table).getByRole("columnheader", { name: "Licence" })).toBeInTheDocument()
        expect(within(table).getAllByRole("link", { name: "CC BY 4.0" })).toHaveLength(1)
        expect(within(table).getAllByRole("link", { name: "CC BY-NC 4.0 (non-commercial)" })).toHaveLength(2)
        const group = table.closest("article") as HTMLElement
        expect(group.querySelector(":scope > .science-record-heading .licence-label")).toBeNull()
        fireEvent.click(screen.getByText(/Show all 3 records individually/))
        expect(await screen.findAllByText(/ORCA quantum chemistry program/)).toHaveLength(1)
    })
})

describe("scrolling regions of several records", () => {
    it("tell the NASA-7 tables of different records apart when they overflow", async () => {
        class Observer {
            private callback: () => void
            constructor(callback: () => void) { this.callback = callback }
            observe() { this.callback() }
            disconnect() {}
        }
        vi.stubGlobal("ResizeObserver", Observer)
        vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(900)
        vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(300)
        const nasa = { t_low: 100, t_mid: 1000, t_high: 3000, low_temperature_coefficients: [1, 2, 3, 4, 5, 6, 7], high_temperature_coefficients: [8, 9, 10, 11, 12, 13, 14] }
        serve([{ ...record("thm_one", 100, BY), nasa }, { ...record("thm_two", 110, BY), nasa }, { ...record("thm_three", 110, BY), nasa }], null)
        page()
        await screen.findByText("thm_one")
        await screen.findByRole("region", { name: "NASA-7 coefficients, record 1" })
        const names = screen.getAllByRole("region").map((region) => region.getAttribute("aria-label")).filter((name) => name?.startsWith("NASA-7"))
        expect(names.length).toBeGreaterThanOrEqual(3)
        expect(new Set(names).size).toBe(names.length)
    })

    it("tell one record's NASA-7 table apart from those of opened reported values", async () => {
        class Observer {
            private callback: () => void
            constructor(callback: () => void) { this.callback = callback }
            observe() { this.callback() }
            disconnect() {}
        }
        vi.stubGlobal("ResizeObserver", Observer)
        vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(900)
        vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(300)
        const nasa = { t_low: 100, t_mid: 1000, t_high: 3000, low_temperature_coefficients: [1, 2, 3, 4, 5, 6, 7], high_temperature_coefficients: [8, 9, 10, 11, 12, 13, 14] }
        const references = [{ ...record("thm_ref1", 90, BY), nasa, ...referenceFacts("computed", "partial_calculations") }, { ...record("thm_ref2", 95, BY), nasa, ...referenceFacts("computed", "partial_calculations") }]
        server.use(http.get(ENDPOINT, ({ request }) => {
            const withReference = new URL(request.url).searchParams.get("include_reference") === "true"
            return HttpResponse.json({
                species_entry_ref: entryRef,
                request: { reference_tier: referenceTierEcho(2) },
                review_summary: { approved: 0, under_review: 0, not_reviewed: 1, deprecated: 0, rejected: 0, total: 1 },
                records: [{ ...record("thm_only", 100, BY), nasa }],
                pagination: { offset: 0, limit: 50, returned: 1, total: 1 },
                license_notices: null,
                ...(withReference ? { reference_records: references, reference_pagination: referencePagination(0, 50, 2, 2) } : {}),
            })
        }))
        page()
        await screen.findByText("thm_only")
        fireEvent.click(await screen.findByRole("button", { name: /Show/ }))
        await screen.findByRole("heading", { name: "Reported thermo value 2" })
        const nasaRegions = () => screen.getAllByRole("region").map((region) => region.getAttribute("aria-label")).filter((name) => name?.startsWith("NASA-7"))
        await waitFor(() => expect(nasaRegions()).toHaveLength(3))
        expect(new Set(nasaRegions()).size).toBe(3)
    })
})
