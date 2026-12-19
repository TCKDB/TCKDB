import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import axe from "axe-core"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import { SourceCalculationsTable, type SourceCalculationRow } from "./SourceCalculationsTable"
import { TableRegionOwnerContext } from "./tableRegionOwnerContext"

afterEach(cleanup)

const level = { method: "b3lyp", basis: "def2tzvp", level_of_theory_ref: "lot_a" }
const rows: SourceCalculationRow[] = [
    {
        role: "opt", calculation_ref: "calc_opt", calculation_type: "opt", review: { status: "approved" }, level_of_theory: level,
        software_release: { software_release_ref: "s1", software: "Gaussian", version: "16" },
        workflow_tool_release: { workflow_tool_release_ref: "w1", workflow_tool: "ARC", version: "1.1.0" },
    },
    { role: "sp", calculation_ref: "calc_sp", calculation_type: "sp", review: { status: "not_reviewed" }, level_of_theory: { method: "ccsd(t)", basis: "cc-pvtz" } },
]

const show = (list: SourceCalculationRow[] | null = rows, ownerRef = "stm_1") => render(
    <MemoryRouter><SourceCalculationsTable rows={list} ownerRef={ownerRef} /></MemoryRouter>,
)

describe("SourceCalculationsTable", () => {
    it("is a record table of Calculation, Role, Method, Tool and Review", () => {
        show()
        const table = screen.getByRole("table", { name: "Source calculations" })
        expect(table).toHaveClass("record-table")
        expect([...table.querySelectorAll("thead th")].map((cell) => cell.textContent)).toEqual(["Calculation", "Role", "Method", "Tool", "Review"])
    })

    it("shows the level and the program in the method cell, where the program was not shown before", () => {
        show()
        const first = document.getElementById("src-stm_1-calc_opt-0") as HTMLElement
        const method = within(first).getByRole("button", { name: /^Method of/ })
        expect(method.querySelector(".method-cell-levels")).toHaveTextContent("b3lyp/def2tzvp")
        expect(method.querySelector(".method-cell-programs")).toHaveTextContent("Gaussian 16")
        expect(method).not.toHaveTextContent("ARC")
    })

    it("names the workflow tool in its own column and a dash where there is none", () => {
        show()
        const cells = (id: string) => [...(document.getElementById(id) as HTMLElement).querySelectorAll("th, td")].map((cell) => cell.textContent ?? "")
        expect(cells("src-stm_1-calc_opt-0")[3]).toBe("ARC 1.1.0")
        expect(cells("src-stm_1-calc_sp-1")[3]).toContain("Not recorded")
    })

    it("links each calculation by words, never by ref, and says the role", () => {
        show()
        const link = screen.getAllByRole("link", { name: /calculation/i })[0]
        expect(link).toHaveAttribute("href", "/calculations/calc_opt")
        expect(link.getAttribute("aria-label")).not.toContain("calc_opt")
        const first = [...(document.getElementById("src-stm_1-calc_opt-0") as HTMLElement).querySelectorAll("th, td")].map((cell) => cell.textContent ?? "")
        const second = [...(document.getElementById("src-stm_1-calc_sp-1") as HTMLElement).querySelectorAll("th, td")].map((cell) => cell.textContent ?? "")
        expect([first[1], second[1]]).toEqual(["Geometry", "Energy"])
    })

    it("names each record's table by the record when the owner is known, so two tables never share a name", () => {
        render(
            <MemoryRouter>
                <TableRegionOwnerContext.Provider value="computed statmech record 1"><SourceCalculationsTable rows={rows} ownerRef="stm_1" /></TableRegionOwnerContext.Provider>
                <TableRegionOwnerContext.Provider value="computed statmech record 2"><SourceCalculationsTable rows={rows} ownerRef="stm_2" /></TableRegionOwnerContext.Provider>
            </MemoryRouter>,
        )
        expect(screen.getAllByRole("table").map((table) => table.querySelector("caption")?.textContent)).toEqual([
            "Source calculations, computed statmech record 1", "Source calculations, computed statmech record 2",
        ])
        expect(screen.getByRole("table", { name: "Source calculations, computed statmech record 2" })).toBeInTheDocument()
    })

    it("opens a calculation's details from its method cell", async () => {
        const user = userEvent.setup()
        show()
        await user.click(within(document.getElementById("src-stm_1-calc_opt-0") as HTMLElement).getByRole("button", { name: /^Method of/ }))
        expect(screen.getByRole("group", { name: /^Method of/ })).toHaveTextContent("Gaussian 16")
    })

    it("gives the table of two records that cite one calculation no id twice", () => {
        render(
            <MemoryRouter>
                <SourceCalculationsTable rows={rows} ownerRef="stm_1" />
                <SourceCalculationsTable rows={rows} ownerRef="stm_2" />
            </MemoryRouter>,
        )
        const ids = [...document.querySelectorAll("[id]")].map((node) => node.id)
        expect(new Set(ids).size).toBe(ids.length)
        expect(document.getElementById("src-stm_2-calc_opt-0")).not.toBeNull()
    })

    it("says so when the archive returned no rows", () => {
        show([])
        expect(screen.getByText("The archive returned no source-calculation rows.")).toBeVisible()
        cleanup()
        show(null)
        expect(screen.getByText("The archive returned no source-calculation rows.")).toBeVisible()
    })

    it("has no axe violation", async () => {
        const spy = vi.spyOn(console, "error").mockImplementation(() => undefined)
        show()
        const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false }, region: { enabled: false } } })
        expect(result.violations.map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.html).join(" | ")}`)).toEqual([])
        spy.mockRestore()
    })
})
