import { act, cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import axe from "axe-core"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { ThermoRecord } from "../../api/thermoApi"
import { thermoRow } from "../../domain/entryNumbers"
import { LocationProbe } from "../../test/LocationProbe"
import { rankingWords, textOf } from "../../test/rankingWords"
import { Announcer } from "../Announcer"
import { NumbersTable } from "../NumbersTable"
import { forgetCheckedLinks } from "./useTableUrlState"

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

type Spec = {
    ref: string; h: number | null; review?: string; energy?: LevelOfTheory; geometry?: LevelOfTheory; energyProgram?: unknown; tool?: unknown
    coverage?: [number, number]; phase?: string; fitting?: string; pressure?: number; hf0k?: number
}

function record(spec: Spec): ThermoRecord {
    const energy = spec.energy ?? E1
    const geometry = spec.geometry ?? G1
    return {
        thermo_ref: spec.ref, scientific_origin: "computed", model_kind: "nasa", review: { status: spec.review ?? "not_reviewed" },
        h298_kj_mol: spec.h, s298_j_mol_k: 200, enthalpy_reference_kind: "formation_298k", phase: spec.phase ?? "gas", reference_pressure_bar: spec.pressure ?? null, enthalpy_formation_0k_kj_mol: spec.hf0k ?? null,
        temperature_coverage: spec.coverage ? { record_min_k: spec.coverage[0], record_max_k: spec.coverage[1] } : null,
        levels: { geometry, frequency: geometry, energy, energy_source: "sp" },
        calculation_settings: [{ role: "energy", calculation_ref: `calc_${spec.ref}`, calculation_type: "sp" }],
        provenance: {
            primary_calculation: { calculation_ref: `calc_${spec.ref}`, calculation_type: "sp", geometry_validation_status: "ok", scf_stability_status: "ok", software: spec.energyProgram ?? orca },
            software_release: { ...arkane, version: spec.fitting ?? arkane.version },
            workflow_tool_release: spec.tool === null ? null : (spec.tool ?? arc),
        },
    } as unknown as ThermoRecord
}

const SPECS: Spec[] = [
    { ref: "t1", h: 10, review: "approved", hf0k: 1 },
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
        show([{ ref: "a", h: 5 }, { ref: "b", h: 5 }, { ref: "c", h: 1 }], "/?thermo.sort=h298f.asc&thermo.identical=show")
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
    it("offers the facets above the table, Program version under More filters only, and none without a table id", () => {
        show()
        for (const name of ["Status", "Level of theory", "Electronic structure program", "Statmech program", "Workflow tool"]) expect(button(name)).toBeVisible()
        expect(screen.queryByRole("button", { name: /^Program version/ })).toBeNull()
        expect(screen.queryByRole("button", { name: /^Program$/ })).toBeNull()
        expect(button(/^More filters/)).toBeVisible()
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
        expect(screen.queryByRole("checkbox", { name: /none recorded/ })).toBeNull()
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

    it("filters the level whatever step it ran in: one option per level, and ticking it keeps every record that used it", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Level of theory"))
        expect(within(screen.getByRole("group", { name: "Level of theory filter" })).queryByRole("radio")).toBeNull()
        await user.click(screen.getByRole("checkbox", { name: /^wb97xd\/def2tzvp/ }))
        expect(ids()).toEqual(["t3", "t4"])
        expect(new URLSearchParams(search() ?? "").getAll("thermo.level")).toEqual(["wb97xd/def2tzvp"])
        await user.click(screen.getByRole("checkbox", { name: /^ccsdt\/ccpvtz/ }))
        expect(ids()).toEqual(["t1", "t3", "t4"])
    })

    it("filters by the program that ran any step, by the fitting program and by workflow tool, including none", async () => {
        const user = userEvent.setup()
        show()
        await tick(user, "Electronic structure program", "Gaussian")
        expect(ids()).toEqual(["t2", "t4"])
        await user.click(screen.getByRole("checkbox", { name: /^Gaussian/ }))
        await tick(user, "Statmech program", "Arkane")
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
        await user.click(screen.getByRole("checkbox", { name: /^approved/ }))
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
        expect(screen.getByText("1 setting from the link no longer applies.")).toBeVisible()
        expect(search()).toBe("?conformer=cg_1&thermo.level=mp2%2Fccpvdz")
    })

    it("says the sort, not a filter, was dropped when the link sorts a column the table lacks, and removes an emptied filter from the address", () => {
        show(SPECS, "/?thermo.sort=nope.desc&thermo.level=lot_gone&thermo.level.role=geometry&thermo.status=approved")
        const summary = document.querySelector(".record-table-summary") as HTMLElement
        expect(summary).toHaveTextContent("1 setting from the link no longer applies.")
        expect(summary).toHaveTextContent("The sort from the link no longer applies.")
        expect(search()).toBe("?thermo.status=approved")
        cleanup()
        forgetCheckedLinks()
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

    it("leaves a facet open on a click elsewhere", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Status"))
        await user.click(document.body)
        expect(button("Status")).toHaveAttribute("aria-expanded", "true")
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

// ---------------------------------------------------------------------------
// Ranges, coverage and enum filters
// ---------------------------------------------------------------------------

const BOUND_WORDS = /\b(mean|average|typical|consensus|best|recommended|lowest|highest|top)\b/i

describe("ranges", () => {
    it("keeps records inside the bounds, edges included, and hides one with no value only while a bound is set", () => {
        show(SPECS, "/?thermo.h298f=10..30")
        expect(ids()).toEqual(["t1", "t4"])
        cleanup()
        show(SPECS, "/?thermo.h298f=..10")
        expect(ids()).toEqual(["t1", "t2"])
        cleanup()
        show(SPECS, "/?thermo.h298f=30..")
        expect(ids()).toEqual(["t4"])
        cleanup()
        show(SPECS, "/")
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
    })

    it("names each bound in a removable chip with its unit, and says records without a value are hidden", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.h298f=10..30&thermo.status=approved")
        const summary = document.querySelector(".record-table-summary") as HTMLElement
        expect(summary).toHaveTextContent("Showing 2 of 4 records")
        expect(summary).toHaveTextContent("Enthalpy of formation, 298 K: 10 to 30 kJ/mol")
        expect(summary).toHaveTextContent("Records that do not state a value for a filtered column are hidden.")
        await user.click(screen.getByRole("button", { name: "Remove filter Enthalpy of formation, 298 K: 10 to 30 kJ/mol" }))
        expect(ids()).toEqual(["t1", "t4"])
        expect(search()).toBe("?thermo.status=approved")
        expect(document.querySelector(".record-table-summary")).not.toHaveTextContent("do not state a value")
        cleanup()
        show(SPECS, "/?thermo.h298f=..0")
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Enthalpy of formation, 298 K: at most 0 kJ/mol")
    })

    it("is set from the More filters panel with labelled inputs, the data's extent as placeholder, and replaces its history entry while typing", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("More filters"))
        const group = screen.getByRole("group", { name: "Enthalpy of formation, 298 K (kJ/mol)" })
        const from = within(group).getByLabelText("From")
        expect(from).toHaveAttribute("placeholder", "-5")
        expect(within(group).getByLabelText("To")).toHaveAttribute("placeholder", "30")
        await user.type(from, "10")
        expect(ids()).toEqual(["t1", "t4"])
        expect(search()).toBe("?thermo.h298f=10..")
        await user.type(within(group).getByLabelText("To"), "20")
        expect(ids()).toEqual(["t1"])
        expect(search()).toBe("?thermo.h298f=10..20")
        await user.clear(from)
        await user.clear(within(group).getByLabelText("To"))
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        expect(search()).toBe("")
    })

    it("counts records, not rows, in the facet menus, and follows the ranges", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.h298f=-10..10")
        await user.click(button("Status"))
        expect(screen.getByRole("checkbox", { name: "approved (1)" })).toBeVisible()
        expect(screen.getByRole("checkbox", { name: "not reviewed (1)" })).toBeVisible()
    })

    it("filters a stated temperature coverage: a point inside the span, or a whole span", () => {
        const specs: Spec[] = [
            { ref: "c1", h: 1, coverage: [300, 1500] }, { ref: "c2", h: 2, coverage: [100, 3000] }, { ref: "c3", h: 3, coverage: [1200, 2000] }, { ref: "c4", h: 4 },
        ]
        show(specs, "/?thermo.t=1000")
        expect(ids()).toEqual(["c1", "c2"])
        cleanup()
        show(specs, "/?thermo.t=1200")
        expect(ids()).toEqual(["c1", "c2", "c3"])
        cleanup()
        show(specs, "/?thermo.t=300..1500")
        expect(ids()).toEqual(["c1", "c2"])
        cleanup()
        show(specs, "/?thermo.t=300..1600")
        expect(ids()).toEqual(["c2"])
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Covers 300 to 1600 K")
        cleanup()
        show(specs, "/")
        expect(ids()).toEqual(["c1", "c2", "c3", "c4"])
    })

    it("sets the coverage from the panel", async () => {
        const user = userEvent.setup()
        show([{ ref: "c1", h: 1, coverage: [300, 1500] }, { ref: "c2", h: 2, coverage: [1200, 2000] }])
        await user.click(button("More filters"))
        await user.type(screen.getByLabelText("Covers T ="), "1600")
        expect(ids()).toEqual(["c2"])
        expect(search()).toBe("?thermo.t=1600")
        await user.clear(screen.getByLabelText("Covers T ="))
        await user.type(screen.getByLabelText("Covers from"), "300")
        expect(ids()).toEqual(["c1", "c2"])
        await user.type(screen.getByLabelText("to"), "1500")
        expect(ids()).toEqual(["c1"])
        expect(search()).toBe("?thermo.t=300..1500")
    })

    it("lists only the values present for an enum filter, with codes in the link, and ANDs across facets", async () => {
        const user = userEvent.setup()
        const specs: Spec[] = [{ ref: "p1", h: 1 }, { ref: "p2", h: 2, phase: "liquid" }, { ref: "p3", h: 3, phase: "liquid", review: "approved" }]
        show(specs)
        await user.click(button("More filters"))
        expect(screen.getByRole("checkbox", { name: "Gas (1)" })).toBeVisible()
        expect(screen.getByRole("checkbox", { name: "Liquid (2)" })).toBeVisible()
        expect(screen.queryByRole("checkbox", { name: /Solid/ })).toBeNull()
        await user.click(screen.getByRole("checkbox", { name: "Liquid (2)" }))
        expect(ids()).toEqual(["p2", "p3"])
        expect(search()).toBe("?thermo.phase=liquid")
        await user.click(button("Status"))
        await user.click(screen.getByRole("checkbox", { name: /^approved/ }))
        expect(ids()).toEqual(["p3"])
        expect(search()).toBe("?thermo.status=approved&thermo.phase=liquid")
    })

    it("drops a bound from the link that is not a number, and says so", () => {
        show(SPECS, "/?thermo.h298f=abc..10&conformer=cg_1")
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        expect(screen.getByText("1 setting from the link no longer applies.")).toBeVisible()
        expect(search()).toBe("?conformer=cg_1")
    })
})

// ---------------------------------------------------------------------------
// Grouping
// ---------------------------------------------------------------------------

const groupTitles = () => Array.from(document.querySelectorAll("th[scope=rowgroup]")).map((cell) => (cell.textContent ?? "").replace(/^[▾▸]/, ""))

describe("grouping", () => {
    it("offers none, level, energy level, method, programs, tool and status, and version only where the rows carry one", () => {
        show()
        const options = Array.from((screen.getByLabelText("Group by") as HTMLSelectElement).options).map((option) => option.text)
        expect(options).toEqual(["None", "Level of theory", "Energy level", "Method, any basis", "Programs", "Workflow tool", "Review status"])
    })

    it("gives each group a rowgroup header with its count, and under two or more records a range with no mean", () => {
        show(SPECS, "/?thermo.group=energy")
        expect(groupTitles()).toEqual(["ccsdt/ccpvtz · 2 records", "mp2/ccpvdz · 2 records"])
        const ranges = Array.from(document.querySelectorAll("tr.record-table-group-range")).map((row) => row.textContent)
        expect(ranges).toHaveLength(2)
        expect(ranges[0]).toContain("Range in this group")
        expect(ranges[0]).toContain("10.00; 1 not recorded")
        expect(ranges[1]).toContain("−5.00 to 30.00")
        expect(document.querySelector("tr.record-table-group-range th")).toHaveAttribute("scope", "row")
        expect(document.querySelectorAll("tr.record-table-group")).toHaveLength(2)
    })

    it("shows a single value, not a span, when a group's records agree, and no range row for one record", () => {
        show([{ ref: "g1", h: 7 }, { ref: "g2", h: 7, review: "approved" }, { ref: "g3", h: 9, energy: E2 }], "/?thermo.group=energy")
        const ranges = Array.from(document.querySelectorAll("tr.record-table-group-range")).map((row) => row.textContent)
        expect(ranges).toHaveLength(1)
        expect(ranges[0]).toContain("7.00")
        expect(ranges[0]).not.toContain("7.00 to")
    })

    it("orders groups by their first record in the archive's list, before and after a sort, and sorts inside a group", () => {
        show(SPECS, "/?thermo.group=energy")
        expect(groupTitles()).toEqual(["ccsdt/ccpvtz · 2 records", "mp2/ccpvdz · 2 records"])
        expect(ids()).toEqual(["t1", "t3", "t2", "t4"])
        cleanup()
        show(SPECS, "/?thermo.group=energy&thermo.sort=h298f.desc")
        expect(groupTitles()).toEqual(["ccsdt/ccpvtz · 2 records", "mp2/ccpvdz · 2 records"])
        expect(ids()).toEqual(["t1", "t3", "t4", "t2"])
        expect(screen.getByText(/Groups follow the order their first record has in the archive's list\. The order is not a ranking\./)).toBeVisible()
    })

    it("hides and shows a group's rows from its header button, leaving the header and range", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.group=energy")
        const toggle = screen.getByRole("button", { name: /ccsdt.*2 records/ })
        expect(toggle).toHaveAttribute("aria-expanded", "true")
        await user.click(toggle)
        expect(toggle).toHaveAttribute("aria-expanded", "false")
        expect(ids()).toEqual(["t2", "t4"])
        expect(groupTitles()).toHaveLength(2)
        await user.click(toggle)
        expect(ids()).toEqual(["t1", "t3", "t2", "t4"])
    })

    it("keeps a group's header, range and records in one tbody, and drops aria-controls while the records are hidden", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.group=energy")
        const bodies = Array.from(document.querySelectorAll("tbody"))
        expect(bodies).toHaveLength(2)
        for (const body of bodies) {
            expect(body.querySelector("th[scope=rowgroup]")).not.toBeNull()
            expect(body.querySelector("tr.record-table-group-range")).not.toBeNull()
            expect(body.querySelectorAll("tr[id]").length).toBeGreaterThan(0)
        }
        const toggle = screen.getByRole("button", { name: /ccsdt.*2 records/ })
        const controlled = toggle.getAttribute("aria-controls") as string
        expect(document.getElementById(controlled)).toBe(toggle.closest("tbody"))
        await user.click(toggle)
        expect(toggle).not.toHaveAttribute("aria-controls")
        expect(toggle.closest("tbody")?.querySelectorAll("tr[id]")).toHaveLength(0)
        for (const element of Array.from(document.querySelectorAll("[aria-controls]"))) {
            for (const id of (element.getAttribute("aria-controls") ?? "").split(" ")) expect(document.getElementById(id), id).not.toBeNull()
        }
    })

    it("writes the choice to the URL, and Back undoes it", async () => {
        const user = userEvent.setup()
        show()
        await user.selectOptions(screen.getByLabelText("Group by"), "Energy level")
        expect(search()).toBe("?thermo.group=energy")
        await user.selectOptions(screen.getByLabelText("Group by"), "None")
        expect(search()).toBe("")
    })

    it("drops a group from the link that the table does not offer, and says so", () => {
        show(SPECS, "/?thermo.group=nonsense")
        expect(groupTitles()).toEqual([])
        expect(screen.getByText("1 setting from the link no longer applies.")).toBeVisible()
        expect(search()).toBe("")
    })

    it("counts records, never rows, in a group header, even when identical records are one row", () => {
        show([{ ref: "g1", h: 7 }, { ref: "g2", h: 7 }, { ref: "g3", h: 7 }], "/?thermo.group=energy")
        expect(groupTitles()).toEqual(["ccsdt/ccpvtz · 3 records"])
        expect(document.querySelectorAll("tr.record-table-same")).toHaveLength(1)
    })
})

// ---------------------------------------------------------------------------
// Identical records
// ---------------------------------------------------------------------------

const SAME: Spec[] = [{ ref: "d1", h: 10 }, { ref: "d2", h: 10 }, { ref: "d3", h: 10 }, { ref: "d4", h: 20 }]

describe("identical records", () => {
    it("collapses records with the same values and method into one row that names its count and members", () => {
        show(SAME)
        const same = document.querySelector("tr.record-table-same") as HTMLElement
        expect(same.querySelector("th")).toHaveTextContent("3 identical records")
        expect(same.querySelector("th")).toHaveTextContent("Thermo records 1 to 3")
        expect(ids()).toEqual(["d4"])
        expect(document.querySelector(".record-table-box")).toHaveTextContent("Thermo record 4")
    })

    it("opens to its members, each with its own id and name, and closes again, with aria-expanded and aria-controls", async () => {
        const user = userEvent.setup()
        show(SAME)
        const toggle = screen.getByRole("button", { name: "3 identical records" })
        expect(toggle).toHaveAttribute("aria-expanded", "false")
        expect(toggle).not.toHaveAttribute("aria-controls")
        await user.click(toggle)
        expect(toggle).toHaveAttribute("aria-expanded", "true")
        expect(ids()).toEqual(["d1", "d2", "d3", "d4"])
        expect(names()).toEqual(["Thermo record 1", "Thermo record 2", "Thermo record 3", "Thermo record 4"])
        expect(toggle.getAttribute("aria-controls")).toBe("thermo-d1 thermo-d2 thermo-d3")
        expect(toggle.querySelector(".record-table-group-mark")).toHaveTextContent("▾")
        expect(document.querySelectorAll("tr.record-table-member")).toHaveLength(3)
        await user.click(toggle)
        expect(toggle.querySelector(".record-table-group-mark")).toHaveTextContent("▸")
        expect(ids()).toEqual(["d4"])
    })

    it.each([
        ["the fitting program's version", { fitting: "3.2.0" }],
        ["the workflow tool", { tool: null }],
        ["the program of a role", { energyProgram: gaussian }],
        ["the energy level", { energy: E2 }],
        ["the review status", { review: "approved" }],
        ["the value", { h: 10.004 }],
    ])("does not collapse records that differ only in %s", (_name, change) => {
        show([{ ref: "d1", h: 10 }, { ref: "d2", h: 10, ...change }])
        expect(document.querySelector("tr.record-table-same")).toBeNull()
        expect(ids()).toEqual(["d1", "d2"])
    })

    it("lists every record when collapsing is turned off, writing identical=show, and removes the key when it is turned on", async () => {
        const user = userEvent.setup()
        show(SAME)
        const box = screen.getByRole("checkbox", { name: "Collapse identical records" })
        expect(box).toBeChecked()
        await user.click(box)
        expect(search()).toBe("?thermo.identical=show")
        expect(ids()).toEqual(["d1", "d2", "d3", "d4"])
        await user.click(screen.getByRole("checkbox", { name: "Collapse identical records" }))
        expect(search()).toBe("")
        expect(ids()).toEqual(["d4"])
    })

    it("expands a collapsed row when the address names one of its members, so the row is there to land on", () => {
        show(SAME, "/#thermo-d2")
        expect(ids()).toEqual(["d1", "d2", "d3", "d4"])
        expect(screen.getByRole("button", { name: "3 identical records" })).toHaveAttribute("aria-expanded", "true")
    })

    it("counts records, not rows, in the facet menus and the summary", async () => {
        const user = userEvent.setup()
        show(SAME, "/?thermo.status=not_reviewed")
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Showing 4 of 4 records")
        await user.click(button(/^Status/))
        expect(screen.getByRole("checkbox", { name: "not reviewed (4)" })).toBeVisible()
    })

    it("shows the shared method once, and opens its details from the collapsed row listing each member", async () => {
        const user = userEvent.setup()
        show(SAME)
        await user.click(screen.getByRole("button", { name: /^Method of Thermo record:|^Method of Thermo record 1:/ }))
        expect(screen.getByRole("group", { name: /^Method of/ })).toBeVisible()
        const members = within(document.querySelector(".record-table-members") as HTMLElement)
        expect(members.getByText("The 3 identical records")).toBeVisible()
        expect(members.getAllByRole("listitem").map((item) => item.textContent)).toEqual(["Thermo record 1", "Thermo record 2", "Thermo record 3"])
    })
})

// ---------------------------------------------------------------------------
// Columns, density, numbers
// ---------------------------------------------------------------------------

const heads = () => Array.from(document.querySelectorAll("thead th")).map((head) => head.textContent ?? "")

describe("columns", () => {
    it("starts with the 0 K enthalpy hidden, and the Columns menu offers every column but Record and Method", async () => {
        const user = userEvent.setup()
        show()
        expect(heads().some((text) => text.startsWith("Enthalpy of formation, 0 K"))).toBe(false)
        await user.click(button("Columns"))
        const group = screen.getByRole("group", { name: "Columns" })
        const labels = within(group).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)
        expect(labels).toContain("Phase")
        expect(labels).toContain("Enthalpy of formation, 0 K")
        expect(labels).not.toContain("Record")
        expect(labels).not.toContain("Method")
    })

    it("hides a column, writes it to the URL, and Reset to default removes the key", async () => {
        const user = userEvent.setup()
        show()
        expect(heads().some((text) => text.startsWith("Phase"))).toBe(true)
        await user.click(button("Columns"))
        await user.click(screen.getByRole("checkbox", { name: "Phase" }))
        expect(heads().some((text) => text.startsWith("Phase"))).toBe(false)
        expect(search()).toBe("?thermo.cols=-phase")
        await user.click(screen.getByRole("checkbox", { name: "Enthalpy of formation, 0 K" }))
        expect(search()).toBe("?thermo.cols=%2Bhf0k%2C-phase")
        await user.click(screen.getByRole("button", { name: "Reset to default" }))
        expect(search()).toBe("")
        expect(heads().some((text) => text.startsWith("Phase"))).toBe(true)
    })

    it("restores the columns from the link, and keeps a filter on a hidden column with its chip", () => {
        show(SPECS, "/?thermo.cols=-phase&thermo.h298f=..0")
        expect(heads().some((text) => text.startsWith("Phase"))).toBe(false)
        cleanup()
        show([{ ref: "p1", h: 1, pressure: 1 }, { ref: "p2", h: 2, pressure: 10 }], "/?thermo.cols=-pref&thermo.pref=..5")
        expect(heads().some((text) => text.startsWith("Reference pressure"))).toBe(false)
        expect(ids()).toEqual(["p1"])
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Reference pressure: at most 5 bar")
    })

    it("keeps the values a record leads with in view: a link cannot hide them, and the Columns menu does not offer them", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.cols=-h298f%2C-s298")
        expect(heads().some((text) => text.startsWith("Enthalpy of formation, 298 K"))).toBe(true)
        expect(heads().some((text) => text.startsWith("Entropy, 298 K"))).toBe(true)
        expect(screen.getByText("2 settings from the link no longer apply.")).toBeVisible()
        await user.click(button("Columns"))
        const labels = within(screen.getByRole("group", { name: "Columns" })).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)
        expect(labels).not.toContain("Enthalpy of formation, 298 K")
        expect(labels).not.toContain("Entropy, 298 K")
    })

    it("drops a column from the link that the table does not have", () => {
        show(SPECS, "/?thermo.cols=-ghost")
        expect(screen.getByText("1 setting from the link no longer applies.")).toBeVisible()
        expect(search()).toBe("")
    })

    it("closes the Columns menu with Escape and puts focus back on its button", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Columns"))
        await user.keyboard("{Escape}")
        expect(button("Columns")).toHaveAttribute("aria-expanded", "false")
        expect(button("Columns")).toHaveFocus()
    })
})

/** This jsdom has no `localStorage`; a small stand-in lets the density be saved and read back. */
class MemoryStorage {
    private items = new Map<string, string>()
    getItem(key: string) { return this.items.get(key) ?? null }
    setItem(key: string, value: string) { this.items.set(key, value) }
    clear() { this.items.clear() }
}

describe("density", () => {
    beforeEach(() => { Object.defineProperty(window, "localStorage", { value: new MemoryStorage(), configurable: true }) })
    afterEach(() => { Reflect.deleteProperty(window, "localStorage") })

    it("is comfortable until chosen, saved in the browser under one key for every table, and never put in the address", async () => {
        const user = userEvent.setup()
        show()
        expect(document.querySelector("table.record-table")).toHaveAttribute("data-density", "comfortable")
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        expect(document.querySelector("table.record-table")).toHaveAttribute("data-density", "compact")
        expect(window.localStorage.getItem("tckdb.table-density")).toBe("compact")
        expect(search()).toBe("")
        cleanup()
        show()
        expect(document.querySelector("table.record-table")).toHaveAttribute("data-density", "compact")
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
    })

    it("moves the method's programs into the button's title when compact", async () => {
        const user = userEvent.setup()
        show()
        expect(document.querySelector(".method-cell-programs")).not.toBeNull()
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        expect(document.querySelector(".method-cell-programs")).toBeNull()
        expect(document.querySelector(".method-cell")).toHaveAttribute("title", expect.stringContaining("ORCA 6"))
        expect(document.querySelector(".method-cell")).toHaveAttribute("title", expect.stringMatching(/ccsdt\/ccpvtz.*\/\/.*\n/))
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
    })

    it("keeps the choice for the page view when storage reads but cannot save", async () => {
        const user = userEvent.setup()
        const storage = new MemoryStorage()
        storage.setItem("tckdb.table-density", "comfortable")
        storage.setItem = () => { throw new Error("quota") }
        Object.defineProperty(window, "localStorage", { value: storage, configurable: true })
        show()
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        expect(document.querySelector("table.record-table")).toHaveAttribute("data-density", "compact")
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
        expect(document.querySelector("table.record-table")).toHaveAttribute("data-density", "comfortable")
    })

    it("keeps a cut-short words cell's whole text in its title when compact, and drops the title when comfortable again", async () => {
        const user = userEvent.setup()
        show()
        const words = () => Array.from(document.querySelectorAll("tbody td.record-table-text"))
        expect(words().length).toBeGreaterThan(0)
        expect(words().every((cell) => !cell.hasAttribute("title"))).toBe(true)
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        for (const cell of words()) expect(cell).toHaveAttribute("title", cell.textContent ?? "")
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
        expect(words().every((cell) => !cell.hasAttribute("title"))).toBe(true)
    })

    it("holds a compact words cell's text in one clip element with the whole text, and has no such element when comfortable", async () => {
        const user = userEvent.setup()
        show()
        const words = () => Array.from(document.querySelectorAll("tbody td.record-table-text"))
        expect(words().length).toBeGreaterThan(0)
        expect(document.querySelector(".record-table-text-clip")).toBeNull()
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        for (const cell of words()) {
            expect(cell.children).toHaveLength(1)
            const clip = cell.querySelector(":scope > .record-table-text-clip") as HTMLElement
            expect(clip).not.toBeNull()
            expect(clip.textContent).toBe(cell.textContent)
            expect(clip.textContent).not.toBe("")
        }
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
        expect(document.querySelector(".record-table-text-clip")).toBeNull()
    })

    it("clips the words cells of a collapsed identical-records row and of its member rows the same way", async () => {
        const user = userEvent.setup()
        show(SAME)
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        await user.click(screen.getByRole("button", { name: "3 identical records" }))
        const rows = Array.from(document.querySelectorAll("tbody tr.record-table-same, tbody tr.record-table-member"))
        expect(rows).toHaveLength(4)
        for (const row of rows) {
            const cells = Array.from(row.querySelectorAll("td.record-table-text"))
            expect(cells.length).toBeGreaterThan(0)
            for (const cell of cells) expect(cell.querySelector(":scope > .record-table-text-clip")?.textContent).toBe(cell.textContent)
        }
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
    })

    it("lists the full words values in a compact row's details, with their headers, and not when comfortable", async () => {
        const user = userEvent.setup()
        show()
        const method = () => screen.getAllByRole("button", { name: /^Method of Thermo record 1/ })[0]
        await user.click(method())
        expect(document.querySelector(".record-table-detail-words")).toBeNull()
        await user.click(method())
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        await user.click(method())
        const list = document.querySelector(".record-table-detail-words") as HTMLElement
        expect(list).not.toBeNull()
        const first = document.querySelector("tbody tr[id]") as HTMLElement
        const words = Array.from(first.querySelectorAll("td.record-table-text"))
        expect(words.length).toBeGreaterThan(0)
        const heading = (cell: Element) => heads()[Array.from(first.children).indexOf(cell)]
        for (const cell of words) {
            const header = heading(cell).replace(/\s+/g, " ").trim()
            const term = within(list).getAllByRole("term").find((node) => header.startsWith(node.textContent ?? "\u0000"))
            expect(term).toBeDefined()
            expect(term?.nextElementSibling?.textContent).toBe(cell.textContent)
        }
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
        expect(document.querySelector(".record-table-detail-words")).toBeNull()
    })

    it("renders comfortable, without failing, when the browser's storage throws", () => {
        const blocked = () => { throw new Error("blocked") }
        Object.defineProperty(window, "localStorage", { value: { getItem: blocked, setItem: blocked }, configurable: true })
        show()
        expect(document.querySelector("table.record-table")).toHaveAttribute("data-density", "comfortable")
    })
})

describe("numbers", () => {
    const column = (label: string) => heads().findIndex((text) => text.startsWith(label))
    const cells = (label: string) => Array.from(document.querySelectorAll("tbody tr[id]")).map((row) => row.querySelectorAll("th, td")[column(label)] as HTMLElement)

    it("right-aligns numeric cells and pads each so decimal points line up, without adding a digit", () => {
        show([{ ref: "n1", h: 1, pressure: 1 }, { ref: "n2", h: 2, pressure: 1.01325 }, { ref: "n3", h: 3, pressure: 0.5 }])
        const cell = cells("Reference pressure")
        for (const one of cell) expect(one).toHaveClass("record-table-num")
        const pads = cell.map((one) => (one.querySelector(".record-table-num-pad") as HTMLElement | null)?.style.getPropertyValue("--pad") ?? "0")
        expect(pads).toEqual(["5", "0", "4"])
        expect(cell.map((one) => one.textContent)).toEqual(["1", "1.01325", "0.5"])
        const points = cell.map((one) => one.querySelector(".record-table-num-pad")?.hasAttribute("data-point") ?? false)
        expect(points).toEqual([true, false, false])
        for (const one of cell) expect(one.querySelector(".record-table-num-pad")?.getAttribute("aria-hidden") ?? "true").toBe("true")
    })

    it("pads nothing in a column whose cells all have the same number of decimals", () => {
        show()
        expect(cells("Enthalpy of formation, 298 K").every((one) => one.querySelector(".record-table-num-pad") === null)).toBe(true)
    })
})

// ---------------------------------------------------------------------------
// Words and accessibility of the new controls
// ---------------------------------------------------------------------------

describe("the new controls", () => {
    it("rank nothing and average nothing: no ranking or mean word in a group header, range row, collapsed row, chip or note", async () => {
        const user = userEvent.setup()
        show([...SAME, ...SPECS.map((spec) => ({ ...spec, ref: `x${spec.ref}` }))], "/?thermo.group=energy&thermo.h298f=..40&thermo.sort=h298f.desc")
        await user.click(button(/^More filters/))
        await user.click(button("Columns"))
        const text = textOf(document.body)
        expect(rankingWords(text)).toEqual([])
        expect(BOUND_WORDS.test(text)).toBe(false)
        expect(document.querySelector("tr.record-table-group-range")).not.toBeNull()
        expect(document.querySelector("tr.record-table-same")).not.toBeNull()
        expect(document.querySelector("[class*='mean'], [class*='average'], [class*='best'], [class*='typical'], [class*='consensus'], [class*='lowest'], [class*='highest'], [class*='recommended']")).toBeNull()
    })

    async function violations(): Promise<string[]> {
        const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false }, region: { enabled: false }, "label-content-name-mismatch": { enabled: true } } })
        return result.violations.map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.html).join(" | ")}`)
    }

    it("has no axe violation with More filters, the Columns menu, a group collapsed and a collapsed row open", async () => {
        const user = userEvent.setup()
        show([...SAME, ...SPECS.map((spec) => ({ ...spec, ref: `x${spec.ref}`, coverage: [300, 2000] as [number, number] }))], "/?thermo.group=energy")
        await user.click(screen.getByRole("button", { name: "3 identical records" }))
        await user.click(screen.getByRole("button", { name: /ccsdt.*\d+ records/ }))
        await user.click(button("More filters"))
        expect(await violations()).toEqual([])
        await user.click(button("More filters"))
        await user.click(button("Columns"))
        expect(await violations()).toEqual([])
    })

    it("closes More filters with Escape and returns focus to its button", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("More filters"))
        expect(button("More filters")).toHaveAttribute("aria-expanded", "true")
        await user.keyboard("{Escape}")
        expect(button("More filters")).toHaveAttribute("aria-expanded", "false")
        expect(button("More filters")).toHaveFocus()
    })

    it("offers the layout controls without a table id, in the page's own state, and no filters", async () => {
        const user = userEvent.setup()
        const rows = [...SAME, { ref: "d5", h: 1, energy: E2 }].map((spec) => thermoRow(record(spec)))
        render(
            <MemoryRouter>
                <NumbersTable rows={rows} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} />
                <LocationProbe />
            </MemoryRouter>,
        )
        expect(screen.queryByRole("button", { name: "Status" })).toBeNull()
        expect(document.querySelector(".record-table-sort")).toBeNull()
        expect(screen.getByRole("checkbox", { name: "Collapse identical records" })).toBeChecked()
        await user.click(screen.getByRole("checkbox", { name: "Collapse identical records" }))
        expect(document.querySelectorAll("tbody tr[id]")).toHaveLength(5)
        await user.selectOptions(screen.getByLabelText("Group by"), "Energy level")
        expect(document.querySelectorAll("tr.record-table-group")).toHaveLength(2)
        expect(screen.getByTestId("location-search")).toHaveTextContent("")
    })

    it("shows no layout controls in the compact form, and collapses nothing", () => {
        const rows = SAME.map((spec) => thermoRow(record(spec)))
        render(
            <MemoryRouter>
                <NumbersTable compact rows={rows} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} />
            </MemoryRouter>,
        )
        expect(screen.queryByLabelText("Group by")).toBeNull()
        expect(screen.queryByRole("button", { name: "Columns" })).toBeNull()
        expect(document.querySelector("tr.record-table-same")).toBeNull()
        expect(document.querySelectorAll("tbody tr[id]")).toHaveLength(4)
    })
})

// ---------------------------------------------------------------------------
// Review status mark
// ---------------------------------------------------------------------------

describe("review status mark", () => {
    beforeEach(() => { Object.defineProperty(window, "localStorage", { value: new MemoryStorage(), configurable: true }) })
    afterEach(() => { Reflect.deleteProperty(window, "localStorage") })

    const STATUSES: Spec[] = [
        { ref: "r1", h: 1, review: "approved" },
        { ref: "r2", h: 2, review: "not_reviewed" },
        { ref: "r3", h: 3, review: "under_review" },
        { ref: "r4", h: 4, review: "rejected" },
        { ref: "r5", h: 5, review: "deprecated" },
        { ref: "r6", h: 6, review: "needs_second_look" },
    ]
    const heads = () => Array.from(document.querySelectorAll("tbody th[scope=row]"))
    const legendItems = () => Array.from(document.querySelectorAll(".record-table-legend .review-legend-item")).map((item) => item.textContent)

    it("keeps the record header exactly as it was when comfortable", () => {
        show([{ ref: "d1", h: 10, review: "approved" }, { ref: "d2", h: 10, review: "approved" }, { ref: "d3", h: 20 }])
        const [collapsed, single] = heads().map((th) => th.innerHTML)
        expect(collapsed).toBe(
            '<button type="button" class="record-table-same-toggle" aria-expanded="false"><span class="record-table-group-mark" aria-hidden="true">▸</span> 2 identical records</button>'
            + '<span class="entry-numbers-review"><span class="review-chip-wrap"><span class="review-chip review-chip--approved" data-status="approved"><svg class="review-chip-mark" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><circle cx="5" cy="5" r="3.6" fill="currentColor" stroke="currentColor" stroke-width="1.5"></circle></svg>approved</span></span></span>'
            + '<span class="record-table-same-names">Thermo records 1 and 2</span>',
        )
        expect(single).toBe(
            '<span class="entry-numbers-record">Thermo record 3</span>'
            + '<span class="entry-numbers-review"><span class="review-chip-wrap"><span class="review-chip review-chip--plain" data-status="not_reviewed"><svg class="review-chip-mark" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><circle cx="5" cy="5" r="3.6" fill="none" stroke="currentColor" stroke-width="1.5"></circle></svg>not reviewed</span></span></span>',
        )
        expect(document.querySelector(".review-mark")).toBeNull()
        expect(document.querySelector(".record-table-legend")).toBeNull()
    })

    it("shows only the mark when compact, with the status word as hidden text and a title, and the chip again when comfortable", async () => {
        const user = userEvent.setup()
        show(STATUSES)
        expect(document.querySelectorAll(".review-chip")).toHaveLength(6)
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        expect(document.querySelector(".review-chip")).toBeNull()
        const marks = Array.from(document.querySelectorAll("tbody th[scope=row] .review-mark"))
        expect(marks).toHaveLength(6)
        const words = ["approved", "not reviewed", "under review", "rejected", "deprecated", "needs second look"]
        marks.forEach((mark, index) => {
            expect(mark).toHaveAttribute("title", words[index])
            expect(mark.textContent).toBe(`Review status: ${words[index]}`)
            expect(mark.querySelector("svg")).toHaveAttribute("aria-hidden", "true")
        })
        expect(new Set(marks.map((mark) => mark.getAttribute("data-shape"))).size).toBe(6)
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
        expect(document.querySelector(".review-mark")).toBeNull()
        expect(document.querySelectorAll(".review-chip")).toHaveLength(6)
        expect(heads()[0]).toHaveTextContent("approved")
    })

    it("puts a mark beside the toggle of a collapsed identical-records row and on each member row when compact", async () => {
        const user = userEvent.setup()
        show([{ ref: "d1", h: 10, review: "approved" }, { ref: "d2", h: 10, review: "approved" }, { ref: "d3", h: 20 }])
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        const collapsed = heads()[0]
        expect(collapsed.querySelector("button.record-table-same-toggle")).not.toBeNull()
        expect(collapsed.querySelector(".review-mark")).toHaveAttribute("data-status", "approved")
        expect(collapsed.querySelector(".review-chip")).toBeNull()
        await user.click(screen.getByRole("button", { name: "2 identical records" }))
        const members = Array.from(document.querySelectorAll("tr.record-table-member th"))
        expect(members).toHaveLength(2)
        for (const member of members) expect(member.querySelector(".review-mark")).toHaveAttribute("data-status", "approved")
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
    })

    it("names only the statuses present in a legend while compact, in a fixed order, and has none when comfortable", async () => {
        const user = userEvent.setup()
        show([{ ref: "l1", h: 1 }, { ref: "l2", h: 2, review: "approved" }, { ref: "l3", h: 3 }])
        expect(document.querySelector(".record-table-legend")).toBeNull()
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        expect(document.querySelector(".record-table-legend")).toHaveTextContent(/^Review status:/)
        expect(legendItems()).toEqual(["approved", "not reviewed"])
        expect(document.querySelectorAll(".record-table-legend svg")).toHaveLength(2)
        expect(document.querySelector(".record-table-legend svg")).toHaveClass("review-mark--approved")
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
        expect(document.querySelector(".record-table-legend")).toBeNull()
    })

    it("lists an unknown status after the known ones and follows a status filter", async () => {
        const user = userEvent.setup()
        show(STATUSES)
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        expect(legendItems()).toEqual(["approved", "under review", "not reviewed", "rejected", "deprecated", "needs second look"])
        await user.click(button(/^Status/))
        await user.click(screen.getByRole("checkbox", { name: /^approved/ }))
        expect(legendItems()).toEqual(["approved"])
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
    })

    it("lets a keyboard reader reach the status word through the method details when compact only", async () => {
        const user = userEvent.setup()
        show([{ ref: "k1", h: 1 }])
        await user.click(screen.getByRole("radio", { name: "Compact" }))
        const method = screen.getByRole("button", { name: /^Method of Thermo record/ })
        method.focus()
        await user.keyboard("{Enter}")
        const detail = document.querySelector(".record-table-detail-body") as HTMLElement
        expect(within(detail).getByText("Review status: not reviewed")).toBeVisible()
        await user.keyboard("{Enter}")
        await user.click(screen.getByRole("radio", { name: "Comfortable" }))
        await user.click(screen.getByRole("button", { name: /^Method of Thermo record/ }))
        expect(document.querySelector(".record-table-detail-body")).not.toHaveTextContent("Review status:")
    })
})
