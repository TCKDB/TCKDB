import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../api/scientificSchemas"
import type { ShapeCalculation, ShapeEnergy, ShapeRow } from "../domain/conformerGallery"
import type { SinglePointsState } from "../hooks/useSpeciesSinglePoints"
import { LocationProbe } from "../test/LocationProbe"
import { ShapeEnergies } from "./ShapeEnergies"

afterEach(cleanup)

const level = (ref: string, basis = "def2tzvp"): LevelOfTheory => ({ method: "b3lyp", basis, level_of_theory_ref: ref }) as LevelOfTheory
const ready = { status: "ready", records: [], capped: false } as unknown as SinglePointsState
const failed = { status: "failed" } as unknown as SinglePointsState

function calculation(ref: string, extra: Partial<ShapeCalculation> = {}): ShapeCalculation {
    return { ref, type: "opt", levelRef: "lot_a", levelLabel: "b3lyp/def2tzvp", level: level("lot_a"), program: "Gaussian 16", programName: "Gaussian", programVersion: "16", workflowTool: null, review: "not_reviewed", ...extra }
}

function energy(ref: string, hartree: number | null, extra: Partial<ShapeEnergy> = {}): ShapeEnergy {
    return { ...calculation(ref, { type: "sp" }), kind: "sp", energyKind: "electronic_energy", hartree, ...extra }
}

const optEnergy = (ref: string, hartree: number | null, extra: Partial<ShapeEnergy> = {}) =>
    energy(ref, hartree, { type: "opt", kind: "opt", energyKind: "final_energy", ...extra })

/** In order: opt 1 and freq 2 at level a with Gaussian; three single points at level b with ORCA (4 and 5 alike). */
const SHAPE: ShapeRow[] = [{
    observationRef: "co_1",
    foundBy: [calculation("c_opt"), calculation("c_freq", { type: "freq" })],
    energies: [
        optEnergy("c_opt", -40.5),
        energy("c_sp1", -40.9, { levelRef: "lot_b", level: level("lot_b", "cc-pvtz"), program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" }),
        energy("c_sp2", -40.9, { levelRef: "lot_b", level: level("lot_b", "cc-pvtz"), program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" }),
        energy("c_sp3", -40.8, { levelRef: "lot_b", level: level("lot_b", "cc-pvtz"), program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" }),
    ],
}]

function show(rows: ShapeRow[], { start = "/", singlePoints = ready, optimisations = ready }: { start?: string; singlePoints?: SinglePointsState; optimisations?: SinglePointsState } = {}) {
    return render(
        <MemoryRouter initialEntries={[start]}>
            <ShapeEnergies rows={rows} singlePoints={singlePoints} optimisations={optimisations} />
            <LocationProbe />
        </MemoryRouter>,
    )
}

const groupHeaders = () => [...document.querySelectorAll("th[scope='rowgroup']")].map((cell) => cell.textContent ?? "")
const dataRows = () => [...document.querySelectorAll("tbody tr")].filter((row) => row.querySelector("th[scope='row']"))
const rowText = (row: Element) => [...row.querySelectorAll("th, td")].map((cell) => cell.textContent ?? "")
const search = () => screen.getByTestId("location-search").textContent

describe("ShapeEnergies as one table", () => {
    it("is one table in one region, with a visible line saying what it lists and the four columns in order", () => {
        show(SHAPE)
        expect(screen.getAllByRole("table")).toHaveLength(1)
        expect(screen.getByRole("region", { name: "Calculations on this geometry" })).toBeInTheDocument()
        expect(screen.getByText(/Every calculation run on this geometry and the energy each gave, grouped by level of theory/)).toBeVisible()
        expect([...document.querySelectorAll("thead th")].map((cell) => cell.textContent)).toEqual(["Kind", "Energy (hartree)", "Calculations", "Review"])
        expect(screen.queryByRole("region", { name: "Energies on this geometry" })).toBeNull()
        expect(screen.queryByRole("region", { name: "Calculations that found this geometry" })).toBeNull()
    })

    it("has one group header per level, program and tool, in the order of the first calculation, each with its count", () => {
        show(SHAPE)
        const headers = groupHeaders()
        expect(headers).toHaveLength(2)
        expect(headers[0]).toContain("b3lyp/def2tzvp")
        expect(headers[0]).toContain("Gaussian 16")
        expect(headers[0]).toContain("2 calculations")
        expect(headers[1]).toContain("b3lyp/cc-pvtz")
        expect(headers[1]).toContain("ORCA 6.0.0")
        expect(headers[1]).toContain("3 calculations")
    })

    it("names the workflow tool in the group header and keeps a tool's calculations apart", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("c1", -40.1), energy("c2", -40.1, { workflowTool: "ARC 1.0" })] }])
        const headers = groupHeaders()
        expect(headers).toHaveLength(2)
        expect(headers[0]).not.toContain("run by")
        expect(headers[1]).toContain("run by ARC 1.0")
    })

    it("lists an optimisation once, even when it is found by the observation and has an energy", () => {
        show(SHAPE)
        expect(screen.getAllByRole("link", { name: "Calculation 1" })).toHaveLength(1)
        expect(screen.getAllByRole("link", { name: "Calculation 1" })[0]).toHaveAttribute("href", "/calculations/c_opt")
        const total = screen.getAllByRole("link", { name: /^Calculation \d+$/ })
        expect(total).toHaveLength(5)
    })

    it("lets identical calculations share one row that keeps every link", () => {
        show(SHAPE)
        const shared = dataRows().find((row) => rowText(row).some((text) => text === "Calculations 3, 4"))
        expect(shared).toBeDefined()
        expect(within(shared as HTMLElement).getByRole("link", { name: "Calculation 3" })).toHaveAttribute("href", "/calculations/c_sp1")
        expect(within(shared as HTMLElement).getByRole("link", { name: "Calculation 4" })).toHaveAttribute("href", "/calculations/c_sp2")
        expect(dataRows()).toHaveLength(4)
    })

    it("keeps apart rows that differ in value, kind of energy or review", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -40.1), energy("c2", -40.2), energy("c3", -40.1, { energyKind: "correction" }), energy("c4", -40.1, { review: "approved" }),
        ] }])
        expect(dataRows()).toHaveLength(4)
        expect(document.body.textContent).toContain("correction")
    })

    it("says a frequency gave no energy, and says why an energy is missing", () => {
        show([{ observationRef: "co_1", foundBy: [calculation("c_f", { type: "freq" })], energies: [energy("c_sp", null)] }])
        const [freq, sp] = dataRows().map(rowText)
        expect(freq[0]).toBe("Frequency")
        expect(freq[1]).toBe("No energy")
        expect(sp[1]).toBe("Energy not recorded")
        cleanup()
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("c_sp", null)] }], { singlePoints: failed })
        expect(dataRows().map(rowText)[0][1]).toBe("Could not be read")
    })

    it("names the unusual kind of energy next to the kind", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("c1", -40.1, { energyKind: "correction" })] }])
        expect(rowText(dataRows()[0])[0]).toBe("Single-point energy (correction)")
    })

    it("prints one number of decimals for every row of a kind in a group once two of them would read alike", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -39.858747308), energy("c2", -39.8587473054), energy("c3", -38.5),
        ] }])
        const values = dataRows().map((row) => rowText(row)[1])
        expect(values).toEqual(["−39.858747308", "−39.858747305", "−38.500000000"])
    })

    it("shows the spread in the header of its group, and none where two programs gave one value each", () => {
        show(SHAPE)
        const [first, second] = groupHeaders()
        expect(first).not.toContain("spread")
        expect(second).toMatch(/spread of single-point energies: 262\.\d\d kJ\/mol across 3/)
        cleanup()
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("c1", -40.1), energy("c2", -40.9, { program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" })] }])
        expect(groupHeaders().join(" ")).not.toContain("spread")
    })
})

describe("ShapeEnergies filters", () => {
    it("offers Kind, Level of theory, Program and Review status", () => {
        show(SHAPE)
        for (const name of ["Kind", "Level of theory", "Program", "Review status"]) expect(screen.getByRole("button", { name })).toBeInTheDocument()
    })

    it("narrows the rows, writes the URL and drops a group with nothing left", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(screen.getByRole("button", { name: "Kind" }))
        const panel = screen.getByRole("group", { name: "Kind filter" })
        expect(within(panel).getByRole("checkbox", { name: /Optimisation \(1\)/ })).toBeInTheDocument()
        await user.click(within(panel).getByRole("checkbox", { name: /Single-point energy \(3\)/ }))
        expect(search()).toBe("?shape.kind=sp")
        expect(groupHeaders()).toHaveLength(1)
        expect(groupHeaders()[0]).toContain("ORCA 6.0.0")
        expect(dataRows()).toHaveLength(2)
        expect(screen.getByText("Showing 3 of 5 calculations")).toBeInTheDocument()
        expect(screen.getByRole("button", { name: "Remove filter Kind: Single-point energy" })).toBeInTheDocument()
    })

    it("keeps the numbers the same under a filter", async () => {
        show(SHAPE, { start: "/?shape.kind=sp" })
        expect(screen.getAllByRole("link", { name: /^Calculation \d+$/ }).map((link) => link.textContent)).toEqual(["3", "4", "5"])
    })

    it("combines facets with and, and the values of one facet with or", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(screen.getByRole("button", { name: "Kind" }))
        await user.click(screen.getByRole("checkbox", { name: /Single-point energy/ }))
        await user.click(screen.getByRole("checkbox", { name: /Optimisation/ }))
        expect(search()).toBe("?shape.kind=sp&shape.kind=opt")
        expect(dataRows()).toHaveLength(3)
        await user.click(screen.getByRole("button", { name: "Program" }))
        await user.click(screen.getByRole("checkbox", { name: /^Gaussian/ }))
        expect(search()).toBe("?shape.kind=sp&shape.kind=opt&shape.program=Gaussian")
        expect(dataRows()).toHaveLength(1)
        expect(rowText(dataRows()[0])[0]).toBe("Optimisation")
    })

    it("renders a link's filters on first paint and clears them all", async () => {
        const user = userEvent.setup()
        show(SHAPE, { start: "/?conformer=cg_1&shape.level=lot_b" })
        expect(groupHeaders()).toHaveLength(1)
        expect(dataRows()).toHaveLength(2)
        await user.click(screen.getByRole("button", { name: "Clear all" }))
        expect(search()).toBe("?conformer=cg_1")
        expect(groupHeaders()).toHaveLength(2)
        expect(dataRows()).toHaveLength(4)
    })

    it("says so, with the chips, when nothing matches", async () => {
        const user = userEvent.setup()
        show(SHAPE, { start: "/?shape.status=approved" })
        const table = screen.getByRole("table")
        expect(within(table).getByText("No calculation matches these filters.")).toBeInTheDocument()
        expect(groupHeaders()).toHaveLength(0)
        expect(within(table).getAllByRole("button", { name: "Clear all" })).toHaveLength(1)
        expect(screen.getAllByRole("button", { name: "Clear all" })).toHaveLength(1)
        await user.click(screen.getByRole("button", { name: "Clear all" }))
        expect(dataRows()).toHaveLength(4)
    })

    it("keeps the words of a ticked level when the next shape does not have it", () => {
        const only: ShapeRow[] = [{ observationRef: "co_2", foundBy: [], energies: [energy("c_other", -40.1)] }]
        const view = (rows: ShapeRow[]) => (
            <MemoryRouter initialEntries={["/?shape.level=lot_b"]}>
                <ShapeEnergies rows={rows} singlePoints={ready} optimisations={ready} />
            </MemoryRouter>
        )
        const { rerender } = render(view(SHAPE))
        expect(screen.getByRole("button", { name: "Remove filter Level of theory: b3lyp/cc-pvtz" })).toBeInTheDocument()
        rerender(view(only))
        expect(screen.getByText("No calculation matches these filters.")).toBeInTheDocument()
        expect(screen.getByRole("button", { name: "Remove filter Level of theory: b3lyp/cc-pvtz" })).toBeInTheDocument()
    })

    it("names a ticked level from the page's other shapes on a fresh load, and never prints its ref", () => {
        const only: ShapeRow[] = [{ observationRef: "co_2", foundBy: [], energies: [energy("c_other", -40.1)] }]
        const render_ = (others: ShapeRow[] | undefined) => render(
            <MemoryRouter initialEntries={["/?shape.level=lot_b&shape.status=under_review"]}>
                <ShapeEnergies rows={only} otherRows={others} singlePoints={ready} optimisations={ready} />
            </MemoryRouter>,
        )
        render_(SHAPE)
        expect(screen.getByRole("button", { name: "Remove filter Level of theory: b3lyp/cc-pvtz" })).toBeInTheDocument()
        cleanup()
        render_(undefined)
        expect(screen.getByRole("button", { name: "Remove filter Level of theory: a level not on this shape" })).toBeInTheDocument()
        expect(screen.queryByText(/lot_b/)).toBeNull()
        expect(screen.getByRole("button", { name: /^Remove filter Review status: (?!under_review)/ })).toBeInTheDocument()
    })

    it("keeps a panel open on a click elsewhere and closes it on Escape, with focus back on its button", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        const button = screen.getByRole("button", { name: "Kind" })
        await user.click(button)
        expect(button).toHaveAttribute("aria-expanded", "true")
        await user.click(document.body)
        expect(button).toHaveAttribute("aria-expanded", "true")
        expect(screen.getByRole("group", { name: "Kind filter" })).toBeInTheDocument()
        await user.click(screen.getByRole("checkbox", { name: /Frequency/ }))
        await user.keyboard("{Escape}")
        expect(button).toHaveAttribute("aria-expanded", "false")
        expect(button).toHaveFocus()
    })
})
