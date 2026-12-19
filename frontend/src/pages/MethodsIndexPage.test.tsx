import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import MethodsIndexPage from "./MethodsIndexPage"
import { cellsUnder } from "../test/tableCells"
import { b3lypCard, emptyCatalogueHandlers } from "../test/catalogueFixtures"

const server = setupServer(...emptyCatalogueHandlers())
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup() })
afterAll(() => server.close())

const LOT_ENDPOINT = "/api/v1/scientific/level-of-theories/browse"
const SOFTWARE_ENDPOINT = "/api/v1/scientific/meta/software"
const WORKFLOW_TOOL_ENDPOINT = "/api/v1/scientific/meta/workflow-tools"

function page() {
    return render(<MemoryRouter><MethodsIndexPage /></MemoryRouter>)
}

function emptyVocab() {
    return [
        http.get(SOFTWARE_ENDPOINT, () => HttpResponse.json({ results: [] })),
        http.get(WORKFLOW_TOOL_ENDPOINT, () => HttpResponse.json({ results: [] })),
    ]
}

function lotRecord(overrides: Record<string, unknown> = {}) {
    return {
        level_of_theory: {
            level_of_theory_ref: "lot_one",
            method: "b3lyp",
            basis: "def2tzvp",
            dispersion: null,
            solvent: null,
            lot_hash: "hash1",
            created_at: "2026-07-21T11:59:29Z",
        },
        evidence_summary: {
            calculation_usage_count: 416,
            has_correction_schemes: true,
            has_frequency_scale_factors: true,
            distinct_software_count: 1,
        },
        available_sections: { has_correction_schemes: true, has_frequency_scale_factors: true, has_used_by: true, has_software: true },
        ...overrides,
    }
}

describe("MethodsIndexPage: loads and renders the three provenance-vocabulary tables", () => {
    it("renders a level-of-theory row linking into /methods/:lotRef, and software/workflow-tool rows", async () => {
        server.use(
            http.get(LOT_ENDPOINT, () => HttpResponse.json({
                records: [lotRecord()],
                pagination: { offset: 0, limit: 200, returned: 1, total: 1 },
            })),
            http.get(SOFTWARE_ENDPOINT, () => HttpResponse.json({ results: [{ value: "Gaussian", count: 416 }] })),
            http.get(WORKFLOW_TOOL_ENDPOINT, () => HttpResponse.json({ results: [{ value: "ARC", count: 416 }] })),
        )
        page()
        expect(await screen.findByRole("heading", { name: "Methods", level: 1 })).toBeVisible()
        // The link covers the WHOLE identity (method AND basis), not method
        // alone. Its accessible name is "b3lyp/def2tzvp" (`lotLabel()`),
        // never a bare "b3lyp".
        const lotLink = await screen.findByRole("link", { name: "b3lyp/def2tzvp" })
        expect(lotLink).toHaveAttribute("href", "/methods/lot_one")
        const lotTable = screen.getByRole("table", { name: "Levels of theory" })
        expect(within(lotTable).getByText("416")).toBeVisible()
        const softwareTable = await screen.findByRole("table", { name: "Software used in this archive" })
        expect(within(softwareTable).getByText("Gaussian")).toBeVisible()
        const workflowTable = await screen.findByRole("table", { name: "Workflow tools used in this archive" })
        expect(within(workflowTable).getByText("ARC")).toBeVisible()
    })

    it("shows an honest empty state when no levels of theory are deposited", async () => {
        server.use(
            http.get(LOT_ENDPOINT, () => HttpResponse.json({ records: [], pagination: { offset: 0, limit: 200, returned: 0, total: 0 } })),
            ...emptyVocab(),
        )
        page()
        expect(await screen.findByText("No levels of theory have been deposited in this archive yet.")).toBeVisible()
    })

    /**
     * Mutation check: grouping key for the index: the index groups by `level_of_theory_ref`,
     * never by `(method, basis)` display text -- two distinct levels can
     * share a method and basis while differing only in dispersion,
     * solvent, or spin treatment. This fixture is constructed exactly to
     * catch a grouping-key regression: two DISTINCT `level_of_theory_ref`
     * rows that share the SAME method/basis text (one with dispersion, one
     * without). A build that (wrongly) grouped by method/basis text would
     * collapse this to one visible row; grouping correctly by ref keeps
     * both.
     */
    it("renders two rows for two distinct level_of_theory_ref values sharing the same method and basis", async () => {
        server.use(
            http.get(LOT_ENDPOINT, () => HttpResponse.json({
                records: [
                    lotRecord({ level_of_theory: { ...lotRecord().level_of_theory, level_of_theory_ref: "lot_no_disp", dispersion: null } }),
                    lotRecord({ level_of_theory: { ...lotRecord().level_of_theory, level_of_theory_ref: "lot_with_disp", dispersion: "GD3BJ" } }),
                ],
                pagination: { offset: 0, limit: 200, returned: 2, total: 2 },
            })),
            ...emptyVocab(),
        )
        page()
        const table = await screen.findByRole("table", { name: "Levels of theory" })
        const rows = within(table).getAllByRole("row")
        // Header row + two data rows -- both share "b3lyp"/"def2tzvp" text,
        // so this count is the only thing that distinguishes "grouped by
        // ref" from "grouped by method/basis text".
        expect(rows).toHaveLength(3)
        const links = within(table).getAllByRole("link", { name: "b3lyp/def2tzvp" })
        expect(links).toHaveLength(2)
        expect(links.map((link) => link.getAttribute("href")).sort()).toEqual(["/methods/lot_no_disp", "/methods/lot_with_disp"])
    })

    /**
     * A NULL dispersion/solvent
     * states the chemistry plainly instead of implying a deposit gap.
     * Mutation check: reverting the solvent cell back to
     * `record.level_of_theory.solvent ?? "not recorded"` must fail this
     * test.
     */
    it("renders 'none'/'gas phase' for a NULL dispersion/solvent, never 'not recorded'", async () => {
        server.use(
            http.get(LOT_ENDPOINT, () => HttpResponse.json({
                records: [lotRecord()],
                pagination: { offset: 0, limit: 200, returned: 1, total: 1 },
            })),
            ...emptyVocab(),
        )
        page()
        const table = await screen.findByRole("table", { name: "Levels of theory" })
        expect(within(table).getByText("none")).toBeVisible()
        expect(within(table).getByText("gas phase")).toBeVisible()
        // Dispersion and solvent are optional method choices ("none"/"gas phase"); only the
        // core and spin treatment columns, which a level may simply not state, read "not recorded".
        expect(cellsUnder(table, "Dispersion")[0]).toBe("none")
        expect(cellsUnder(table, "Solvent")[0]).toBe("gas phase")
        expect(cellsUnder(table, "Core treatment")[0]).toBe("not recorded")
        expect(cellsUnder(table, "Spin treatment")[0]).toBe("not recorded")
    })
})

describe("MethodsIndexPage: the levels-of-theory filter", () => {
    function twoLotRecords() {
        return [
            lotRecord({
                level_of_theory: { ...lotRecord().level_of_theory, level_of_theory_ref: "lot_b3lyp", method: "b3lyp", basis: "def2tzvp" },
                evidence_summary: { calculation_usage_count: 416, has_correction_schemes: true, has_frequency_scale_factors: true, distinct_software_count: 1 },
            }),
            lotRecord({
                level_of_theory: { ...lotRecord().level_of_theory, level_of_theory_ref: "lot_ccsd", method: "CCSD(T)-F12", basis: "cc-pVTZ-F12" },
                evidence_summary: { calculation_usage_count: 39, has_correction_schemes: false, has_frequency_scale_factors: true, distinct_software_count: 1 },
            }),
        ]
    }

    /**
     * Mutation check: making `filterLevelOfTheoryRecords` a no-op (e.g.
     * always returning `records` unfiltered) must fail this test -- both
     * rows would stay visible after typing "b3lyp".
     */
    it("narrows to the matching row when the reader types into the method/basis filter", async () => {
        const user = userEvent.setup()
        server.use(
            http.get(LOT_ENDPOINT, () => HttpResponse.json({ records: twoLotRecords(), pagination: { offset: 0, limit: 200, returned: 2, total: 2 } })),
            ...emptyVocab(),
        )
        page()
        const table = await screen.findByRole("table", { name: "Levels of theory" })
        expect(within(table).getAllByRole("row")).toHaveLength(3)

        await user.type(screen.getByLabelText("Method or basis"), "b3lyp")

        expect(within(table).getAllByRole("row")).toHaveLength(2)
        expect(within(table).getByRole("link", { name: "b3lyp/def2tzvp" })).toBeVisible()
        expect(within(table).queryByRole("link", { name: "CCSD(T)-F12/cc-pVTZ-F12" })).not.toBeInTheDocument()
    })

    it("also matches on basis text, not just method", async () => {
        const user = userEvent.setup()
        server.use(
            http.get(LOT_ENDPOINT, () => HttpResponse.json({ records: twoLotRecords(), pagination: { offset: 0, limit: 200, returned: 2, total: 2 } })),
            ...emptyVocab(),
        )
        page()
        const table = await screen.findByRole("table", { name: "Levels of theory" })
        await user.type(screen.getByLabelText("Method or basis"), "cc-pVTZ")
        expect(within(table).getAllByRole("row")).toHaveLength(2)
        expect(within(table).getByRole("link", { name: "CCSD(T)-F12/cc-pVTZ-F12" })).toBeVisible()
    })

    it("narrows to the matching row when the reader checks 'correction schemes'", async () => {
        const user = userEvent.setup()
        server.use(
            http.get(LOT_ENDPOINT, () => HttpResponse.json({ records: twoLotRecords(), pagination: { offset: 0, limit: 200, returned: 2, total: 2 } })),
            ...emptyVocab(),
        )
        page()
        const table = await screen.findByRole("table", { name: "Levels of theory" })
        expect(within(table).getAllByRole("row")).toHaveLength(3)

        await user.click(screen.getByRole("checkbox", { name: "correction schemes" }))

        expect(within(table).getAllByRole("row")).toHaveLength(2)
        expect(within(table).getByRole("link", { name: "b3lyp/def2tzvp" })).toBeVisible()
    })

    it("shows a filter-specific empty state (not the archive-wide one) when nothing matches", async () => {
        const user = userEvent.setup()
        server.use(
            http.get(LOT_ENDPOINT, () => HttpResponse.json({ records: twoLotRecords(), pagination: { offset: 0, limit: 200, returned: 2, total: 2 } })),
            ...emptyVocab(),
        )
        page()
        await screen.findByRole("table", { name: "Levels of theory" })
        await user.type(screen.getByLabelText("Method or basis"), "wb97xd")
        expect(await screen.findByText("No levels of theory match this filter.")).toBeVisible()
        expect(screen.queryByText("No levels of theory have been deposited in this archive yet.")).not.toBeInTheDocument()
        expect(screen.queryByRole("table", { name: "Levels of theory" })).not.toBeInTheDocument()
    })

    it("does not render the filter fields at all when the archive has no levels of theory to filter", async () => {
        server.use(
            http.get(LOT_ENDPOINT, () => HttpResponse.json({ records: [], pagination: { offset: 0, limit: 200, returned: 0, total: 0 } })),
            ...emptyVocab(),
        )
        page()
        expect(await screen.findByText("No levels of theory have been deposited in this archive yet.")).toBeVisible()
        expect(screen.queryByLabelText("Method or basis")).not.toBeInTheDocument()
    })
})

describe("MethodsIndexPage: paging the levels of theory", () => {
    it("an archive with more levels than one page says so, and Next asks for the following window", async () => {
        const user = userEvent.setup()
        const seen: string[] = []
        server.use(
            ...emptyVocab(),
            http.get(LOT_ENDPOINT, ({ request }) => {
                const params = new URL(request.url).searchParams
                const offset = Number(params.get("offset") ?? 0)
                const limit = Number(params.get("limit") ?? 200)
                seen.push(`${offset}:${limit}`)
                const all = Array.from({ length: 450 }, (_, index) => lotRecord({
                    level_of_theory: { level_of_theory_ref: `lot_${index}`, method: `m${index}`, basis: "def2tzvp", dispersion: null, solvent: null, lot_hash: `h${index}`, created_at: "2026-07-21T11:59:29Z" },
                }))
                const records = all.slice(offset, offset + limit)
                return HttpResponse.json({ records, pagination: { offset, limit, returned: records.length, total: all.length } })
            }),
        )
        page()
        expect(await screen.findByText("Showing 1–200 of 450 levels of theory.")).toBeVisible()
        expect(seen[0]).toBe("0:200")
        await user.click(screen.getByRole("button", { name: "Next" }))
        expect(await screen.findByText("Showing 201–400 of 450 levels of theory.")).toBeVisible()
        expect(seen).toContain("200:200")
        expect(await screen.findByRole("link", { name: "m200/def2tzvp" })).toBeVisible()
    })

    it("an archive that fits one page shows no paging buttons", async () => {
        server.use(
            ...emptyVocab(),
            http.get(LOT_ENDPOINT, () => HttpResponse.json({ records: [lotRecord()], pagination: { offset: 0, limit: 200, returned: 1, total: 1 } })),
        )
        page()
        await screen.findByRole("link", { name: "b3lyp/def2tzvp" })
        expect(screen.queryByRole("button", { name: "Next" })).not.toBeInTheDocument()
    })
})

describe("MethodsIndexPage: on a phone", () => {
    afterEach(() => { delete (window as { matchMedia?: unknown }).matchMedia })
    it("draws the catalogue and the vocabulary as lists of records, with no table to scroll sideways", async () => {
        window.matchMedia = vi.fn().mockImplementation((query: string) => ({
            matches: query === "(max-width: 40rem)", media: query, addEventListener: () => {}, removeEventListener: () => {},
            addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false, onchange: null,
        })) as unknown as typeof window.matchMedia
        server.use(
            http.get(LOT_ENDPOINT, () => HttpResponse.json({ records: [], pagination: { offset: 0, limit: 200, returned: 0, total: 0 } })),
            http.get("/api/v1/scientific/meta/software", () => HttpResponse.json({ results: [{ value: "orca", display_name: "ORCA", count: 7 }] })),
            http.get("/api/v1/scientific/meta/workflow-tools", () => HttpResponse.json({ results: [] })),
            http.get("/api/v1/scientific/methods", () => HttpResponse.json({ request: { include: [] }, review_summary: {}, records: [b3lypCard()] })),
            http.get("/api/v1/scientific/basis-sets", () => HttpResponse.json({ request: { include: [] }, review_summary: {}, records: [] })),
        )
        page()
        expect(await screen.findByRole("heading", { name: "B3LYP" })).toBeInTheDocument()
        expect(await screen.findByRole("heading", { name: "ORCA" })).toBeInTheDocument()
        expect(screen.queryByRole("table")).toBeNull()
        const articles = screen.getAllByRole("article")
        expect(articles.length).toBeGreaterThanOrEqual(2)
        expect(within(articles[0]).getByRole("link", { name: "B3LYP" })).toHaveAttribute("href", "/methods/method/b3lyp")
        expect(within(articles[0]).getByText("416")).toBeInTheDocument()
    })
})
