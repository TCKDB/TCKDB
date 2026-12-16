import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import axe from "axe-core"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../api/scientificSchemas"
import type { ShapeCalculation, ShapeEnergy, ShapeRow } from "../domain/conformerGallery"
import type { SinglePointsState } from "../hooks/useSpeciesSinglePoints"
import { LocationProbe } from "../test/LocationProbe"
import { ShapeEnergies } from "./ShapeEnergies"
import { forgetCheckedLinks } from "./table/useTableUrlState"

afterEach(cleanup)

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
        const links = screen.getAllByRole("link", { name: /^View calculation: optimisation/ })
        expect(links).toHaveLength(1)
        expect(links[0]).toHaveAttribute("href", "/calculations/c_opt")
        expect(links[0]).toHaveTextContent(/^View$/)
        expect(links[0]).toHaveAccessibleName("View calculation: optimisation, b3lyp/def2tzvp, Gaussian 16, −40.500000 hartree")
    })

    it("lets identical calculations share one row that holds every link behind one toggle", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        const shared = dataRows().find((row) => within(row as HTMLElement).queryByRole("button", { name: "2 identical calculations" }))
        expect(shared).toBeDefined()
        const toggle = within(shared as HTMLElement).getByRole("button", { name: "2 identical calculations" })
        expect(toggle).toHaveClass("record-table-same-toggle")
        expect(toggle).toHaveAttribute("aria-expanded", "false")
        expect(toggle).not.toHaveAttribute("aria-controls")
        const cell = (shared as HTMLElement).querySelectorAll("td")[1] as HTMLElement
        expect(within(cell).queryByRole("link")).toBeNull()
        expect(dataRows()).toHaveLength(4)
        await user.click(toggle)
        expect(toggle).toHaveAttribute("aria-expanded", "true")
        const list = document.getElementById(toggle.getAttribute("aria-controls") as string) as HTMLElement
        const links = within(list).getAllByRole("link")
        expect(links.map((link) => link.getAttribute("href"))).toEqual(["/calculations/c_sp1", "/calculations/c_sp2"])
        expect(links.map((link) => link.textContent)).toEqual(["View", "View"])
        expect(links.map((link) => link.getAttribute("aria-label"))).toEqual([
            "View calculation: single-point energy, b3lyp/cc-pvtz, ORCA 6.0.0, −40.900000 hartree, 1 of 2",
            "View calculation: single-point energy, b3lyp/cc-pvtz, ORCA 6.0.0, −40.900000 hartree, 2 of 2",
        ])
        await user.click(toggle)
        expect(toggle).toHaveAttribute("aria-expanded", "false")
        expect(within(cell).queryByRole("link")).toBeNull()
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
    it("offers Kind, Level of theory, Electronic structure program and Review status as buttons, and Program version under More filters", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        for (const name of ["Kind", "Level of theory", "Electronic structure program", "Review status", "More filters"]) expect(screen.getByRole("button", { name })).toBeInTheDocument()
        expect(screen.queryByRole("button", { name: /Program version/ })).toBeNull()
        expect(screen.queryByRole("button", { name: "Program" })).toBeNull()
        await user.click(screen.getByRole("button", { name: "More filters" }))
        const panel = screen.getByRole("group", { name: "Program version filter" })
        expect(within(panel).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)).toEqual(["Gaussian 16 (2)", "ORCA 6 (3)"])
        await user.click(within(screen.getByRole("group", { name: "More filters" })).getByRole("button", { name: "Done with more filters" }))
        expect(screen.queryByRole("group", { name: "More filters" })).toBeNull()
    })

    it("ticks a program, then leaves only its versions, and counts a ticked version in More filters", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(screen.getByRole("button", { name: "Electronic structure program" }))
        await user.click(screen.getByRole("checkbox", { name: /^ORCA/ }))
        await user.click(screen.getByRole("button", { name: "More filters" }))
        const panel = screen.getByRole("group", { name: "Program version filter" })
        expect(within(panel).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)).toEqual(["ORCA 6 (3)"])
        await user.click(within(panel).getByRole("checkbox", { name: /^ORCA 6/ }))
        expect(search()).toBe("?shape.program=ORCA&shape.version=ORCA+6")
        expect(screen.getByRole("button", { name: /^More filters/ })).toHaveTextContent("More filters (1)")
        expect(screen.getByRole("button", { name: "Remove filter Program version: ORCA 6" })).toBeInTheDocument()
        expect(screen.getByRole("button", { name: "Remove filter Electronic structure program: ORCA" })).toBeInTheDocument()
        expect(dataRows()).toHaveLength(2)
    })

    it("rewrites an older link's bare version to the tokens of every program at that version, and keeps the rows", () => {
        show(SHAPE, { start: "/?conformer=cg_1&shape.version=16" })
        expect(search()).toBe("?conformer=cg_1&shape.version=Gaussian+16")
        expect(dataRows()).toHaveLength(2)
        expect(groupHeaders()).toHaveLength(1)
        expect(groupHeaders()[0]).toContain("Gaussian 16")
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
        await user.click(screen.getByRole("button", { name: "Kind" }))
        await user.click(screen.getByRole("checkbox", { name: /Single-point energy/ }))
        await user.click(screen.getByRole("checkbox", { name: /Optimisation/ }))
        expect(search()).toBe("?shape.kind=sp&shape.kind=opt")
        expect(dataRows()).toHaveLength(3)
        await user.click(screen.getByRole("button", { name: "Electronic structure program" }))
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
        await user.tab()
        expect(document.activeElement).toHaveAttribute("href", "/calculations/c_sp1")
        await user.tab()
        expect(document.activeElement).toHaveAttribute("href", "/calculations/c_sp2")
        toggle.focus()
        await user.keyboard(" ")
        expect(toggle).toHaveAttribute("aria-expanded", "false")
    })

    it("shows each member's deposit date only when the dates differ, never as a raw timestamp", async () => {
        const user = userEvent.setup()
        const rows = (first: string | null, second: string | null): ShapeRow[] => [{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -40.1, { createdAt: first }), energy("c2", -40.1, { createdAt: second }),
        ] }]
        show(rows("2026-11-09T18:33:55.037105", "2026-11-10T08:10:12.307425"))
        await user.click(screen.getByRole("button", { name: "2 identical calculations" }))
        const items = [...document.querySelectorAll(".shape-calc-members li")].map((item) => item.textContent)
        expect(items).toEqual(["View2026-11-09", "View2026-11-10"])
        expect(document.body.textContent).not.toMatch(/T18|037105/)
        cleanup()
        show(rows("2026-11-09T18:33:55.037105", "2026-11-09T23:10:12.307425"))
        await user.click(screen.getByRole("button", { name: "2 identical calculations" }))
        expect([...document.querySelectorAll(".shape-calc-members li")].map((item) => item.textContent)).toEqual(["View", "View"])
        cleanup()
        show(rows("2026-11-09T18:33:55", null))
        await user.click(screen.getByRole("button", { name: "2 identical calculations" }))
        expect([...document.querySelectorAll(".shape-calc-members li")].map((item) => item.textContent)).toEqual(["View2026-11-09", "Viewdate not recorded"])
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
        await user.click(screen.getByRole("button", { name: "Kind" }))
        await user.click(within(screen.getByRole("group", { name: "Kind filter" })).getByRole("checkbox", { name: /Optimisation/ }))
        expect(screen.queryByRole("button", { name: "2 identical calculations" })).toBeNull()
        await user.click(screen.getByRole("button", { name: "Clear all" }))
        expect(screen.getByRole("button", { name: "2 identical calculations" })).toHaveAttribute("aria-expanded", "false")
        expect(search()).toBe("")
    })

    it("keeps an expanded row open when a filter change leaves it shown, and never writes it to the URL", async () => {
        const user = userEvent.setup()
        show(SHAPE)
        await user.click(screen.getByRole("button", { name: "2 identical calculations" }))
        await user.click(screen.getByRole("button", { name: "Electronic structure program" }))
        await user.click(screen.getByRole("checkbox", { name: /^ORCA/ }))
        expect(screen.getByRole("button", { name: "2 identical calculations" })).toHaveAttribute("aria-expanded", "true")
        expect(search()).toBe("?shape.program=ORCA")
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

    it("prints the catalogue spelling in each group header and the deposited spelling beside it", () => {
        show(CATALOGUE)
        const headers = groupHeaders()
        expect(headers).toHaveLength(2)
        expect(headers[0]).toContain("ωB97X-D3/def2-TZVP")
        expect(headers[0]).toContain("deposited as wb97x-d3/def2tzvp")
        const labels = [...document.querySelectorAll(".shape-group-where .level-label-text")]
        expect(labels).toHaveLength(2)
        for (const label of labels) expect(label.textContent).toMatch(/^ωB97X-D3\/def2-TZVP/)
        expect(document.querySelectorAll(".shape-group-stored")).toHaveLength(2)
    })

    it("says nothing of a deposited spelling for a level the catalogue spells as stored", () => {
        show(SHAPE)
        expect(document.querySelector(".shape-group-stored")).toBeNull()
        expect(groupHeaders().join(" ")).not.toContain("deposited as")
    })

    it("shows no deposited spelling where the catalogue differs from the stored name only in letter case", () => {
        const cased = (ref: string) => named(ref, "dlpno-ccsd(t)-f12", "cc-pvtz-f12", { method_name: "DLPNO-CCSD(T)-F12", basis_name: "cc-pVTZ-F12" })
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("k1", -40.1, { levelRef: "lot_k", level: cased("lot_k") })] }])
        expect(groupHeaders()[0]).toContain("DLPNO-CCSD(T)-F12/cc-pVTZ-F12")
        expect(document.querySelector(".shape-group-stored")).toBeNull()
        expect(groupHeaders().join(" ")).not.toContain("deposited as")
    })

    it("gives two headers that print one level, one program and one qualifier their own details names", async () => {
        const user = userEvent.setup()
        const aliased = (ref: string, method: string) => named(ref, method, "def2tzvp", { solvent: "water" })
        show([{ observationRef: "co_1", foundBy: [], energies: [
            energy("a1", -40.1, { levelRef: "lot_a1", level: aliased("lot_a1", "wb97x-d3") }),
            energy("a2", -40.2, { levelRef: "lot_a2", level: aliased("lot_a2", "wb97xd3") }),
        ] }])
        const buttons = screen.getAllByRole("button", { name: /^Details of/ })
        expect(buttons).toHaveLength(2)
        const accessible = buttons.map((button) => button.getAttribute("aria-label"))
        expect(new Set(accessible).size).toBe(2)
        expect(accessible[0]).toContain("deposited as wb97x-d3/def2tzvp")
        expect(accessible[1]).toContain("deposited as wb97xd3/def2tzvp")
        await user.click(buttons[1])
        expect(screen.getByRole("group", { name: /^Qualifiers of/ })).toHaveTextContent("water")
    })

    it("keeps the plain details name for a level no other header reads like", () => {
        show([{ observationRef: "co_1", foundBy: [], energies: [energy("s1", -40.1, { levelRef: "lot_s", level: named("lot_s", "wb97x-d3", "def2tzvp", { solvent: "water" }) })] }])
        expect(screen.getByRole("button", { name: /^Details of/ }).getAttribute("aria-label")).not.toContain("deposited as")
    })

    it("lists the two spellings as one Level of theory option and shows both calculations when it is ticked", async () => {
        const user = userEvent.setup()
        show(CATALOGUE)
        await user.click(screen.getByRole("button", { name: "Level of theory" }))
        const boxes = within(screen.getByRole("group", { name: "Level of theory filter" })).getAllByRole("checkbox")
        expect(boxes).toHaveLength(1)
        expect(boxes[0]).toHaveAccessibleName(/ωB97X-D3\/def2-TZVP/)
        await user.click(boxes[0])
        expect(groupHeaders()).toHaveLength(2)
        expect(dataRows()).toHaveLength(2)
    })

    it("rewrites an older link that names a level by its ref to the token the filter lists, and filters as before", () => {
        show(SHAPE, { start: "/?conformer=cg_1&shape.level=lot_b" })
        expect(search()).not.toContain("lot_b")
        expect(search()).toContain(`shape.level=${encodeURIComponent("b3lyp/cc-pvtz")}`)
        expect(groupHeaders()).toHaveLength(1)
        expect(groupHeaders()[0]).toContain("b3lyp/cc-pvtz")
    })

    it("names a calculation link by the catalogue spelling", () => {
        show(CATALOGUE)
        expect(screen.getByRole("link", { name: /^View calculation: single-point energy, ωB97X-D3\/def2-TZVP, Gaussian 16, −40\.100000 hartree/ })).toHaveAttribute("href", "/calculations/n1")
        const names = screen.getAllByRole("link", { name: /^View calculation/ }).map((link) => link.getAttribute("aria-label"))
        expect(new Set(names).size).toBe(2)
    })

    it("has no axe violation with the Level of theory filter open and a deposited spelling shown", async () => {
        const user = userEvent.setup()
        show(CATALOGUE)
        await user.click(screen.getByRole("button", { name: "Level of theory" }))
        const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false }, region: { enabled: false }, "label-content-name-mismatch": { enabled: true } } })
        expect(result.violations.map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.html).join(" | ")}`)).toEqual([])
    })
})
