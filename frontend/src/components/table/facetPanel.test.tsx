import { FacetMenu } from "./FacetMenu"
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import axe from "axe-core"
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { StatmechRecord } from "../../api/statmechApi"
import type { ThermoRecord } from "../../api/thermoApi"
import { statmechRow, thermoRow } from "../../domain/entryNumbers"
import { forgetCheckedLinks } from "./useTableUrlState"
import { LocationProbe } from "../../test/LocationProbe"
import { Announcer } from "../Announcer"
import { NumbersTable } from "../NumbersTable"

afterEach(cleanup)

const lot = (ref: string, method: string, basis: string): LevelOfTheory => ({ method, basis, level_of_theory_ref: ref, display: `${method}/${basis}` }) as LevelOfTheory
const E1 = lot("lot_e1", "ccsdt", "ccpvtz")
const E2 = lot("lot_e2", "mp2", "ccpvdz")
const G1 = lot("lot_g1", "b3lyp", "def2tzvp")
const G2 = lot("lot_g2", "wb97xd", "def2tzvp")
const G1U = { ...G1, level_of_theory_ref: "lot_g1u", spin_treatment: "unrestricted" } as LevelOfTheory
const orca = { software_release_ref: "s_orca", software: "ORCA", version: "6.0.0" }
const gaussian = { software_release_ref: "s_g16", software: "Gaussian", version: "16" }
const arkane = { software_release_ref: "s_ark", software: "Arkane", version: "4.0.0" }
const arc = { workflow_tool_release_ref: "w_arc", workflow_tool: "ARC", version: "1.1.0" }

type Spec = { ref: string; h: number; review?: string; energy?: LevelOfTheory; geometry?: LevelOfTheory; frequency?: LevelOfTheory; program?: unknown; tool?: unknown; noFitting?: boolean }

function record(spec: Spec): ThermoRecord {
    const geometry = spec.geometry ?? G1
    return {
        thermo_ref: spec.ref, scientific_origin: "computed", model_kind: "nasa", review: { status: spec.review ?? "not_reviewed" },
        h298_kj_mol: spec.h, s298_j_mol_k: 200, enthalpy_reference_kind: "formation_298k", phase: "gas",
        levels: { geometry, frequency: spec.frequency ?? geometry, energy: spec.energy ?? E1, energy_source: "sp" },
        calculation_settings: [{ role: "energy", calculation_ref: `calc_${spec.ref}`, calculation_type: "sp" }],
        provenance: {
            primary_calculation: { calculation_ref: `calc_${spec.ref}`, calculation_type: "sp", geometry_validation_status: "ok", scf_stability_status: "ok", software: spec.program ?? orca },
            software_release: spec.noFitting ? null : arkane,
            workflow_tool_release: spec.tool === null ? null : (spec.tool ?? arc),
        },
    } as unknown as ThermoRecord
}

const SPECS: Spec[] = [
    { ref: "t1", h: 10, review: "approved" },
    { ref: "t2", h: -5, energy: E2, program: gaussian },
    { ref: "t3", h: 7, geometry: G2, tool: null },
    { ref: "t4", h: 30, review: "approved", energy: E2, geometry: G2, program: gaussian },
]

const source = (role: string, type: string, level: LevelOfTheory, program: unknown) => ({ role, calculation_ref: `calc_${type}`, calculation_type: type, review: { status: "not_reviewed" }, level_of_theory: level, software_release: program })

function statmech(ref: string): StatmechRecord {
    return {
        statmech: { statmech_ref: ref, scientific_origin: "computed", statmech_treatment: "rrho_1d", rigid_rotor_kind: "asymmetric_top", review: { status: "not_reviewed" } },
        software_release: arkane, workflow_tool_release: arc,
        levels: { geometry: G1, frequency: G1, energy: E1, energy_source: "sp" },
        source_calculations: [source("opt", "opt", G1, gaussian), source("freq", "freq", G1, gaussian), source("sp", "sp", E1, orca)],
    } as unknown as StatmechRecord
}

function Nav() {
    const navigate = useNavigate()
    return (
        <>
            <button type="button" onClick={() => navigate("/other")}>Go elsewhere</button>
            <button type="button" onClick={() => navigate(-1)}>Go back</button>
        </>
    )
}

function show(entry = "/", specs: Spec[] = SPECS) {
    const rows = [...specs.map((spec) => thermoRow(record(spec))), statmechRow(statmech("s1")), statmechRow(statmech("s2"))]
    return render(
        <MemoryRouter initialEntries={[entry]}>
            <Routes>
                <Route path="/" element={(
                    <>
                        <NumbersTable
                            rows={rows} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })}
                            tableIds={{ thermo: "thermo", statmech: "statmech" }} listComplete={{ thermo: true, statmech: true }}
                        />
                        <Nav />
                    </>
                )}
                />
                <Route path="/other" element={<Nav />} />
            </Routes>
            <LocationProbe />
            <Announcer />
        </MemoryRouter>,
    )
}

const block = (kind: "thermo" | "statmech") => screen.getByRole("heading", { name: kind === "thermo" ? /^Thermochemistry/ : /^Statistical mechanics/ }).closest(".entry-numbers-kind-block") as HTMLElement
const ids = () => Array.from(document.querySelectorAll("#thermo-t1, #thermo-t2, #thermo-t3, #thermo-t4")).map((row) => row.id.replace("thermo-", ""))
const search = () => screen.getByTestId("location-search").textContent
const values = (key: string) => new URLSearchParams(search() ?? "").getAll(key)
const facetButton = (kind: "thermo" | "statmech", name: string | RegExp) => within(block(kind)).getByRole("button", { name })
const panel = (kind: "thermo" | "statmech", name: string) => within(block(kind)).queryByRole("group", { name: `${name} filter` })

describe("a facet panel stays open until the reader closes it", () => {
    it("stays open, with its ticks, when the reader clicks elsewhere on the page or scrolls", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", "Electronic structure program"))
        await user.click(within(panel("thermo", "Electronic structure program") as HTMLElement).getByRole("checkbox", { name: /^ORCA/ }))
        await user.click(document.body)
        await user.click(block("thermo").querySelector("table") as HTMLElement)
        fireEvent.scroll(window)
        fireEvent.scroll(document.body)
        expect(panel("thermo", "Electronic structure program")).not.toBeNull()
        expect(facetButton("thermo", /^Electronic structure program/)).toHaveAttribute("aria-expanded", "true")
        expect(within(panel("thermo", "Electronic structure program") as HTMLElement).getByRole("checkbox", { name: /^ORCA/ })).toBeChecked()
        expect(ids()).toEqual(["t1", "t3"])
    })

    it("closes on its own button, on Done (focus back on the button) and on Escape (the same)", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", "Status"))
        await user.click(facetButton("thermo", "Status"))
        expect(panel("thermo", "Status")).toBeNull()
        await user.click(facetButton("thermo", "Status"))
        await user.click(within(panel("thermo", "Status") as HTMLElement).getByRole("button", { name: "Done with Status filter" }))
        expect(panel("thermo", "Status")).toBeNull()
        expect(facetButton("thermo", "Status")).toHaveFocus()
        await user.click(facetButton("thermo", "Status"))
        await user.keyboard("{Escape}")
        expect(panel("thermo", "Status")).toBeNull()
        expect(facetButton("thermo", "Status")).toHaveFocus()
    })

    it("swaps panels inside one table and leaves the other table's panel alone", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", "Status"))
        await user.click(facetButton("statmech", /^Level of theory/))
        expect(panel("thermo", "Status")).not.toBeNull()
        expect(panel("statmech", "Level of theory")).not.toBeNull()
        await user.click(facetButton("thermo", /^Electronic structure program/))
        expect(panel("thermo", "Status")).toBeNull()
        expect(panel("thermo", "Electronic structure program")).not.toBeNull()
        expect(panel("statmech", "Level of theory")).not.toBeNull()
        await user.click(facetButton("thermo", "More filters"))
        expect(panel("thermo", "Electronic structure program")).toBeNull()
        expect(within(block("thermo")).getByRole("group", { name: "More filters" })).toBeVisible()
        expect(panel("statmech", "Level of theory")).not.toBeNull()
    })

    it("closes the More filters panel with its own Done button", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", "More filters"))
        await user.click(within(within(block("thermo")).getByRole("group", { name: "More filters" })).getByRole("button", { name: "Done with more filters" }))
        expect(within(block("thermo")).queryByRole("group", { name: "More filters" })).toBeNull()
        expect(facetButton("thermo", "More filters")).toHaveFocus()
    })

    it("has no axe violation with a panel open", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", /^Level of theory/))
        const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false }, region: { enabled: false } } })
        expect(result.violations.map((violation) => violation.id)).toEqual([])
    })
})

describe("each level and program is one option", () => {
    it("has no role radio and no 'any' choice in any facet", async () => {
        const user = userEvent.setup()
        show()
        for (const name of ["Level of theory", "Electronic structure program", "Statmech program"]) {
            await user.click(facetButton("thermo", new RegExp(`^${name}`)))
            expect(within(panel("thermo", name) as HTMLElement).queryByRole("radio")).toBeNull()
            expect(panel("thermo", name)).not.toHaveTextContent(/\bany\b/i)
        }
    })

    it("lists each program once, whatever step it ran in", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", /^Electronic structure program/))
        const boxes = within(panel("thermo", "Electronic structure program") as HTMLElement).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)
        expect(boxes).toEqual(["Gaussian (2)", "ORCA (2)"])
    })

    it("lists the program that built the records in its own filter, and the versions of both kinds under More filters", async () => {
        const user = userEvent.setup()
        show()
        expect(within(block("thermo")).queryByRole("button", { name: /^Program version/ })).toBeNull()
        await user.click(facetButton("thermo", /^Statmech program/))
        const fitted = within(panel("thermo", "Statmech program") as HTMLElement).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)
        expect(fitted).toEqual(["Arkane (4)"])
        await user.click(facetButton("thermo", /^More filters/))
        const versions = within(panel("thermo", "Program version") as HTMLElement).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)
        expect(versions).toEqual(["Arkane 4 (4)", "Gaussian 16 (2)", "ORCA 6 (2)"])
    })

    it("ticks a program, then leaves only its versions in Program version, and a ticked version shows in the More filters count", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", /^Electronic structure program/))
        await user.click(screen.getByRole("checkbox", { name: /^Gaussian/ }))
        await user.click(facetButton("thermo", /^More filters/))
        const versions = within(panel("thermo", "Program version") as HTMLElement)
        expect(versions.getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)).toEqual(["Gaussian 16 (2)"])
        await user.click(versions.getByRole("checkbox", { name: /^Gaussian/ }))
        expect(search()).toBe("?thermo.program=Gaussian&thermo.version=Gaussian+16")
        expect(ids()).toEqual(["t2", "t4"])
        expect(facetButton("thermo", /^More filters/)).toHaveTextContent("More filters (1)")
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Electronic structure program: Gaussian")
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Program version: Gaussian 16")
    })

    it("lists each level once, with no step in its label", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", /^Level of theory/))
        const boxes = within(panel("thermo", "Level of theory") as HTMLElement).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)
        expect(boxes).toEqual([
            "b3lyp/def2tzvp (2)", "ccsdt/ccpvtz (2)", "mp2/ccpvdz (2)", "wb97xd/def2tzvp (2)",
        ])
    })

    it("ticks a level into one token, and its chip names the level alone", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", /^Level of theory/))
        await user.click(screen.getByRole("checkbox", { name: /^b3lyp\/def2tzvp/ }))
        expect(values("thermo.level")).toEqual(["b3lyp/def2tzvp"])
        expect(ids()).toEqual(["t1", "t2"])
        expect(screen.getByRole("button", { name: "Remove filter Level of theory: b3lyp/def2tzvp" })).toBeVisible()
        expect(facetButton("thermo", /^Level of theory/)).toHaveTextContent("Level of theory (1)")
    })

    it("keeps a record that used the level at any step or under another spin treatment, as one option", async () => {
        const user = userEvent.setup()
        show("/", [
            { ref: "t1", h: 10 },
            { ref: "t2", h: -5, geometry: G2, frequency: G1 },
            { ref: "t3", h: 7, geometry: G1U, frequency: G1U },
            { ref: "t4", h: 30, geometry: G2 },
        ])
        await user.click(facetButton("thermo", /^Level of theory/))
        const boxes = within(panel("thermo", "Level of theory") as HTMLElement).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)
        expect(boxes).toEqual(["b3lyp/def2tzvp (3)", "ccsdt/ccpvtz (4)", "wb97xd/def2tzvp (2)"])
        await user.click(screen.getByRole("checkbox", { name: /^b3lyp\/def2tzvp/ }))
        expect(ids()).toEqual(["t1", "t2", "t3"])
        expect(values("thermo.level")).toEqual(["b3lyp/def2tzvp"])
        await user.click(screen.getByRole("checkbox", { name: /^wb97xd\/def2tzvp/ }))
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        expect(values("thermo.level")).toEqual(["b3lyp/def2tzvp", "wb97xd/def2tzvp"])
        await user.click(screen.getByRole("checkbox", { name: /^b3lyp\/def2tzvp/ }))
        await user.click(screen.getByRole("checkbox", { name: /^wb97xd\/def2tzvp/ }))
        expect(search()).toBe("")
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
    })

    it("keeps records with either of two ticked options, and writes refs, never labels", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", /^Electronic structure program/))
        await user.click(screen.getByRole("checkbox", { name: /^Gaussian/ }))
        expect(ids()).toEqual(["t2", "t4"])
        await user.click(screen.getByRole("checkbox", { name: /^ORCA/ }))
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        expect(search()).toBe("?thermo.program=Gaussian&thermo.program=ORCA")
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Electronic structure program: Gaussian")
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Electronic structure program: ORCA")
        expect(facetButton("thermo", /^Electronic structure program/)).toHaveTextContent("Electronic structure program (2)")
        await user.click(facetButton("thermo", /^Statmech program/))
        await user.click(screen.getByRole("checkbox", { name: /^Arkane/ }))
        expect(search()).toBe("?thermo.program=Gaussian&thermo.program=ORCA&thermo.fitting=Arkane")
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Statmech program: Arkane")
    })

    it("never lists an option with count 0, and keeps a ticked one the other filters now exclude, reading it in words", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", /^Electronic structure program/))
        await user.click(screen.getByRole("checkbox", { name: /^Gaussian/ }))
        await user.click(facetButton("thermo", /^Level of theory/))
        const levels = within(panel("thermo", "Level of theory") as HTMLElement)
        expect(levels.queryByRole("checkbox", { name: /ccsdt/ })).toBeNull()
        for (const box of levels.getAllByRole("checkbox")) expect(box.closest("label")).not.toHaveTextContent("(0)")
        await user.click(facetButton("thermo", /^Electronic structure program/))
        await user.click(screen.getByRole("checkbox", { name: /^ORCA/ }))
        await user.click(facetButton("thermo", /^Level of theory/))
        await user.click(screen.getByRole("checkbox", { name: /^mp2\/ccpvdz/ }))
        expect(ids()).toEqual(["t2", "t4"])
        await user.click(facetButton("thermo", /^Electronic structure program/))
        const programs = within(panel("thermo", "Electronic structure program") as HTMLElement)
        expect(programs.getByRole("checkbox", { name: /^ORCA \(none with the other filters\)/ })).toBeChecked()
        expect(programs.getByRole("checkbox", { name: /^Gaussian \(2\)/ })).toBeChecked()
        for (const box of programs.getAllByRole("checkbox")) expect(box.closest("label")).not.toHaveTextContent("(0)")
    })

    it("counts the plain lists the same way: no zero, a ticked option in words", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", /^Status/))
        await user.click(screen.getByRole("checkbox", { name: /^approved/ }))
        await user.click(facetButton("thermo", /^Workflow tool/))
        expect(screen.queryByRole("checkbox", { name: /none recorded/ })).toBeNull()
        expect(screen.getByRole("checkbox", { name: "ARC (2)" })).toBeVisible()
    })
})

describe("a link and the reader's own filters", () => {
    it("reads an old link with a role: the program becomes a chip and the address is rewritten without the role", () => {
        show("/?thermo.program=ORCA&thermo.program.role=energy&conformer=cg_1")
        expect(ids()).toEqual(["t1", "t3"])
        expect(screen.getByRole("button", { name: "Remove filter Electronic structure program: ORCA" })).toBeVisible()
        expect(search()).toBe("?conformer=cg_1&thermo.program=ORCA")
        expect(screen.queryByText(/no longer applies/)).toBeNull()
    })

    it("reads an old level link with no role as the energy level", () => {
        show("/?thermo.level=lot_e2")
        expect(ids()).toEqual(["t2", "t4"])
        expect(values("thermo.level")).toEqual(["mp2/ccpvdz"])
    })

    it("counts an old link whose pair does not exist in the note, and leaves no filter", () => {
        show("/?thermo.program=ORCA&thermo.program.role=fitting")
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        expect(screen.getByText("1 setting from the link no longer applies.")).toBeVisible()
        expect(search()).toBe("")
    })

    it("reads an old program value that carried a step as the program, drops a value no record has, and keeps the others", () => {
        show("/?thermo.program=s_orca.energy&thermo.program=s_orca.fitting&thermo.status=gone")
        expect(ids()).toEqual(["t1", "t3"])
        expect(screen.getByText("2 settings from the link no longer apply.")).toBeVisible()
        expect(search()).toBe("?thermo.program=ORCA")
    })

    it("reads an old link to the program that built the records as the Statmech program, whichever way it named it", async () => {
        const user = userEvent.setup()
        show("/?thermo.program=s_ark&conformer=cg_1")
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        expect(search()).toBe("?conformer=cg_1&thermo.fitting=Arkane")
        expect(screen.getByRole("button", { name: "Remove filter Statmech program: Arkane" })).toBeVisible()
        expect(screen.queryByRole("button", { name: /^Remove filter Electronic structure program/ })).toBeNull()
        await user.click(facetButton("thermo", /^Statmech program/))
        expect(screen.getByRole("checkbox", { name: /^Arkane/ })).toBeChecked()
        cleanup()
        forgetCheckedLinks()
        show("/?thermo.program=Arkane&thermo.program.role=fitting&thermo.program=s_orca.fitting")
        expect(search()).toBe("?thermo.fitting=Arkane")
        expect(screen.getByText("1 setting from the link no longer applies.")).toBeVisible()
        cleanup()
        forgetCheckedLinks()
        show("/?thermo.program=s_ark.fitting&thermo.program=Gaussian")
        expect(search()).toBe("?thermo.program=Gaussian&thermo.fitting=Arkane")
        expect(ids()).toEqual(["t2", "t4"])
    })

    it("hides the Statmech program button on a table whose records name no such program", () => {
        show("/", SPECS.map((spec) => ({ ...spec, noFitting: true })))
        expect(within(block("thermo")).queryByRole("button", { name: /^Statmech program/ })).toBeNull()
        expect(within(block("thermo")).getByRole("button", { name: /^Electronic structure program/ })).toBeVisible()
        expect(within(block("statmech")).getByRole("button", { name: /^Statmech program/ })).toBeVisible()
    })

    it("reads an old level value that carried a step as the level, so the box, the chip and the address agree", async () => {
        const user = userEvent.setup()
        show("/?thermo.level=lot_g1.geometry")
        expect(ids()).toEqual(["t1", "t2"])
        expect(search()).toBe("?thermo.level=b3lyp%2Fdef2tzvp")
        expect(screen.getByRole("button", { name: "Remove filter Level of theory: b3lyp/def2tzvp" })).toBeVisible()
        expect(screen.queryByText(/no longer applies/)).toBeNull()
        await user.click(facetButton("thermo", /^Level of theory\s*\(1\)/))
        const box = screen.getByRole("checkbox", { name: /^b3lyp\/def2tzvp/ })
        expect(box).toBeChecked()
        await user.click(box)
        expect(box).not.toBeChecked()
        expect(search()).toBe("")
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
    })

    it("ticks the box of a level when an older link names its value and a role", async () => {
        const user = userEvent.setup()
        show("/?thermo.level=lot_g1&thermo.level.role=geometry")
        await user.click(facetButton("thermo", /^Level of theory/))
        expect(screen.getByRole("checkbox", { name: /^b3lyp\/def2tzvp/ })).toBeChecked()
        expect(values("thermo.level")).toEqual(["b3lyp/def2tzvp"])
    })

    it("removes the role of an older link that names no value from the address", () => {
        show("/?thermo.program.role=fitting&conformer=cg_1")
        expect(search()).toBe("?conformer=cg_1")
    })

    it("keeps an option the reader unticked listed, with focus inside the panel, until the panel is opened again", async () => {
        const user = userEvent.setup()
        show("/?thermo.level=ccsdt%2Fccpvtz&thermo.program=Gaussian")
        expect(ids()).toEqual([])
        await user.click(facetButton("thermo", /^Level of theory/))
        const box = screen.getByRole("checkbox", { name: /^ccsdt\/ccpvtz \(none with the other filters\)/ })
        box.focus()
        await user.keyboard(" ")
        expect(box).not.toBeChecked()
        expect(box).toBeInTheDocument()
        expect(panel("thermo", "Level of theory")).toContainElement(document.activeElement as HTMLElement)
        await user.click(facetButton("thermo", /^Level of theory/))
        await user.click(facetButton("thermo", /^Level of theory/))
        expect(screen.queryByRole("checkbox", { name: /^ccsdt\/ccpvtz/ })).toBeNull()
    })

    it("keeps the filters the reader set when the page is left and come back to", async () => {
        const user = userEvent.setup()
        show()
        await user.click(facetButton("thermo", /^Electronic structure program/))
        await user.click(screen.getByRole("checkbox", { name: /^Gaussian/ }))
        await user.click(facetButton("thermo", /^Status/))
        await user.click(screen.getByRole("checkbox", { name: /^approved/ }))
        const before = search()
        expect(before).toContain("thermo.program=Gaussian")
        await user.click(screen.getByRole("button", { name: "Go elsewhere" }))
        await user.click(screen.getByRole("button", { name: "Go back" }))
        expect(search()).toBe(before)
        expect(screen.queryByText(/no longer applies/)).toBeNull()
    })

    it("keeps a filter from the link that leaves no record across a return, and does not report it", async () => {
        const user = userEvent.setup()
        show("/?thermo.level=ccsdt%2Fccpvtz&thermo.program=Gaussian")
        expect(ids()).toEqual([])
        await user.click(screen.getByRole("button", { name: "Go elsewhere" }))
        await user.click(screen.getByRole("button", { name: "Go back" }))
        expect(ids()).toEqual([])
        expect(search()).toBe("?thermo.level=ccsdt%2Fccpvtz&thermo.program=Gaussian")
        expect(screen.queryByText(/no longer applies/)).toBeNull()
    })
})

describe("a filter that leaves no record", () => {
    it("says so in the table, with the chips and exactly one Clear all, and Clear all brings the rows back", async () => {
        const user = userEvent.setup()
        show("/?thermo.level=ccsdt%2Fccpvtz&thermo.program=Gaussian")
        expect(ids()).toEqual([])
        const body = within(block("thermo")).getByText("No record matches these filters.").closest("tbody") as HTMLElement
        expect(within(body).getByRole("button", { name: "Remove filter Level of theory: ccsdt/ccpvtz" })).toBeVisible()
        expect(within(body).getByRole("button", { name: "Remove filter Electronic structure program: Gaussian" })).toBeVisible()
        expect(within(block("thermo")).getAllByRole("button", { name: "Clear all" })).toHaveLength(1)
        expect(within(block("thermo")).getAllByRole("button", { name: /^Remove filter Electronic structure program/ })).toHaveLength(1)
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Showing 0 of 4 records")
        await user.click(within(block("thermo")).getByRole("button", { name: "Clear all" }))
        expect(ids()).toEqual(["t1", "t2", "t3", "t4"])
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
        expect(facetButton("thermo", "Status")).toHaveFocus()
    })
})

describe("an option another facet rules out", () => {
    it("says it is ruled out, not that it has no records", () => {
        render(<FacetMenu id="p" label="Program version" options={[
            { id: "a", tokens: ["a"], label: "ORCA 6", count: 0, ticked: false, ruledOut: true },
            { id: "b", tokens: ["b"], label: "Gaussian 16", count: 3, ticked: false },
        ]} onToggle={() => {}} />)
        expect(screen.getByRole("checkbox", { name: "ORCA 6 (ruled out by the other filters)" })).toBeInTheDocument()
        expect(screen.getByRole("checkbox", { name: "Gaussian 16 (3)" })).toBeInTheDocument()
    })
})
