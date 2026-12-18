import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { resetAllRequestCaches } from "../api/requestCache"
import { expectNoAxeViolations } from "../test/axe"
import { LocationProbe } from "../test/LocationProbe"
import { EntryNumbers } from "./EntryNumbers"
import "../design-system.css"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup(); resetAllRequestCaches() })
afterAll(() => server.close())

const entryRef = "spe_numbers_select"
const speciesRef = "spc_numbers_select"
const summary = { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }
const lot = (ref: string, method: string) => ({ method, basis: "def2tzvp", display: `${method}/def2tzvp`, level_of_theory_ref: ref })

const thermo = (ref: string, h: number, method: string) => ({
    thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: h, s298_j_mol_k: 190,
    enthalpy_reference_kind: "formation_298k", phase: "gas", reference_pressure_bar: 1,
    levels: { geometry: lot("lot_g", "b3lyp"), frequency: lot("lot_g", "b3lyp"), energy: lot(`lot_${method}`, method), energy_source: "sp" },
    provenance: { software_release: { software_release_ref: "s", software: "Arkane", version: "4.0.0" } },
})
const statmech = (ref: string, symmetry: number) => ({
    statmech: { statmech_ref: ref, scientific_origin: "computed", statmech_treatment: "rrho", point_group: "C2v", external_symmetry: symmetry, created_at: "2026-07-29T08:26:29", review: { status: "approved" } },
    species: { species_ref: speciesRef, species_entry_ref: entryRef },
    levels: { geometry: lot("lot_g", "b3lyp"), frequency: lot("lot_g", "b3lyp"), energy: lot("lot_g", "b3lyp"), energy_source: "opt" },
    evidence_summary: { source_calculation_count: 3, has_opt_calculation: true, has_freq_calculation: true, has_sp_calculation: true, has_rotor_scans: false, torsion_count: 0, has_frequency_scale_factor: false, has_conformer_context: false },
    available_sections: { has_source_calculations: true, has_torsions: false, has_electronic_levels: false, has_frequencies: true, has_conformers: false, has_review: true },
})

function serve(records: { thermo: unknown[]; statmech: unknown[] }) {
    const list = (rows: unknown[]) => ({ species_entry_ref: entryRef, review_summary: summary, records: rows, pagination: { offset: 0, limit: 50, returned: rows.length, total: rows.length } })
    server.use(
        http.get(`/api/v1/scientific/species-entries/${entryRef}/thermo`, () => HttpResponse.json(list(records.thermo))),
        http.get(`/api/v1/scientific/species-entries/${entryRef}/statmech`, () => HttpResponse.json(list(records.statmech))),
        http.get(`/api/v1/scientific/species-entries/${entryRef}/transport`, () => HttpResponse.json(list([]))),
        http.get("/api/v1/scientific/species/search", () => HttpResponse.json({
            records: [{
                species_ref: speciesRef, canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", formula: "CH3", charge: 0, multiplicity: 2, stereo_kind: "achiral",
                entries: [{ species_entry_ref: entryRef, species_entry_kind: "minimum", electronic_state_kind: "ground", review: { status: "not_reviewed" }, availability: { has_thermo: true, has_statmech: true, has_transport: false, has_conformers: false, calculation_count: 1 } }],
            }],
        })),
    )
}

const THERMO = [thermo("thm_a", 100, "ccsdt"), thermo("thm_b", 110, "mp2"), thermo("thm_c", 120, "ccsd")]
const STATMECH = [statmech("stm_a", 2), statmech("stm_b", 6)]

function page(extra: { speciesRef?: string; compact?: boolean } = { speciesRef }, at = "/") {
    return render(
        <MemoryRouter initialEntries={[at]}>
            <EntryNumbers entryRef={entryRef} entryPath={`/species-entries/${entryRef}`} conformerQuery="" conformers={[]} {...extra} />
            <LocationProbe />
        </MemoryRouter>,
    )
}

const box = (name: string) => screen.findByRole("checkbox", { name })

describe("the select column and tray on the entry page", () => {
    it("puts a checkbox on every thermo and statmech record", async () => {
        serve({ thermo: THERMO, statmech: STATMECH })
        page()
        await box("Select Thermo record 1 to compare")
        expect(screen.getAllByRole("checkbox", { name: /^Select Thermo record \d to compare$/ })).toHaveLength(3)
        expect(screen.getAllByRole("checkbox", { name: /^Select Statmech record \d to compare$/ })).toHaveLength(2)
    })

    it("shows no tray until a record is ticked", async () => {
        serve({ thermo: THERMO, statmech: STATMECH })
        page()
        await box("Select Thermo record 1 to compare")
        expect(screen.queryByRole("region", { name: "Records chosen for comparison" })).toBeNull()
    })

    it("shows the tray with the records ticked, a Compare link carrying the kind and the ids in the order ticked, and Clear", async () => {
        const user = userEvent.setup()
        serve({ thermo: THERMO, statmech: STATMECH })
        page()
        await user.click(await box("Select Thermo record 3 to compare"))
        const tray = screen.getByRole("region", { name: "Records chosen for comparison" })
        expect(tray).toHaveTextContent("1 selected: Thermo record 3")
        expect(within(tray).queryByRole("link")).toBeNull()
        await user.click(screen.getByRole("checkbox", { name: "Select Thermo record 1 to compare" }))
        expect(tray).toHaveTextContent("2 selected: Thermo records 3 and 1")
        expect(within(tray).getByRole("link", { name: "Compare 2 thermo records" })).toHaveAttribute("href", `/species/${speciesRef}/compare?kind=thermo&ids=thm_c,thm_a`)
    })

    it("offers a link per kind that has two ticked records", async () => {
        const user = userEvent.setup()
        serve({ thermo: THERMO, statmech: STATMECH })
        page()
        await user.click(await box("Select Thermo record 1 to compare"))
        await user.click(screen.getByRole("checkbox", { name: "Select Thermo record 2 to compare" }))
        await user.click(screen.getByRole("checkbox", { name: "Select Statmech record 1 to compare" }))
        await user.click(screen.getByRole("checkbox", { name: "Select Statmech record 2 to compare" }))
        const tray = screen.getByRole("region", { name: "Records chosen for comparison" })
        expect(within(tray).getByRole("link", { name: "Compare 2 thermo records" })).toHaveAttribute("href", expect.stringContaining("kind=thermo"))
        expect(within(tray).getByRole("link", { name: "Compare 2 statmech records" })).toHaveAttribute("href", expect.stringContaining("kind=statmech"))
    })

    it("empties the tray and the ticks on Clear", async () => {
        const user = userEvent.setup()
        serve({ thermo: THERMO, statmech: STATMECH })
        page()
        await user.click(await box("Select Thermo record 1 to compare"))
        await user.click(screen.getByRole("button", { name: "Clear" }))
        expect(screen.queryByRole("region", { name: "Records chosen for comparison" })).toBeNull()
        expect(screen.getByRole("checkbox", { name: "Select Thermo record 1 to compare" })).not.toBeChecked()
    })

    it("unticking the last record removes the tray", async () => {
        const user = userEvent.setup()
        serve({ thermo: THERMO, statmech: STATMECH })
        page()
        await user.click(await box("Select Thermo record 1 to compare"))
        await user.click(screen.getByRole("checkbox", { name: "Select Thermo record 1 to compare" }))
        expect(screen.queryByRole("region", { name: "Records chosen for comparison" })).toBeNull()
    })

    it("has no checkbox in the compact form or without a molecule to compare on", async () => {
        serve({ thermo: THERMO, statmech: STATMECH })
        page({ compact: true, speciesRef })
        await screen.findByRole("region", { name: "Table of numbers, thermochemistry" })
        expect(screen.queryAllByRole("checkbox", { name: /^Select/ })).toHaveLength(0)
        cleanup()
        resetAllRequestCaches()
        serve({ thermo: THERMO, statmech: STATMECH })
        page({})
        await screen.findByRole("region", { name: "Table of numbers, thermochemistry" })
        expect(screen.queryAllByRole("checkbox", { name: /^Select/ })).toHaveLength(0)
    })

    it("has no axe violations with the tray showing", async () => {
        const user = userEvent.setup()
        serve({ thermo: THERMO, statmech: STATMECH })
        const { container } = page()
        await user.click(await box("Select Thermo record 1 to compare"))
        await user.click(screen.getByRole("checkbox", { name: "Select Thermo record 2 to compare" }))
        await expectNoAxeViolations(container)
    })

    it("keeps the ticks in the address, beside the table's own keys, so Back and a reload bring them back", async () => {
        const user = userEvent.setup()
        serve({ thermo: THERMO, statmech: STATMECH })
        page({ speciesRef }, "/?selection=default&conformer=cgr_1")
        await user.click(await box("Select Thermo record 3 to compare"))
        await user.click(screen.getByRole("checkbox", { name: "Select Thermo record 1 to compare" }))
        const params = new URLSearchParams(screen.getByTestId("location-search").textContent ?? "")
        expect(params.get("pick.thermo")).toBe("thm_c,thm_a")
        expect(params.get("selection")).toBe("default")
        expect(params.get("conformer")).toBe("cgr_1")
        expect(screen.getByTestId("location-search").textContent).toContain("pick.thermo=thm_c,thm_a")
    })

    it("opens with the records named in the address already ticked and the tray showing, ignoring a ref this entry does not list", async () => {
        serve({ thermo: THERMO, statmech: STATMECH })
        page({ speciesRef }, "/?pick.thermo=thm_c,thm_nope,thm_a&pick.statmech=stm_b")
        await box("Select Thermo record 3 to compare")
        expect(screen.getByRole("checkbox", { name: "Select Thermo record 3 to compare" })).toBeChecked()
        expect(screen.getByRole("checkbox", { name: "Select Thermo record 1 to compare" })).toBeChecked()
        expect(screen.getByRole("checkbox", { name: "Select Thermo record 2 to compare" })).not.toBeChecked()
        expect(screen.getByRole("checkbox", { name: "Select Statmech record 2 to compare" })).toBeChecked()
        const tray = screen.getByRole("region", { name: "Records chosen for comparison" })
        expect(tray).toHaveTextContent("3 selected: Thermo records 3 and 1 · Statmech record 2")
        expect(within(tray).getByRole("link", { name: "Compare 2 thermo records" })).toHaveAttribute("href", `/species/${speciesRef}/compare?kind=thermo&ids=thm_c,thm_a`)
    })

    it("removes the ticks from the address on Clear and moves focus to the section's heading", async () => {
        const user = userEvent.setup()
        serve({ thermo: THERMO, statmech: STATMECH })
        page({ speciesRef }, "/?pick.thermo=thm_a")
        await box("Select Thermo record 1 to compare")
        await user.click(screen.getByRole("button", { name: "Clear" }))
        expect(screen.getByTestId("location-search").textContent).toBe("")
        expect(screen.getByRole("heading", { name: "Numbers for this entry" })).toHaveFocus()
    })

    it("announces the tray through a status line that is there before anything is ticked", async () => {
        const user = userEvent.setup()
        serve({ thermo: THERMO, statmech: STATMECH })
        page()
        await box("Select Thermo record 1 to compare")
        const status = screen.getAllByRole("status").find((node) => node.className.includes("compare-visually-hidden"))
        expect(status).toBeDefined()
        expect(status).toHaveTextContent("")
        await user.click(screen.getByRole("checkbox", { name: "Select Thermo record 1 to compare" }))
        expect(status).toHaveTextContent("1 selected: Thermo record 1")
    })

    it("scrolls a control that takes focus under the tray up clear of it, and leaves one above it alone", async () => {
        const user = userEvent.setup()
        serve({ thermo: THERMO, statmech: STATMECH })
        page()
        await user.click(await box("Select Thermo record 1 to compare"))
        const tray = screen.getByRole("region", { name: "Records chosen for comparison" })
        const at = (top: number, bottom: number) => ({ top, bottom, left: 0, right: 10, width: 10, height: bottom - top, x: 0, y: top, toJSON: () => ({}) }) as DOMRect
        tray.getBoundingClientRect = () => at(800, 880)
        const scrollBy = vi.fn()
        window.scrollBy = scrollBy as unknown as typeof window.scrollBy
        const target = screen.getByRole("checkbox", { name: "Select Thermo record 2 to compare" })
        target.getBoundingClientRect = () => at(820, 840)
        target.focus()
        expect(scrollBy).toHaveBeenCalledWith({ top: 48, behavior: "instant" })
        scrollBy.mockClear()
        target.blur()
        target.getBoundingClientRect = () => at(400, 420)
        target.focus()
        expect(scrollBy).not.toHaveBeenCalled()
    })
})
