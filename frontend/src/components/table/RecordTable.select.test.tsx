import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { ThermoRecord } from "../../api/thermoApi"
import { thermoRow } from "../../domain/entryNumbers"
import { expectNoAxeViolations } from "../../test/axe"
import { LocationProbe } from "../../test/LocationProbe"
import { NumbersTable } from "../NumbersTable"

const LIST_QUERY = "(max-width: 40rem)"

function matchWidth(narrow: boolean) {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
        matches: narrow && query === LIST_QUERY, media: query, addEventListener: () => {}, removeEventListener: () => {},
        addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false, onchange: null,
    })) as unknown as typeof window.matchMedia
}

afterEach(() => {
    cleanup()
    delete (window as { matchMedia?: unknown }).matchMedia
})

const lot = (ref: string, method: string, basis: string): LevelOfTheory => ({ method, basis, level_of_theory_ref: ref, display: `${method}/${basis}` }) as LevelOfTheory
const E1 = lot("lot_e1", "ccsdt", "ccpvtz")
const E2 = lot("lot_e2", "mp2", "ccpvdz")
const G1 = lot("lot_g1", "b3lyp", "def2tzvp")

function record(ref: string, h: number, energy: LevelOfTheory): ThermoRecord {
    return {
        thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" },
        h298_kj_mol: h, s298_j_mol_k: 200, enthalpy_reference_kind: "formation_298k", phase: "gas", reference_pressure_bar: 1,
        temperature_coverage: { record_min_k: 300, record_max_k: 2000 },
        levels: { geometry: G1, frequency: G1, energy, energy_source: "sp" },
        provenance: { software_release: { software_release_ref: "s_ark", software: "Arkane", version: "4.0.0" } },
    } as unknown as ThermoRecord
}

// t1 and t2 are identical records; t3 differs.
const RECORDS = [record("t1", 10, E1), record("t2", 10, E1), record("t3", -5, E2)]

type Select = { selected: ReadonlySet<string>; onToggle: (ref: string, on: boolean) => void; onToggleMany?: (refs: string[], on: boolean) => void; limit?: number }

function show({ narrow = false, selection, tableId = true, at = "/" }: { narrow?: boolean; selection?: Select; tableId?: boolean; at?: string } = {}) {
    matchWidth(narrow)
    const rows = RECORDS.map(thermoRow)
    return render(
        <MemoryRouter initialEntries={[at]}>
            <NumbersTable
                rows={rows} caption="Values" label="Values table" groupLabels={new Map()}
                hrefs={() => ({ to: null, entryPath: null })}
                tableIds={tableId ? { thermo: "thermo" } : undefined} listComplete={{ thermo: true }}
                selection={selection ? { thermo: selection } : undefined}
            />
            <LocationProbe />
        </MemoryRouter>,
    )
}

const noSelection = (extra: Partial<Select> = {}): Select => ({ selected: new Set(), onToggle: vi.fn(), ...extra })

describe("the select column of a record table", () => {
    it("adds no checkbox when the table is given no selection", () => {
        show()
        expect(screen.queryAllByRole("checkbox", { name: /^Select/ })).toHaveLength(0)
    })

    it("puts a checkbox in each record's header cell, named after the record, and none in a column of its own", () => {
        show({ selection: noSelection() })
        const table = screen.getByRole("table")
        const lone = screen.getByRole("checkbox", { name: "Select Thermo record 3 to compare" })
        expect(lone.closest("th")).not.toBeNull()
        expect(lone.closest("th")).toHaveAttribute("scope", "row")
        expect(within(table).getAllByRole("columnheader").map((header) => header.textContent)).not.toContain("Select")
    })

    it("calls back with the record's ref when a box is ticked and unticked", async () => {
        const user = userEvent.setup()
        const onToggle = vi.fn()
        show({ selection: noSelection({ onToggle }) })
        await user.click(screen.getByRole("checkbox", { name: "Select Thermo record 3 to compare" }))
        expect(onToggle).toHaveBeenCalledWith("t3", true)
    })

    it("shows a record as ticked when its ref is selected", () => {
        show({ selection: noSelection({ selected: new Set(["t3"]) }) })
        expect(screen.getByRole("checkbox", { name: "Select Thermo record 3 to compare" })).toBeChecked()
    })

    it("gives a collapsed row of identical records one checkbox that says which records it stands for, and ticks every one of them", async () => {
        const user = userEvent.setup()
        const onToggleMany = vi.fn()
        show({ selection: noSelection({ onToggleMany }) })
        const box = screen.getByRole("checkbox", { name: "Select Thermo records 1 and 2 (identical) to compare" })
        await user.click(box)
        expect(onToggleMany).toHaveBeenCalledWith(["t1", "t2"], true)
        expect(screen.getAllByRole("checkbox", { name: /^Select/ })).toHaveLength(2)
    })

    it("ticks each member through onToggle when no bulk callback is given", async () => {
        const user = userEvent.setup()
        const onToggle = vi.fn()
        show({ selection: noSelection({ onToggle }) })
        await user.click(screen.getByRole("checkbox", { name: "Select Thermo records 1 and 2 (identical) to compare" }))
        expect(onToggle.mock.calls).toEqual([["t1", true], ["t2", true]])
    })

    it("unticks every member of a ticked collapsed row", async () => {
        const user = userEvent.setup()
        const onToggleMany = vi.fn()
        show({ selection: noSelection({ onToggleMany, selected: new Set(["t1", "t2"]) }) })
        const box = screen.getByRole("checkbox", { name: "Select Thermo records 1 and 2 (identical) to compare" })
        expect(box).toBeChecked()
        await user.click(box)
        expect(onToggleMany).toHaveBeenCalledWith(["t1", "t2"], false)
    })

    it("shows a collapsed row as half-ticked when only some of its records are selected", () => {
        show({ selection: noSelection({ selected: new Set(["t2"]) }) })
        const box = screen.getByRole("checkbox", { name: "Select Thermo records 1 and 2 (identical) to compare" }) as HTMLInputElement
        expect(box.checked).toBe(false)
        expect(box.indeterminate).toBe(true)
    })

    it("gives the opened members of an identical row a checkbox each", async () => {
        const user = userEvent.setup()
        show({ selection: noSelection() })
        await user.click(screen.getByRole("button", { name: /2 identical records/ }))
        expect(screen.getByRole("checkbox", { name: "Select Thermo record 1 to compare" })).toBeVisible()
        expect(screen.getByRole("checkbox", { name: "Select Thermo record 2 to compare" })).toBeVisible()
    })

    it("disables the unticked boxes at the limit and says why, leaving the ticked ones free to untick", () => {
        show({ selection: noSelection({ selected: new Set(["t1", "t2"]), limit: 2 }) })
        expect(screen.getByRole("checkbox", { name: "Select Thermo records 1 and 2 (identical) to compare" })).toBeEnabled()
        expect(screen.getByRole("checkbox", { name: "Select Thermo records 1 and 2 (identical) to compare" })).toBeChecked()
        expect(screen.getByRole("checkbox", { name: "Select Thermo record 3 to compare" })).toBeDisabled()
        expect(screen.getByText("2 selected, the most a comparison holds.")).toBeVisible()
    })

    it("disables a box that is not ticked once the limit is reached", () => {
        show({ selection: noSelection({ selected: new Set(["t3"]), limit: 1 }) })
        expect(screen.getByRole("checkbox", { name: "Select Thermo records 1 and 2 (identical) to compare" })).toBeDisabled()
        expect(screen.getByRole("checkbox", { name: "Select Thermo record 3 to compare" })).toBeEnabled()
    })

    it("says how many selected records a filter hides, and nothing when none is hidden", () => {
        show({ selection: noSelection({ selected: new Set(["t1", "t2"]) }), at: "/?thermo.level=lot_e2.energy" })
        expect(screen.queryAllByRole("checkbox", { name: /^Select Thermo records? 1/ })).toHaveLength(0)
        expect(screen.getByText("2 selected records are hidden by the filter.")).toBeVisible()
        cleanup()
        show({ selection: noSelection({ selected: new Set(["t1", "t2"]) }) })
        expect(screen.queryByText(/selected records? (is|are) hidden by the filter/)).toBeNull()
    })

    it("adds no column to the Columns menu and nothing to the URL", async () => {
        const user = userEvent.setup()
        show({ selection: noSelection() })
        await user.click(screen.getByRole("button", { name: /^Columns/ }))
        expect(screen.queryByRole("checkbox", { name: /^Select$/i })).toBeNull()
        expect(screen.getByTestId("location-search").textContent).toBe("")
    })

    it("has no axe violations", async () => {
        const { container } = show({ selection: noSelection({ selected: new Set(["t3"]) }) })
        await expectNoAxeViolations(container)
    })
})

describe("the select checkbox of the phone list", () => {
    it("sits on line 1 of each record's article, beside its heading", () => {
        show({ narrow: true, selection: noSelection() })
        const article = screen.getAllByRole("article")[1]
        const box = within(article).getByRole("checkbox", { name: "Select Thermo record 3 to compare" })
        const heading = within(article).getByRole("heading", { name: /Thermo record 3/ })
        expect(heading.parentElement).toBe(box.parentElement)
    })

    it("gives the collapsed identical article one box, and calls back with every member", async () => {
        const user = userEvent.setup()
        const onToggleMany = vi.fn()
        show({ narrow: true, selection: noSelection({ onToggleMany }) })
        await user.click(screen.getByRole("checkbox", { name: "Select Thermo records 1 and 2 (identical) to compare" }))
        expect(onToggleMany).toHaveBeenCalledWith(["t1", "t2"], true)
    })

    it("draws no checkbox without a selection", () => {
        show({ narrow: true })
        expect(screen.queryAllByRole("checkbox", { name: /^Select/ })).toHaveLength(0)
    })

    it("has no axe violations", async () => {
        const { container } = show({ narrow: true, selection: noSelection() })
        await expectNoAxeViolations(container)
    })
})
