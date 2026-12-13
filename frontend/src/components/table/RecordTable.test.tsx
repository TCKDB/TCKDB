import { act, cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import axe from "axe-core"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { ThermoRecord } from "../../api/thermoApi"
import { thermoRow } from "../../domain/entryNumbers"
import { LocationProbe } from "../../test/LocationProbe"
import { rankingWords, textOf } from "../../test/rankingWords"
import { Announcer } from "../Announcer"
import { NumbersTable } from "../NumbersTable"

afterEach(cleanup)

const lot = (ref: string, method: string, basis: string): LevelOfTheory => ({ method, basis, level_of_theory_ref: ref, display: `${method}/${basis}` }) as LevelOfTheory
const E1 = lot("lot_e1", "ccsdt", "ccpvtz")
const E2 = lot("lot_e2", "mp2", "ccpvdz")
const G1 = lot("lot_g1", "b3lyp", "def2tzvp")
const G2 = lot("lot_g2", "wb97xd", "def2tzvp")
const orca = { software_release_ref: "s_orca", software: "ORCA", version: "6.0.0" }
const gaussian = { software_release_ref: "s_g16", software: "Gaussian", version: "16" }
const arkane = { software_release_ref: "s_ark", software: "Arkane", version: "4.0.0" }
const arc = { workflow_tool_release_ref: "w_arc", workflow_tool: "ARC", version: "1.1.0" }

type Spec = { ref: string; h: number | null; review?: string; energy?: LevelOfTheory; geometry?: LevelOfTheory; energyProgram?: unknown; tool?: unknown }

function record(spec: Spec): ThermoRecord {
    const energy = spec.energy ?? E1
    const geometry = spec.geometry ?? G1
    return {
        thermo_ref: spec.ref, scientific_origin: "computed", model_kind: "nasa", review: { status: spec.review ?? "not_reviewed" },
        h298_kj_mol: spec.h, s298_j_mol_k: 200, enthalpy_reference_kind: "formation_298k", phase: "gas",
        levels: { geometry, frequency: geometry, energy, energy_source: "sp" },
        calculation_settings: [{ role: "energy", calculation_ref: `calc_${spec.ref}`, calculation_type: "sp" }],
        provenance: {
            primary_calculation: { calculation_ref: `calc_${spec.ref}`, calculation_type: "sp", geometry_validation_status: "ok", scf_stability_status: "ok", software: spec.energyProgram ?? orca },
            software_release: arkane,
            workflow_tool_release: spec.tool === null ? null : (spec.tool ?? arc),
        },
    } as unknown as ThermoRecord
}

const SPECS: Spec[] = [
    { ref: "t1", h: 10, review: "approved" },
    { ref: "t2", h: -5, energy: E2, energyProgram: gaussian },
    { ref: "t3", h: null, geometry: G2, tool: null },
    { ref: "t4", h: 30, review: "approved", energy: E2, geometry: G2, energyProgram: gaussian },
]

function show(specs: Spec[] = SPECS, entry = "/") {
    const rows = specs.map((spec) => thermoRow(record(spec)))
    return render(
        <MemoryRouter initialEntries={[entry]}>
            <NumbersTable
                rows={rows} caption="Values" label="Values table" groupLabels={new Map()}
                hrefs={() => ({ to: null, entryPath: null })} tableIds={{ thermo: "thermo" }} listComplete={{ thermo: true }}
            />
            <LocationProbe />
            <Announcer />
        </MemoryRouter>,
    )
}

const ids = () => Array.from(document.querySelectorAll("tbody tr[id]")).map((row) => row.id.replace("thermo-", ""))
const names = () => Array.from(document.querySelectorAll("tbody th[scope=row] .entry-numbers-record")).map((cell) => cell.textContent)
const button = (name: string | RegExp) => screen.getByRole("button", { name })
const search = () => screen.getByTestId("location-search").textContent

async function tick(user: ReturnType<typeof userEvent.setup>, name: string | RegExp, label: string) {
    await user.click(button(name))
    await user.click(screen.getByRole("checkbox", { name: new RegExp(`^${label}`) }))
}

describe("sorting", () => {
    it("cycles ascending, descending, archive order, with aria-sort on the header", async () => {
        const user = userEvent.setup()
        show()
        const header = () => screen.getByRole("columnheader", { name: /Enthalpy of formation, 298 K/ })
        expect(header()).toHaveAttribute("aria-sort", "none")
        await user.click(within(header()).getByRole("button"))
        expect(header()).toHaveAttribute("aria-sort", "ascending")
        expect(ids()).toEqual(["t2", "t1", "t4", "t3"])
        await user.click(within(header()).getByRole("button"))
        expect(header()).toHaveAttribute("aria-sort", "descending")
        expect(ids()).toEqual(["t4", "t1", "t2", "t3"])
        await user.click(within(header()).getByRole("button"))
        expect(header()).toHaveAttribute("aria-sort", "none")
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
    })

    it("says the sort is the reader's and not a recommendation, and Back returns to the archive's order with focus on the header", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.sort=h298f.desc")
        expect(screen.getByText(/Sorted by you: Enthalpy of formation, 298 K, descending\. This is not a recommendation\./)).toBeVisible()
        await user.click(button("Back to the archive's order"))
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        expect(screen.queryByText(/Sorted by you/)).toBeNull()
        expect(button(/Enthalpy of formation, 298 K/)).toHaveFocus()
        expect(search()).toBe("")
    })

    it("announces a change of sort with the not-a-recommendation sentence, and the note is not its own live region", async () => {
        const user = userEvent.setup()
        show()
        await user.click(within(screen.getByRole("columnheader", { name: /Enthalpy of formation, 298 K/ })).getByRole("button"))
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 120)) })
        expect(document.querySelector(".announcer")).toHaveTextContent("Sorted by you: Enthalpy of formation, 298 K, ascending. This is not a recommendation.")
        expect(document.querySelector(".record-table-sorted")).not.toHaveAttribute("role")
    })

    it("puts a record with no value last in both directions and keeps archive order among equals", () => {
        show(SPECS, "/?thermo.sort=h298f.asc")
        expect(ids().at(-1)).toBe("t3")
        cleanup()
        show(SPECS, "/?thermo.sort=h298f.desc")
        expect(ids().at(-1)).toBe("t3")
        cleanup()
        show([{ ref: "a", h: 5 }, { ref: "b", h: 5 }, { ref: "c", h: 1 }], "/?thermo.sort=h298f.asc")
        expect(ids()).toEqual(["c", "a", "b"])
    })

    it("sorts the method column by its visible line, and never renumbers the records", () => {
        show(SPECS, "/?thermo.sort=method.asc")
        expect(ids()).toEqual(["t1", "t3", "t2", "t4"])
        expect(Object.fromEntries(Array.from(document.querySelectorAll("tbody tr[id]")).map((row) => [row.id, row.querySelector(".entry-numbers-record")?.textContent])))
            .toEqual({ "thermo-t1": "Thermo record 1", "thermo-t2": "Thermo record 2", "thermo-t3": "Thermo record 3", "thermo-t4": "Thermo record 4" })
    })
})

describe("filters", () => {
    it("offers the four facets above the table and none without a table id", () => {
        show()
        for (const name of ["Status", "Level of theory", "Program", "Workflow tool"]) expect(button(name)).toBeVisible()
        cleanup()
        render(
            <MemoryRouter>
                <NumbersTable rows={SPECS.map((spec) => thermoRow(record(spec)))} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} />
            </MemoryRouter>,
        )
        expect(screen.queryByRole("button", { name: "Status" })).toBeNull()
        expect(document.querySelector(".record-table-sort")).toBeNull()
    })

    it("lists only the values present, with counts that follow the other filters", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Status"))
        expect(screen.getByRole("checkbox", { name: "approved (2)" })).toBeVisible()
        expect(screen.getByRole("checkbox", { name: "not reviewed (2)" })).toBeVisible()
        expect(screen.queryByRole("checkbox", { name: /rejected/ })).toBeNull()
        await user.click(screen.getByRole("checkbox", { name: "approved (2)" }))
        await user.click(button(/^Workflow tool/))
        expect(screen.getByRole("checkbox", { name: "ARC (2)" })).toBeVisible()
        expect(screen.getByRole("checkbox", { name: "none recorded (0)" })).toBeVisible()
    })

    it("keeps records with either of two ticked values in one facet, and only those with both facets' values across facets", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Status"))
        await user.click(screen.getByRole("checkbox", { name: /^approved/ }))
        expect(ids()).toEqual(["t1", "t4"])
        await user.click(screen.getByRole("checkbox", { name: /^not reviewed/ }))
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        await user.click(screen.getByRole("checkbox", { name: /^not reviewed/ }))
        await user.click(button(/^Level of theory/))
        await user.click(screen.getByRole("checkbox", { name: /^mp2\/ccpvdz/ }))
        expect(ids()).toEqual(["t4"])
    })

    it("filters the level by role: geometry keeps exactly the rows whose geometry level matches", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Level of theory"))
        expect(screen.getByRole("radio", { name: "energy" })).toBeChecked()
        await user.click(screen.getByRole("radio", { name: "geometry" }))
        await user.click(screen.getByRole("checkbox", { name: /^wb97xd\/def2tzvp/ }))
        expect(ids()).toEqual(["t3", "t4"])
        expect(search()).toBe("?thermo.level=lot_g2&thermo.level.role=geometry")
        await user.click(screen.getByRole("radio", { name: "energy" }))
        expect(ids()).toEqual([])
        expect(search()).toBe("?thermo.level=lot_g2")
    })

    it("filters by the program that ran a role, by the fitting program and by workflow tool, including none", async () => {
        const user = userEvent.setup()
        show()
        await tick(user, "Program", "Gaussian")
        expect(ids()).toEqual(["t2", "t4"])
        await user.click(screen.getByRole("radio", { name: "fitting" }))
        expect(ids()).toEqual([])
        await user.click(screen.getByRole("checkbox", { name: /^Gaussian/ }))
        await user.click(screen.getByRole("checkbox", { name: /^Arkane/ }))
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        await user.click(screen.getByRole("checkbox", { name: /^Arkane/ }))
        await user.click(button("Workflow tool"))
        await user.click(screen.getByRole("checkbox", { name: /^none recorded/ }))
        expect(ids()).toEqual(["t3"])
    })

    it("says how many records show, with a removable chip per value and Clear all", async () => {
        const user = userEvent.setup()
        show()
        await tick(user, "Status", "approved")
        const summary = document.querySelector(".record-table-summary") as HTMLElement
        expect(summary).toHaveTextContent("Showing 2 of 4 records")
        expect(summary).toHaveTextContent("Status: approved")
        await user.click(screen.getByRole("button", { name: "Remove filter Status: approved" }))
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        expect(document.querySelector(".record-table-summary")).toBeNull()
        await tick(user, "Status", "approved")
        await user.click(button(/^Workflow tool/))
        await user.click(screen.getByRole("checkbox", { name: /^ARC/ }))
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Workflow tool: ARC")
        await user.click(button("Clear all"))
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        expect(search()).toBe("")
    })

    it("keeps the toolbar and says so when no record matches", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.status=approved&thermo.tool=~none")
        expect(ids()).toEqual([])
        expect(screen.getByText("No record matches these filters.")).toBeVisible()
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Showing 0 of 4 records")
        expect(button(/^Status/)).toBeVisible()
        await user.click(button("Clear all"))
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
    })

    it("restores the view from the link, and a value matching no record is dropped and reported", () => {
        show(SPECS, "/?thermo.level=lot_e2&thermo.status=gone&conformer=cg_1")
        expect(ids()).toEqual(["t2", "t4"])
        expect(screen.getByText("1 filter from the link no longer applies.")).toBeVisible()
        expect(search()).toBe("?conformer=cg_1&thermo.level=lot_e2")
    })

    it("says the sort, not a filter, was dropped when the link sorts a column the table lacks, and drops the role of an emptied filter", () => {
        show(SPECS, "/?thermo.sort=nope.desc&thermo.level=lot_gone&thermo.level.role=geometry&thermo.status=approved")
        const summary = document.querySelector(".record-table-summary") as HTMLElement
        expect(summary).toHaveTextContent("1 filter from the link no longer applies.")
        expect(summary).toHaveTextContent("The sort from the link no longer applies.")
        expect(search()).toBe("?thermo.status=approved")
        cleanup()
        show(SPECS, "/?thermo.sort=nope.desc")
        expect(screen.getByText("The sort from the link no longer applies.")).toBeVisible()
        expect(screen.queryByText(/filter from the link/)).toBeNull()
    })

    it("never drops a value from the link while the list is not whole", () => {
        const rows = SPECS.map((spec) => thermoRow(record(spec)))
        render(
            <MemoryRouter initialEntries={["/?thermo.status=gone"]}>
                <NumbersTable rows={rows} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} tableIds={{ thermo: "thermo" }} listComplete={{ thermo: false }} />
                <LocationProbe />
            </MemoryRouter>,
        )
        expect(screen.getByTestId("location-search")).toHaveTextContent("?thermo.status=gone")
        expect(screen.queryByText(/no longer applies/)).toBeNull()
    })

    it("never renumbers records: a filtered record keeps its name and its row id", async () => {
        const user = userEvent.setup()
        show()
        expect(names()).toEqual(["Thermo record 1", "Thermo record 2", "Thermo record 3", "Thermo record 4"])
        await tick(user, "Status", "approved")
        expect(names()).toEqual(["Thermo record 1", "Thermo record 4"])
        expect(ids()).toEqual(["t1", "t4"])
    })

    it("announces how many records are shown", async () => {
        const user = userEvent.setup()
        show()
        await tick(user, "Status", "approved")
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 120)) })
        expect(document.querySelector(".announcer")).toHaveTextContent("2 of 4 records shown")
    })

    it("keeps a ticked level readable when the role changes to one that level is not used for", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.level=lot_e1")
        await user.click(button(/^Level of theory/))
        await user.click(screen.getByRole("radio", { name: "geometry" }))
        expect(ids()).toEqual([])
        expect(screen.getByRole("checkbox", { name: /^ccsdt\/ccpvtz \(0\)/ })).toBeChecked()
        const summary = document.querySelector(".record-table-summary") as HTMLElement
        expect(summary).toHaveTextContent("Geometry level: ccsdt/ccpvtz")
        expect(summary).not.toHaveTextContent("lot_")
    })

    it("speaks a filter change once: the summary is not a live region of its own", async () => {
        const user = userEvent.setup()
        show()
        await tick(user, "Status", "approved")
        expect(document.querySelector(".record-table-summary")).not.toHaveAttribute("role")
        expect(document.querySelectorAll("[role='status']")).toHaveLength(0)
        expect(document.querySelectorAll("[aria-live]")).toHaveLength(1)
    })

    it("closes a facet with Escape and puts focus back on its button", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Status"))
        expect(button("Status")).toHaveAttribute("aria-expanded", "true")
        await user.keyboard("{Escape}")
        expect(button("Status")).toHaveAttribute("aria-expanded", "false")
        expect(button("Status")).toHaveFocus()
        expect(screen.queryByRole("group", { name: "Status filter" })).toBeNull()
    })

    it("moves focus into the panel when a facet is opened with the keyboard, and not when it is clicked", async () => {
        const user = userEvent.setup()
        show()
        button("Status").focus()
        await user.keyboard("{Enter}")
        expect(screen.getAllByRole("checkbox")[0]).toHaveFocus()
        await user.keyboard("{Escape}")
        expect(button("Status")).toHaveFocus()
        await user.click(button("Status"))
        expect(button("Status")).toHaveFocus()
    })

    it("closes a facet on a click elsewhere", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Status"))
        await user.click(document.body)
        expect(button("Status")).toHaveAttribute("aria-expanded", "false")
    })
})

describe("the box", () => {
    it("gets a height of its own only with more than 12 rows", () => {
        show(Array.from({ length: 12 }, (_, index) => ({ ref: `r${index}`, h: index })))
        expect(document.querySelector(".record-table-box")).not.toHaveClass("record-table-box--tall")
        cleanup()
        show(Array.from({ length: 13 }, (_, index) => ({ ref: `r${index}`, h: index })))
        expect(document.querySelector(".record-table-box")).toHaveClass("record-table-box--tall")
    })

    it("makes the record column and the header sticky cells", () => {
        show()
        expect(document.querySelector("thead th.record-table-sticky")).not.toBeNull()
        expect(document.querySelector("tbody th.record-table-sticky")).toHaveAttribute("scope", "row")
    })

    it("opens the method details under the row and closes them with Escape, returning focus to the cell", async () => {
        const user = userEvent.setup()
        show()
        const cell = screen.getByRole("button", { name: /^Method of Thermo record 2:/ })
        await user.click(cell)
        expect(cell).toHaveAttribute("aria-expanded", "true")
        const details = screen.getByRole("group", { name: "Method of Thermo record 2" })
        expect(within(details).getByRole("columnheader", { name: "Program" })).toBeVisible()
        await user.keyboard("{Escape}")
        expect(screen.queryByRole("group", { name: "Method of Thermo record 2" })).toBeNull()
        expect(cell).toHaveFocus()
    })
})

describe("words and accessibility", () => {
    it("rank nothing: no ranking word anywhere in the table, toolbar or summary", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.sort=h298f.asc&thermo.status=approved")
        await user.click(button(/^Status/))
        expect(rankingWords(textOf(document.body))).toEqual([])
        expect(document.querySelector("[class*='best'], [class*='lowest'], [class*='newest']")).toBeNull()
    })

    async function violations(): Promise<string[]> {
        // Label in name is an experimental rule in this axe version; the method cell's name must contain its visible text.
        const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false }, region: { enabled: false }, "label-content-name-mismatch": { enabled: true } } })
        return result.violations.map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.html).join(" | ")}`)
    }

    it("has no axe violation with a facet menu open", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.status=approved")
        await user.click(button(/^Level of theory/))
        expect(await violations()).toEqual([])
    })

    it("has no axe violation with the method details open", async () => {
        const user = userEvent.setup()
        show()
        await user.click(screen.getByRole("button", { name: /^Method of Thermo record 1:/ }))
        expect(await violations()).toEqual([])
    })
})
