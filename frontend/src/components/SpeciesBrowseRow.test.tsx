import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import type { SpeciesBrowseRecord } from "../api/browseApi"
import { SpeciesBrowseRow } from "./SpeciesBrowseRow"

afterEach(cleanup)

function renderRow(record: SpeciesBrowseRecord) {
    return render(
        <MemoryRouter>
            <ul>
                <SpeciesBrowseRow record={record} />
            </ul>
        </MemoryRouter>,
    )
}

function record(overrides: Partial<SpeciesBrowseRecord> = {}): SpeciesBrowseRecord {
    return {
        species_ref: "spc_one",
        canonical_smiles: "[CH3]",
        formula: "CH3",
        charge: 0,
        multiplicity: 2,
        entries: [{
            species_entry_ref: "spe_one",
            species_entry_kind: "minimum",
            electronic_state_kind: "ground",
            review: { status: "not_reviewed" },
        }],
        ...overrides,
    } as SpeciesBrowseRecord
}

describe("SpeciesBrowseRow: the name", () => {
    it("titles the row by the SMILES alone, linked to the molecule, with no formula", () => {
        renderRow(record())
        const title = document.querySelector(".browse-row-title") as HTMLElement
        expect(title).toHaveTextContent(/^\[CH3\]$/)
        expect(title).toHaveAttribute("href", "/species/spc_one")
        expect(title.querySelector("sub")).toBeNull()
    })
})

// Design-system adoption: the row's box
// (padding/border/radius/background) comes from the shared `.card`
// primitive, and the ref renders through the shared `.data` step instead of
// its own one-off 11px mono run.
describe("SpeciesBrowseRow: design-system primitive adoption", () => {
    it("the row carries the shared .card primitive alongside its own .species-browse-row class", () => {
        renderRow(record())
        const row = document.querySelector(".species-browse-row") as HTMLElement
        expect(row).toHaveClass("card")
        expect(row).toHaveClass("browse-row")
    })

    it("the row prints no public ref", () => {
        renderRow(record())
        const row = document.querySelector(".species-browse-row") as HTMLElement
        expect(within(row).queryByText("spc_one")).not.toBeInTheDocument()
        expect(row.textContent).not.toMatch(/spc_|spe_/)
        expect(row.querySelector(".browse-ref")).toBeNull()
    })

    it("the review-status pill uses the shared .value-pill--muted variant, alongside the classification .value-pill", () => {
        renderRow(record())
        const row = document.querySelector(".species-browse-row") as HTMLElement
        const kindPill = within(row).getByText("minimum · ground")
        expect(kindPill.closest(".value-pill")).toBeTruthy()
        const reviewPill = within(row).getByText("not reviewed")
        expect(reviewPill).toHaveClass("value-pill")
        expect(reviewPill).toHaveClass("value-pill--muted")
    })
})

// What each entry holds: the counts of its thermo and statmech records and the energy levels they stand at, from the
// entry's own availability. A kind with no records is left out, never written as 0, and no level is called best.
describe("SpeciesBrowseRow: record counts and energy levels", () => {
    const base = { has_thermo: true, has_statmech: true, has_transport: false, has_conformers: false, calculation_count: 3 }
    const level = (ref: string, fields: Record<string, unknown>) => ({ level_of_theory_ref: ref, method: "m", basis: "b", ...fields })

    function withAvailability(availability: Record<string, unknown>, more: Record<string, unknown> = {}) {
        return record({
            entries: [{
                species_entry_ref: "spe_one",
                species_entry_kind: "minimum",
                electronic_state_kind: "ground",
                review: { status: "not_reviewed" },
                availability: { ...base, ...availability },
                ...more,
            }] as unknown as SpeciesBrowseRecord["entries"],
        })
    }

    it("writes the counts and the levels inside the entry's own chip", () => {
        renderRow(withAvailability({
            thermo_count: 2,
            statmech_count: 1,
            energy_levels: [level("lot_a", { method: "wb97xd", basis: "def2tzvp", method_name: "ωB97X-D", basis_name: "def2-TZVP" })],
            energy_levels_more: 1,
        }))
        const chip = document.querySelector(".browse-entry-chip") as HTMLElement
        expect(within(chip).getByText("2 thermo · 1 statmech")).toBeVisible()
        const levels = chip.querySelector(".browse-entry-levels") as HTMLElement
        expect(levels).toBeVisible()
        expect(levels.textContent).toBe("energy ωB97X-D/def2-TZVP and 1 more")
        // Each level is one unbreakable piece, so a narrow row breaks between levels and not inside a basis-set name.
        expect(Array.from(levels.querySelectorAll(".browse-entry-level")).map((n) => n.textContent)).toEqual(["ωB97X-D/def2-TZVP"])
    })

    it("leaves a zero count out instead of writing 0", () => {
        renderRow(withAvailability({ thermo_count: 2, statmech_count: 0 }))
        const row = document.querySelector(".species-browse-row") as HTMLElement
        expect(within(row).getByText("2 thermo")).toBeVisible()
        expect(row.textContent).not.toMatch(/0 statmech|statmech/)
    })

    it("shows neither line for an entry with no records", () => {
        renderRow(withAvailability({ has_thermo: false, has_statmech: false, thermo_count: 0, statmech_count: 0, energy_levels: [], energy_levels_more: 0 }))
        expect(document.querySelector(".browse-entry-records")).toBeNull()
        expect(document.querySelector(".browse-entry-levels")).toBeNull()
    })

    it("shows nothing from a server that sends no counts", () => {
        renderRow(withAvailability({}))
        expect(document.querySelector(".browse-entry-records")).toBeNull()
        expect(document.querySelector(".browse-entry-levels")).toBeNull()
    })

    it("gives each entry of a species its own counts", () => {
        const entry = (ref: string, thermo: number) => ({
            species_entry_ref: ref,
            species_entry_kind: "minimum",
            electronic_state_kind: "ground",
            review: { status: "not_reviewed" },
            availability: { ...base, thermo_count: thermo, statmech_count: 0 },
        })
        renderRow(record({ entries: [entry("spe_a", 1), entry("spe_b", 4)] as unknown as SpeciesBrowseRecord["entries"] }))
        const chips = [...document.querySelectorAll(".browse-entry-chip")] as HTMLElement[]
        expect(within(chips[0]).getByText("1 thermo")).toBeVisible()
        expect(within(chips[1]).getByText("4 thermo")).toBeVisible()
    })

    it("never ranks a level", () => {
        renderRow(withAvailability({ thermo_count: 1, statmech_count: 0, energy_levels: [level("lot_a", {}), level("lot_b", { method: "x" })], energy_levels_more: 3 }))
        expect(document.querySelector(".species-browse-row")?.textContent).not.toMatch(/best|top|recommended|preferred/i)
    })

    it("says nothing on a reference row, whose availability counts scientific records only", () => {
        const { unmount } = render(
            <MemoryRouter>
                <ul>
                    <SpeciesBrowseRow record={withAvailability({ thermo_count: 2, statmech_count: 1, energy_levels: [level("lot_a", {})] })} reference />
                </ul>
            </MemoryRouter>,
        )
        expect(document.querySelector(".browse-entry-records")).toBeNull()
        expect(document.querySelector(".browse-entry-levels")).toBeNull()
        unmount()
    })
})
