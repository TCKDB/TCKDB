import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import axe from "axe-core"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import type { LevelOfTheory } from "../api/scientificSchemas"
import type { ShapeCalculation, ShapeEnergy, ShapeRow } from "../domain/conformerGallery"
import { groupSpreads, shapeItems } from "../domain/shapeTable"
import { spreadText } from "../domain/conformerGallery"
import type { SinglePointsState } from "../hooks/useSpeciesSinglePoints"
import { LocationProbe } from "../test/LocationProbe"
import { ShapeEnergies } from "./ShapeEnergies"
import { forgetCheckedLinks } from "./table/useTableUrlState"

afterEach(() => {
    cleanup()
    delete (window as { matchMedia?: unknown }).matchMedia
})

const level = (ref: string, basis = "def2tzvp"): LevelOfTheory => ({ method: "b3lyp", basis, level_of_theory_ref: ref }) as LevelOfTheory
const ready = { status: "ready", records: [], capped: false } as unknown as SinglePointsState
const failed = { status: "failed" } as unknown as SinglePointsState

function calculation(ref: string, extra: Partial<ShapeCalculation> = {}): ShapeCalculation {
    return { ref, type: "opt", levelRef: "lot_a", levelLabel: "b3lyp/def2tzvp", level: level("lot_a"), program: "Gaussian 16", programName: "Gaussian", programVersion: "16", workflowTool: null, review: "not_reviewed", createdAt: null, ...extra }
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

function show(rows: ShapeRow[], { start = "/", singlePoints = ready, optimisations = ready, otherRows }: { start?: string; singlePoints?: SinglePointsState; optimisations?: SinglePointsState; otherRows?: ShapeRow[] } = {}) {
    return render(
        <MemoryRouter initialEntries={[start]}>
            <ShapeEnergies rows={rows} otherRows={otherRows} singlePoints={singlePoints} optimisations={optimisations} />
            <LocationProbe />
        </MemoryRouter>,
    )
}

const groupHeaders = () => [...document.querySelectorAll("th[scope='rowgroup']")].map((cell) => cell.textContent ?? "")
const LIST_QUERY = "(max-width: 40rem)"
function matchWidth(narrow: boolean) {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
        matches: narrow && query === LIST_QUERY, media: query, addEventListener: () => {}, removeEventListener: () => {},
        addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false, onchange: null,
    })) as unknown as typeof window.matchMedia
}
const dataRows = () => [...document.querySelectorAll("tbody tr")].filter((row) => row.querySelector("th[scope='row']"))
const rowText = (row: Element) => [...row.querySelectorAll("th, td")].map((cell) => cell.textContent ?? "")
const search = () => screen.getByTestId("location-search").textContent

/** A filter button of the toolbar; a sort button of a header may share its name. */
const facetButton = (name: string | RegExp) => within(document.querySelector(".record-table-toolbar") as HTMLElement).getByRole("button", { name })
const methodButton = (name: RegExp) => screen.getByRole("button", { name })

describe("ShapeEnergies as one record table", () => {
    it("is one record table in one region, with a visible line saying what it lists and the six columns in order", () => {
        show(SHAPE)
        expect(screen.getAllByRole("table")).toHaveLength(1)
        expect(document.querySelectorAll("table.record-table")).toHaveLength(1)
        expect(screen.getByRole("region", { name: "Calculations on this geometry" })).toBeInTheDocument()
        expect(screen.getByText(/Every calculation run on this geometry and the energy each gave/)).toBeVisible()
        expect([...document.querySelectorAll("thead th")].map((cell) => cell.textContent)).toEqual(["Kind", "Energy (hartree)", "Method", "Tool", "Calculations", "Review"])
        expect(screen.queryByRole("region", { name: "Energies on this geometry" })).toBeNull()
    })

    it("shows the level and the program in the method cell, and the workflow tool in its own column", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("c1", -40.1, { workflowTool: "ARC 1.1.0" }), energy("c2", -40.2)] }])
        const [first, second] = dataRows().map(rowText)
        expect(first[2]).toContain("b3lyp/def2tzvp")
        expect(first[2]).toContain("Gaussian 16")
        expect(first[2]).not.toContain("ARC")
        expect(first[3]).toBe("ARC 1.1.0")
        expect(second[3]).toContain("Not recorded")
        expect(document.body.textContent).not.toMatch(/run by|\(opt\)|\(sp\)|\(single-point/)
    })

    it("opens the details of a calculation from its method cell, with the deposited spelling and no fitting program", async () => {
        const user = userEvent.setup()
        const named = { method: "wb97x-d3", basis: "def2tzvp", level_of_theory_ref: "lot_p", method_name: "ωB97X-D3", basis_name: "def2-TZVP" } as unknown as LevelOfTheory
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("n1", -40.1, { levelRef: "lot_p", level: named })] }])
        const button = methodButton(/^Method of Single-point energy:/)
        expect(button).toHaveTextContent("ωB97X-D3/def2-TZVP")
        await user.click(button)
        const details = screen.getByRole("group", { name: "Method of Single-point energy" })
        expect(details).toHaveTextContent("deposited as wb97x-d3/def2tzvp")
        expect(details).toHaveTextContent("Gaussian 16")
        expect(details).not.toHaveTextContent(/Fitting program|Workflow tool/)
    })

    it("gives each row the id calc-<ref>, so an anchor lands on it and none clashes with a number's", () => {
        show(SHAPE)
        const ids = [...document.querySelectorAll("tbody tr[id]")].map((row) => row.id)
        expect(ids).toEqual(["calc-c_opt", "calc-c_freq", "calc-c_sp3"])
        expect(new Set(ids).size).toBe(ids.length)
        expect(document.querySelectorAll("[id]").length).toBe(new Set([...document.querySelectorAll("[id]")].map((node) => node.id)).size)
    })

    it("opens a linked calculation's details, so a #calc-<ref> link lands on its row", async () => {
        show(SHAPE, { start: "/#calc-c_freq" })
        const row = document.getElementById("calc-c_freq")
        expect(row).not.toBeNull()
        expect(await screen.findByRole("group", { name: /^Method of / })).toBeVisible()
        expect(screen.getAllByRole("group", { name: /^Method of / })).toHaveLength(1)
        expect(row?.nextElementSibling?.querySelector("[role='group']")).not.toBeNull()
    })

    it("opens ungrouped, with no group header and no range row", () => {
        show(SHAPE)
        expect(groupHeaders()).toEqual([])
        expect(screen.queryByText("Range in this group")).toBeNull()
    })

    it("lists an optimisation once, even when it is found by the observation and has an energy", () => {
        show(SHAPE)
        const links = screen.getAllByRole("link", { name: /^View calculation: optimisation/ })
        expect(links).toHaveLength(1)
        expect(links[0]).toHaveAttribute("href", "/calculations/c_opt")
        expect(links[0]).toHaveTextContent(/^View$/)
        expect(links[0]).toHaveAccessibleName("View calculation: optimisation, b3lyp/def2tzvp, Gaussian 16, −40.500000 hartree")
    })

    it("lets identical calculations share one row that lists each calculation's own link when it is opened", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        const shared = dataRows().find((row) => within(row as HTMLElement).queryByRole("button", { name: "2 identical calculations" }))
        expect(shared).toBeDefined()
        const toggle = within(shared as HTMLElement).getByRole("button", { name: "2 identical calculations" })
        expect(toggle).toHaveAttribute("aria-expanded", "false")
        expect(within(shared as HTMLElement).queryByRole("link")).toBeNull()
        expect(dataRows()).toHaveLength(4)
        await user.click(toggle)
        expect(toggle).toHaveAttribute("aria-expanded", "true")
        const links = screen.getAllByRole("link", { name: /^View calculation: single-point energy, b3lyp\/cc-pvtz, ORCA 6\.0\.0, −40\.900000/ })
        expect(links.map((link) => link.getAttribute("href"))).toEqual(["/calculations/c_sp1", "/calculations/c_sp2"])
        expect(links.map((link) => link.getAttribute("aria-label"))).toEqual([
            "View calculation: single-point energy, b3lyp/cc-pvtz, ORCA 6.0.0, −40.900000 hartree, 1 of 2",
            "View calculation: single-point energy, b3lyp/cc-pvtz, ORCA 6.0.0, −40.900000 hartree, 2 of 2",
        ])
        await user.click(toggle)
        expect(toggle).toHaveAttribute("aria-expanded", "false")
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

    it("prints one number of decimals for every energy of a kind once two of them would read alike", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -39.858747308), energy("c2", -39.8587473054), energy("c3", -38.5),
        ] }])
        const values = dataRows().map((row) => rowText(row)[1].replace(/\s/g, ""))
        expect(values).toEqual(["−39.858747308", "−39.858747305", "−38.500000000"])
    })

    it("sorts by the energy, with a note that the sort is the reader's", async () => {
        const user = userEvent.setup()
        show(SHAPE, { start: "/?shape.kind=sp" })
        await user.click(within(screen.getByRole("columnheader", { name: /Energy/ })).getByRole("button"))
        expect(screen.getByText(/Sorted by you: Energy/)).toBeVisible()
        expect(search()).toContain("shape.sort=")
    })
})

describe("ShapeEnergies names", () => {
    it("tells calculations of one kind apart by their place in the kind, for a screen reader in the table and in words in the list", () => {
        show([{ observationRef: "co_1", foundBy: [calculation("c_o1"), calculation("c_o2", { levelRef: "lot_b", level: level("lot_b", "cc-pvtz") })], energies: [] }])
        const heads = [...document.querySelectorAll("tbody th[scope='row']")]
        expect(heads.map((head) => head.textContent)).toEqual(["Optimisation 1", "Optimisation 2"])
        expect(heads.every((head) => head.querySelector(".record-table-visually-hidden"))).toBe(true)
        cleanup()
        matchWidth(true)
        show([{ observationRef: "co_1", foundBy: [calculation("c_o1"), calculation("c_o2", { levelRef: "lot_b", level: level("lot_b", "cc-pvtz") })], energies: [] }])
        expect(screen.getAllByRole("heading", { level: 3 }).map((heading) => heading.textContent)).toEqual(["Optimisation 1", "Optimisation 2"])
    })
})

describe("ShapeEnergies grouped by level", () => {
    it("has one group per level, program and workflow tool, in the order of the first calculation, each with its count", () => {
        show(SHAPE, { start: "/?shape.group=level" })
        const headers = groupHeaders()
        expect(headers).toHaveLength(2)
        expect(headers[0]).toContain("b3lyp/def2tzvp")
        expect(headers[0]).toContain("Gaussian 16")
        expect(headers[0]).toContain("2 calculations")
        expect(headers[1]).toContain("b3lyp/cc-pvtz")
        expect(headers[1]).toContain("ORCA 6")
        expect(headers[1]).toContain("3 calculations")
    })

    it("names the program in a group header as the method cells of the group's rows name it", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("c1", -40.1, { program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" })] }], { start: "/?shape.group=level" })
        const program = document.querySelector("tbody .method-cell-programs")?.textContent
        expect(program).toBe("ORCA 6")
        expect(groupHeaders()[0]).toContain(String(program))
        expect(groupHeaders()[0]).not.toContain("6.0.0")
    })

    it("names the workflow tool in the group header and keeps a tool's calculations apart", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("c1", -40.1), energy("c2", -40.1, { workflowTool: "ARC 1.0" })] }], { start: "/?shape.group=level" })
        const headers = groupHeaders()
        expect(headers).toHaveLength(2)
        expect(headers[0]).not.toContain("ARC")
        expect(headers[1]).toContain("ARC 1.0")
    })

    it("never puts two programs of one level in one group", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -40.1), energy("c2", -40.0, { program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" }),
        ] }], { start: "/?shape.group=level" })
        expect(groupHeaders()).toHaveLength(2)
    })

    it("states the spread in the group header, equal to the spread of the same calculations", () => {
        show(SHAPE, { start: "/?shape.group=level" })
        const [first, second] = groupHeaders()
        expect(first).not.toContain("spread")
        const orca = shapeItems(SHAPE).filter((item) => item.programName === "ORCA")
        const lines = groupSpreads(orca)
        expect(lines).toHaveLength(1)
        expect(second).toContain(`spread of single-point energies: ${spreadText(lines[0].kjMol)} kJ/mol across 3`)
        expect(second).toMatch(/262\.\d\d kJ\/mol/)
    })

    it("states no spread where two programs gave one value each, and no range row anywhere", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("c1", -40.1), energy("c2", -40.9, { program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" })] }], { start: "/?shape.group=level" })
        expect(groupHeaders().join(" ")).not.toContain("spread")
        cleanup()
        show(SHAPE, { start: "/?shape.group=level" })
        expect(screen.queryByText("Range in this group")).toBeNull()
    })

    it("takes the spread of what the filters leave", () => {
        show(SHAPE, { start: "/?shape.group=level&shape.program=ORCA" })
        expect(groupHeaders()).toHaveLength(1)
        expect(groupHeaders()[0]).toMatch(/spread of single-point energies: 262\.\d\d kJ\/mol across 3/)
    })

    it("offers the grouping in the toolbar", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.selectOptions(screen.getByRole("combobox", { name: /Group by/ }), "level")
        expect(search()).toBe("?shape.group=level")
        expect(groupHeaders()).toHaveLength(2)
    })

    it("tells a group of the same level and program apart from another by the words of the level", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -40.1, { levelRef: "lot_a1", level: { method: "b3lyp", basis: "def2tzvp", level_of_theory_ref: "lot_a1", solvent: "water" } as unknown as LevelOfTheory }),
            energy("c2", -40.2),
        ] }], { start: "/?shape.group=level" })
        const headers = groupHeaders()
        expect(headers).toHaveLength(2)
        expect(headers.join("|")).toContain("water")
    })
})

describe("ShapeEnergies filters", () => {
    it("offers Kind, Level of theory, Electronic structure program and Review status as buttons, and Program version under More filters", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        for (const name of ["Kind", "Level of theory", "Electronic structure program", "Review status", "More filters"]) expect(facetButton(name)).toBeInTheDocument()
        expect(screen.queryByRole("button", { name: /Program version/ })).toBeNull()
        await user.click(screen.getByRole("button", { name: "More filters" }))
        const panel = screen.getByRole("group", { name: "Program version filter" })
        expect(within(panel).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)).toEqual(["Gaussian 16 (2)", "ORCA 6 (3)"])
        await user.click(within(screen.getByRole("group", { name: "More filters" })).getByRole("button", { name: "Done with more filters" }))
        expect(screen.queryByRole("group", { name: "More filters" })).toBeNull()
    })

    it("ticks a program, then leaves only its versions, and counts a ticked version in More filters", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(facetButton("Electronic structure program"))
        await user.click(screen.getByRole("checkbox", { name: /^ORCA/ }))
        await user.click(screen.getByRole("button", { name: "More filters" }))
        const panel = screen.getByRole("group", { name: "Program version filter" })
        expect(within(panel).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)).toEqual(["ORCA 6 (3)"])
        await user.click(within(panel).getByRole("checkbox", { name: /^ORCA 6/ }))
        expect(search()).toBe("?shape.program=ORCA&shape.version=ORCA+6")
        expect(screen.getByRole("button", { name: /^More filters/ })).toHaveTextContent("More filters (1)")
        expect(screen.getByRole("button", { name: "Remove filter Program version: ORCA 6" })).toBeInTheDocument()
        expect(dataRows()).toHaveLength(2)
    })

    it("rewrites an older link's bare version to the tokens of every program at that version, and keeps the rows", () => {
        show(SHAPE, { start: "/?conformer=cg_1&shape.version=16" })
        expect(search()).toBe("?conformer=cg_1&shape.version=Gaussian+16")
        expect(dataRows()).toHaveLength(2)
        expect(screen.getByRole("button", { name: "Remove filter Program version: Gaussian 16" })).toBeInTheDocument()
        cleanup()
        forgetCheckedLinks()
        show(SHAPE, { start: "/?shape.version=6.0.0" })
        expect(search()).toBe("?shape.version=ORCA+6")
        expect(dataRows()).toHaveLength(2)
    })

    it("leaves a version no calculation has as a chip, and drops nothing", () => {
        show(SHAPE, { start: "/?shape.version=9.9" })
        expect(search()).toBe("?shape.version=9.9")
        expect(screen.getByText("No calculation matches these filters.")).toBeInTheDocument()
    })

    it("filters by kind, writes the URL and says how many calculations are left", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(facetButton("Kind"))
        const panel = screen.getByRole("group", { name: "Kind filter" })
        expect(within(panel).getByRole("checkbox", { name: /Optimisation \(1\)/ })).toBeInTheDocument()
        await user.click(within(panel).getByRole("checkbox", { name: /Single-point energy \(3\)/ }))
        expect(search()).toBe("?shape.kind=sp")
        expect(dataRows()).toHaveLength(2)
        expect(screen.getByText("Showing 3 of 5 calculations")).toBeInTheDocument()
        expect(screen.getByRole("button", { name: "Remove filter Kind: Single-point energy" })).toBeInTheDocument()
    })

    it("filters by level, by the catalogue words of the level", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(facetButton("Level of theory"))
        await user.click(screen.getByRole("checkbox", { name: /^b3lyp\/cc-pvtz/ }))
        expect(search()).toBe(`?shape.level=${encodeURIComponent("b3lyp/cc-pvtz")}`)
        expect(dataRows()).toHaveLength(2)
        expect(screen.getByText("Showing 3 of 5 calculations")).toBeInTheDocument()
    })

    it("filters by program", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(facetButton("Electronic structure program"))
        await user.click(screen.getByRole("checkbox", { name: /^Gaussian/ }))
        expect(search()).toBe("?shape.program=Gaussian")
        expect(dataRows()).toHaveLength(2)
    })

    it("keeps row and member order under a filter", async () => {
        const user = userEvent.setup()
        show(SHAPE, { start: "/?shape.kind=sp" })
        await user.click(screen.getByRole("button", { name: "2 identical calculations" }))
        expect(screen.getAllByRole("link", { name: /^View calculation/ }).map((link) => link.getAttribute("href"))).toEqual([
            "/calculations/c_sp1", "/calculations/c_sp2", "/calculations/c_sp3",
        ])
    })

    it("combines facets with and, and the values of one facet with or", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(facetButton("Kind"))
        await user.click(screen.getByRole("checkbox", { name: /Single-point energy/ }))
        await user.click(screen.getByRole("checkbox", { name: /Optimisation/ }))
        expect(search()).toBe("?shape.kind=sp&shape.kind=opt")
        expect(dataRows()).toHaveLength(3)
        await user.click(facetButton("Electronic structure program"))
        await user.click(screen.getByRole("checkbox", { name: /^Gaussian/ }))
        expect(search()).toBe("?shape.kind=sp&shape.kind=opt&shape.program=Gaussian")
        expect(dataRows()).toHaveLength(1)
        expect(rowText(dataRows()[0])[0]).toBe("Optimisation")
    })

    it("renders a link's filters on first paint and clears them all", async () => {
        const user = userEvent.setup()
        show(SHAPE, { start: "/?conformer=cg_1&shape.level=lot_b" })
        expect(dataRows()).toHaveLength(2)
        await user.click(screen.getByRole("button", { name: "Clear all" }))
        expect(search()).toBe("?conformer=cg_1")
        expect(dataRows()).toHaveLength(4)
    })

    it("says so, with the chips, when nothing matches", async () => {
        const user = userEvent.setup()
        show(SHAPE, { start: "/?shape.status=approved" })
        const table = screen.getByRole("table")
        expect(within(table).getByText("No calculation matches these filters.")).toBeInTheDocument()
        expect(within(table).getAllByRole("button", { name: "Clear all" })).toHaveLength(1)
        await user.click(screen.getByRole("button", { name: "Clear all" }))
        expect(dataRows()).toHaveLength(4)
    })

    it("names a ticked level from the page's other shapes, and shows it only while it is ticked", async () => {
        const user = userEvent.setup()
        const only: ShapeRow[] = [{ observationRef: "co_2", foundBy: [], energies: [energy("c_other", -40.1)] }]
        show(only, { otherRows: SHAPE, start: "/?shape.level=lot_b" })
        expect(screen.getByRole("button", { name: "Remove filter Level of theory: b3lyp/cc-pvtz" })).toBeInTheDocument()
        expect(screen.getByText("No calculation matches these filters.")).toBeInTheDocument()
        await user.click(facetButton(/^Level of theory/))
        const boxes = within(screen.getByRole("group", { name: "Level of theory filter" })).getAllByRole("checkbox")
        expect(boxes.map((box) => box.closest("label")?.textContent)).toEqual(["b3lyp/cc-pvtz (none with the other filters)", "b3lyp/def2tzvp (1)"])
        await user.click(boxes[0])
        expect(search()).toBe("")
        await user.keyboard("{Escape}")
        cleanup()
        show(only, { otherRows: SHAPE })
        await user.click(facetButton("Level of theory"))
        expect(within(screen.getByRole("group", { name: "Level of theory filter" })).getAllByRole("checkbox")).toHaveLength(1)
    })

    it("never prints a level ref, and says a ticked level no shape has is not on this shape", () => {
        const only: ShapeRow[] = [{ observationRef: "co_2", foundBy: [], energies: [energy("c_other", -40.1)] }]
        show(only, { start: "/?shape.level=lot_b&shape.status=under_review" })
        expect(screen.getByRole("button", { name: "Remove filter Level of theory: a level not on this shape" })).toBeInTheDocument()
        expect(document.querySelector(".record-table-summary")?.textContent).not.toMatch(/lot_b|under_review/)
        expect(screen.getByRole("button", { name: /^Remove filter Review status: (?!under_review)/ })).toBeInTheDocument()
    })

    it("keeps a panel open on a click elsewhere and closes it on Escape, with focus back on its button", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        const button = facetButton("Kind")
        await user.click(button)
        expect(button).toHaveAttribute("aria-expanded", "true")
        await user.click(document.body)
        expect(button).toHaveAttribute("aria-expanded", "true")
        await user.click(screen.getByRole("checkbox", { name: /Frequency/ }))
        await user.keyboard("{Escape}")
        expect(button).toHaveAttribute("aria-expanded", "false")
        expect(button).toHaveFocus()
    })
})

describe("ShapeEnergies calculation links", () => {
    const names = () => screen.queryAllByRole("link", { name: /^View calculation/ }).map((link) => link.getAttribute("aria-label"))

    it("shows no page-local calculation numbers", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(screen.getByRole("button", { name: "2 identical calculations" }))
        expect(document.body.textContent).not.toMatch(/Calculations? \d/)
        expect([...document.querySelectorAll("a")].map((link) => link.textContent)).not.toContain("1")
    })

    it("keeps keyboard focus and order: Tab to the toggle, Enter opens, Tab reaches each link, Space closes", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        const toggle = screen.getByRole("button", { name: "2 identical calculations" })
        toggle.focus()
        await user.keyboard("{Enter}")
        expect(toggle).toHaveAttribute("aria-expanded", "true")
        const reached: (string | null)[] = []
        for (let index = 0; index < 12 && reached.length < 2; index += 1) {
            await user.tab()
            if (document.activeElement?.getAttribute("aria-label")?.startsWith("View calculation")) reached.push(document.activeElement.getAttribute("href"))
        }
        expect(reached).toEqual(["/calculations/c_sp1", "/calculations/c_sp2"])
        toggle.focus()
        await user.keyboard(" ")
        expect(toggle).toHaveAttribute("aria-expanded", "false")
    })

    it("shows each member's deposit date only when the dates differ, never as a raw timestamp", async () => {
        const user = userEvent.setup()
        const rows = (first: string | null, second: string | null): ShapeRow[] => [{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -40.1, { createdAt: first }), energy("c2", -40.1, { createdAt: second }),
        ] }]
        const dates = () => [...document.querySelectorAll(".shape-calc-date")].map((item) => item.textContent)
        show(rows("2026-11-09T18:33:55.037105", "2026-11-10T08:10:12.307425"))
        await user.click(screen.getByRole("button", { name: "2 identical calculations" }))
        expect(dates()).toEqual(["2026-11-09", "2026-11-10"])
        expect(document.body.textContent).not.toMatch(/T18|037105/)
        cleanup()
        show(rows("2026-11-09T18:33:55.037105", "2026-11-09T23:10:12.307425"))
        await user.click(screen.getByRole("button", { name: "2 identical calculations" }))
        expect(dates()).toEqual([])
        cleanup()
        show(rows("2026-11-09T18:33:55", null))
        await user.click(screen.getByRole("button", { name: "2 identical calculations" }))
        expect(dates()).toEqual(["2026-11-09", "date not recorded"])
    })

    it("gives every link its own accessible name, adding the tool, review or place only where nothing else tells two apart", async () => {
        const user = userEvent.setup()
        show([{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -40.1), energy("c2", -40.1, { workflowTool: "ARC 1.0" }),
            energy("c3", -40.2), energy("c4", -40.2, { review: "approved" }),
        ] }])
        for (const toggle of screen.queryAllByRole("button", { name: /identical calculations/ })) await user.click(toggle)
        const all = names()
        expect(all).toHaveLength(4)
        expect(new Set(all).size).toBe(4)
        expect(all.some((name) => name?.includes("run by ARC 1.0"))).toBe(true)
        expect(all.some((name) => /approved/i.test(name ?? ""))).toBe(true)
        expect(all.join(" ")).not.toMatch(/\bc\d\b/)
    })

    it("makes names unique for two levels that read alike", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -40.1),
            energy("c2", -40.1, { levelRef: "lot_z", level: { method: "b3lyp", basis: "def2tzvp", level_of_theory_ref: "lot_z" } as LevelOfTheory }),
        ] }])
        const all = names()
        expect(all).toHaveLength(2)
        expect(new Set(all).size).toBe(2)
    })

    it("keeps an expanded row open only while it stays shown", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(screen.getByRole("button", { name: "2 identical calculations" }))
        await user.click(facetButton("Kind"))
        await user.click(within(screen.getByRole("group", { name: "Kind filter" })).getByRole("checkbox", { name: /Optimisation/ }))
        expect(screen.queryByRole("button", { name: "2 identical calculations" })).toBeNull()
        expect(search()).toBe("?shape.kind=opt")
    })
})

describe("ShapeEnergies names levels the way the entry tables do", () => {
    const named = (ref: string, method: string, basis: string, extra: Record<string, unknown> = {}): LevelOfTheory =>
        ({ method, basis, level_of_theory_ref: ref, method_name: "ωB97X-D3", basis_name: "def2-TZVP", ...extra }) as LevelOfTheory
    const CATALOGUE: ShapeRow[] = [{
        observationRef: "co_1",
        foundBy: [],
        energies: [
            energy("n1", -40.1, { levelRef: "lot_p", levelLabel: "wb97x-d3/def2tzvp", level: named("lot_p", "wb97x-d3", "def2tzvp") }),
            energy("n2", -40.2, { levelRef: "lot_q", levelLabel: "wB97X-D3/def2-TZVP", level: named("lot_q", "wB97X-D3", "def2-TZVP") }),
        ],
    }]

    it("prints the catalogue spelling in each method cell and the deposited spelling in its details", async () => {
        const user = userEvent.setup()
        show(CATALOGUE)
        const labels = [...document.querySelectorAll(".method-cell-levels")]
        expect(labels).toHaveLength(2)
        for (const label of labels) expect(label.textContent).toMatch(/^ωB97X-D3\/def2-TZVP/)
        await user.click(screen.getAllByRole("button", { name: /^Method of/ })[0])
        expect(screen.getByRole("group", { name: /^Method of/ })).toHaveTextContent("deposited as wb97x-d3/def2tzvp")
    })

    it("says nothing of a deposited spelling for a level the catalogue spells as stored", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(screen.getAllByRole("button", { name: /^Method of/ })[0])
        expect(document.body.textContent).not.toContain("deposited as")
    })

    it("lists the two spellings as one Level of theory option and shows both calculations when it is ticked", async () => {
        const user = userEvent.setup()
        show(CATALOGUE)
        await user.click(facetButton("Level of theory"))
        const boxes = within(screen.getByRole("group", { name: "Level of theory filter" })).getAllByRole("checkbox")
        expect(boxes).toHaveLength(1)
        expect(boxes[0]).toHaveAccessibleName(/ωB97X-D3\/def2-TZVP/)
        await user.click(boxes[0])
        expect(dataRows()).toHaveLength(2)
    })

    it("rewrites an older link that names a level by its ref to the token the filter lists, and filters as before", () => {
        show(SHAPE, { start: "/?conformer=cg_1&shape.level=lot_b" })
        expect(search()).not.toContain("lot_b")
        expect(search()).toContain(`shape.level=${encodeURIComponent("b3lyp/cc-pvtz")}`)
        expect(dataRows()).toHaveLength(2)
    })

    it("names a calculation link by the catalogue spelling", () => {
        show(CATALOGUE)
        expect(screen.getByRole("link", { name: /^View calculation: single-point energy, ωB97X-D3\/def2-TZVP, Gaussian 16, −40\.100000 hartree/ })).toHaveAttribute("href", "/calculations/n1")
        const all = screen.getAllByRole("link", { name: /^View calculation/ }).map((link) => link.getAttribute("aria-label"))
        expect(new Set(all).size).toBe(2)
    })

    it("has no axe violation with the Level of theory filter open", async () => {
        const user = userEvent.setup()
        show(CATALOGUE)
        await user.click(facetButton("Level of theory"))
        const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false }, region: { enabled: false }, "label-content-name-mismatch": { enabled: true } } })
        expect(result.violations.map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.html).join(" | ")}`)).toEqual([])
    })

    it("has no axe violation grouped by level with a method's details open", async () => {
        const user = userEvent.setup()
        show(SHAPE, { start: "/?shape.group=level" })
        await user.click(screen.getAllByRole("button", { name: /^Method of/ })[0])
        const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false }, region: { enabled: false } } })
        expect(result.violations.map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.html).join(" | ")}`)).toEqual([])
    })
})

describe("ShapeEnergies on a phone", () => {
    it("is a list of calculations with the method line on each, and no table", () => {
        matchWidth(true)
        show(SHAPE)
        expect(screen.queryByRole("table")).toBeNull()
        const articles = document.querySelectorAll(".record-list-item")
        expect(articles.length).toBe(4)
        const methods = [...document.querySelectorAll(".record-list-method")].map((node) => node.textContent)
        expect(methods[0]).toContain("b3lyp/def2tzvp")
        expect(methods[0]).toContain("Gaussian 16")
        expect(methods.at(-1)).toContain("ORCA 6")
        expect(document.querySelectorAll(".table-scroll")).toHaveLength(0)
    })

    it("lists each calculation's link behind More, and groups by level with the spread in the group heading", async () => {
        matchWidth(true)
        show(SHAPE, { start: "/?shape.group=level" })
        expect(document.body.textContent).toMatch(/spread of single-point energies: 262\.\d\d kJ\/mol across 3/)
    })
})
