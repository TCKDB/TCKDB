import { cleanup, render, screen, within } from "@testing-library/react"
import axe from "axe-core"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import type { StatmechRecord } from "../api/statmechApi"
import { TorsionsTable } from "./StatmechTorsionsTable"

afterEach(cleanup)

const rows = [
    { torsion_index: 1, treatment_kind: "hindered_rotor", dimension: 1, symmetry_number: 3, source_scan_calculation_ref: "calc_scan", invalidated_reason: null },
    { torsion_index: 2, treatment_kind: null, dimension: 1, symmetry_number: null, source_scan_calculation_ref: null, invalidated_reason: "scan did not close" },
] as unknown as NonNullable<StatmechRecord["torsions"]>

const show = (ownerRef = "stm_1") => render(<MemoryRouter><TorsionsTable rows={rows} ownerRef={ownerRef} /></MemoryRouter>)

describe("TorsionsTable", () => {
    it("aligns a body cell as its header is aligned, so the numbers sit under their headers", () => {
        show()
        const table = screen.getByRole("table", { name: "Torsions" })
        const heads = [...table.querySelectorAll("thead th")] as HTMLElement[]
        const cells = [...(table.querySelector("tbody tr") as HTMLElement).querySelectorAll("th, td")] as HTMLElement[]
        for (const name of ["Index", "Dimension", "Symmetry number"]) {
            const at = heads.findIndex((head) => head.textContent === name)
            expect(heads[at], name).toHaveClass("record-table-num")
            expect(cells[at], name).toHaveClass("record-table-num")
            expect(cells[at], name).not.toHaveClass("record-table-text")
        }
        const treatment = heads.findIndex((head) => head.textContent === "Treatment")
        expect(heads[treatment]).not.toHaveClass("record-table-num")
        expect(cells[treatment]).not.toHaveClass("record-table-num")
    })

    it("names each torsion in the phone list by its number in words", () => {
        window.matchMedia = vi.fn().mockImplementation((query: string) => ({
            matches: query === "(max-width: 40rem)", media: query, addEventListener: () => {}, removeEventListener: () => {}, addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false, onchange: null,
        })) as unknown as typeof window.matchMedia
        try {
            show()
            expect(screen.getAllByRole("heading", { level: 4 }).map((heading) => heading.textContent)).toEqual(["Torsion 1", "Torsion 2"])
        } finally {
            delete (window as { matchMedia?: unknown }).matchMedia
        }
    })

    it("is a record table with one row per torsion, headed Index, Treatment, Dimension, Symmetry number, Source scan, Invalidated", () => {
        show()
        const table = screen.getByRole("table", { name: "Torsions" })
        expect(table).toHaveClass("record-table")
        expect([...table.querySelectorAll("thead th")].map((cell) => cell.textContent)).toEqual(["Index", "Treatment", "Dimension", "Symmetry number", "Source scan", "Invalidated"])
        expect(table.querySelectorAll("tbody tr")).toHaveLength(2)
    })

    it("never lets an invalidated torsion read like a sound one, and says what is not recorded", () => {
        show()
        const sound = document.getElementById("torsion-stm_1-1") as HTMLElement
        const invalid = document.getElementById("torsion-stm_1-2") as HTMLElement
        expect(sound).toHaveTextContent("hindered rotor")
        expect(sound).toHaveTextContent("not invalidated")
        expect(within(sound).getByRole("link", { name: /calculation/i })).toHaveAttribute("href", "/calculations/calc_scan")
        expect(invalid).toHaveTextContent(/^2/)
        expect(invalid.textContent).toMatch(/invalidated/)
        expect(invalid.textContent).not.toMatch(/not invalidated/)
        expect(within(invalid).queryByRole("link")).toBeNull()
        expect(within(invalid).getAllByText("Not recorded").length).toBeGreaterThanOrEqual(3)
    })

    it("gives two records' tables no id twice", () => {
        render(<MemoryRouter><TorsionsTable rows={rows} ownerRef="stm_1" /><TorsionsTable rows={rows} ownerRef="stm_2" /></MemoryRouter>)
        const ids = [...document.querySelectorAll("[id]")].map((node) => node.id)
        expect(new Set(ids).size).toBe(ids.length)
    })

    it("says so when the archive returned no torsions", () => {
        render(<MemoryRouter><TorsionsTable rows={[]} /></MemoryRouter>)
        expect(screen.getByText("The archive returned no torsion rows.")).toBeVisible()
    })

    it("has no axe violation", async () => {
        show()
        const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false }, region: { enabled: false } } })
        expect(result.violations.map((violation) => violation.id)).toEqual([])
    })
})
