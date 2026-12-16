import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import axe from "axe-core"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { ThermoRecord } from "../../api/thermoApi"
import { thermoRow } from "../../domain/entryNumbers"
import { LocationProbe } from "../../test/LocationProbe"
import { Announcer } from "../Announcer"
import { NumbersTable } from "../NumbersTable"

/** The query the list switches at: the same width as the phone rules of record-table.css. */
const LIST_QUERY = "(max-width: 40rem)"

function matchWidth(narrow: boolean) {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
        matches: narrow && query === LIST_QUERY,
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
        addListener: () => {},
        removeListener: () => {},
        dispatchEvent: () => false,
        onchange: null,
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
const G2 = lot("lot_g2", "wb97xd", "def2tzvp")
const orca = { software_release_ref: "s_orca", software: "ORCA", version: "6.0.0" }
const gaussian = { software_release_ref: "s_g16", software: "Gaussian", version: "16" }
const arkane = { software_release_ref: "s_ark", software: "Arkane", version: "4.0.0" }
const arc = { workflow_tool_release_ref: "w_arc", workflow_tool: "ARC", version: "1.1.0" }

type Spec = {
    ref: string; h: number | null; s?: number; review?: string; energy?: LevelOfTheory; geometry?: LevelOfTheory; energyProgram?: unknown
    kind?: string | null; phase?: string; pressure?: number; h0?: number
}

function record(spec: Spec): ThermoRecord {
    const energy = spec.energy ?? E1
    const geometry = spec.geometry ?? G1
    return {
        thermo_ref: spec.ref, scientific_origin: "computed", model_kind: "nasa", review: { status: spec.review ?? "not_reviewed" },
        h298_kj_mol: spec.h, s298_j_mol_k: spec.s ?? 200, enthalpy_formation_0k_kj_mol: spec.h0,
        enthalpy_reference_kind: spec.kind === undefined ? "formation_298k" : spec.kind,
        phase: spec.phase ?? "gas", reference_pressure_bar: spec.pressure ?? 1,
        temperature_coverage: { record_min_k: 300, record_max_k: 2000 },
        levels: { geometry, frequency: geometry, energy, energy_source: "sp" },
        calculation_settings: [{ role: "energy", calculation_ref: `calc_${spec.ref}`, calculation_type: "sp" }],
        provenance: {
            primary_calculation: { calculation_ref: `calc_${spec.ref}`, calculation_type: "sp", geometry_validation_status: "ok", scf_stability_status: "ok", software: spec.energyProgram ?? orca },
            software_release: arkane,
            workflow_tool_release: arc,
        },
    } as unknown as ThermoRecord
}

const SPECS: Spec[] = [
    { ref: "t1", h: 10, review: "approved" },
    { ref: "t2", h: -5, energy: E2, energyProgram: gaussian },
    { ref: "t3", h: null, geometry: G2 },
    { ref: "t4", h: 30, review: "approved", energy: E2, geometry: G2, energyProgram: gaussian },
]

function show(specs: Spec[] = SPECS, entry = "/", { narrow = true, tableId = true }: { narrow?: boolean; tableId?: boolean } = {}) {
    matchWidth(narrow)
    const rows = specs.map((spec) => thermoRow(record(spec)))
    return render(
        <MemoryRouter initialEntries={[entry]}>
            <NumbersTable
                rows={rows} caption="Values" label="Values table" groupLabels={new Map()}
                hrefs={() => ({ to: null, entryPath: null })}
                tableIds={tableId ? { thermo: "thermo" } : undefined} listComplete={{ thermo: true }}
            />
            <LocationProbe />
            <Announcer />
        </MemoryRouter>,
    )
}

const listIds = () => Array.from(document.querySelectorAll("article[id]")).map((article) => article.id.replace("thermo-", ""))
const tableIds = () => Array.from(document.querySelectorAll("tbody tr[id]")).map((row) => row.id.replace("thermo-", ""))
const articles = () => screen.getAllByRole("article")
const button = (name: string | RegExp) => screen.getByRole("button", { name })
const search = () => screen.getByTestId("location-search").textContent

describe("the list under the phone width", () => {
    it("renders a list of articles and no table, one article per record", () => {
        show()
        expect(screen.queryByRole("table")).toBeNull()
        expect(document.querySelector(".table-scroll")).toBeNull()
        expect(articles()).toHaveLength(4)
        expect(listIds()).toEqual(["t1", "t2", "t3", "t4"])
        expect(articles()[0].closest("ul")).not.toBeNull()
    })

    it("renders the table and no articles when the width does not match, so the desktop path is the one tested elsewhere", () => {
        show(SPECS, "/", { narrow: false })
        expect(screen.getByRole("table")).toBeVisible()
        expect(screen.queryAllByRole("article")).toHaveLength(0)
        expect(tableIds()).toEqual(["t1", "t2", "t3", "t4"])
    })

    it("names each record in a heading and keeps its anchor id on the article", () => {
        show()
        const first = articles()[0]
        expect(first).toHaveAccessibleName(/Thermo record 1/)
        expect(within(first).getByRole("heading", { name: /Thermo record 1/ })).toBeVisible()
        expect(first.id).toBe("thermo-t1")
    })

    it("shows the priority 1 values and the method line, and holds the other columns back", () => {
        show()
        const first = articles()[0]
        const values = within(first).getAllByRole("term").map((term) => term.textContent)
        expect(values.some((text) => text?.startsWith("Enthalpy of formation, 298 K"))).toBe(true)
        expect(values.some((text) => text?.startsWith("Entropy, 298 K"))).toBe(true)
        expect(first).toHaveTextContent("10.00")
        expect(first).toHaveTextContent("200.00")
        expect(first).toHaveTextContent("ccsdt/ccpvtz")
        expect(values.some((text) => text?.startsWith("Phase"))).toBe(false)
        expect(values.some((text) => text?.startsWith("Reference pressure"))).toBe(false)
    })

    it("shows the enthalpy of a record with no stated reference too, under its own header", () => {
        show([{ ref: "r1", h: 12, kind: null }])
        const terms = within(articles()[0]).getAllByRole("term").map((term) => term.textContent ?? "")
        expect(terms.some((text) => text.startsWith("Enthalpy, 298 K"))).toBe(true)
        expect(articles()[0]).toHaveTextContent("12.00")
    })

    it("opens More to every other shown column and the details, and Escape closes it with focus on More", async () => {
        const user = userEvent.setup()
        show()
        const first = articles()[0]
        const more = within(first).getByRole("button", { name: "More about Thermo record 1" })
        expect(more).toHaveAttribute("aria-expanded", "false")
        await user.click(more)
        expect(more).toHaveAttribute("aria-expanded", "true")
        const panel = document.getElementById(more.getAttribute("aria-controls") as string) as HTMLElement
        expect(panel).not.toBeNull()
        expect(first.contains(panel)).toBe(true)
        const terms = within(panel).getAllByRole("term").map((term) => term.textContent ?? "")
        for (const header of ["Reference pressure", "Temperature range covered", "Phase", "Form of the model"]) {
            expect(terms.some((text) => text.startsWith(header)), header).toBe(true)
        }
        expect(terms.some((text) => text.startsWith("Enthalpy of formation, 0 K"))).toBe(false)
        expect(within(panel).getByText("Gas")).toBeVisible()
        expect(within(panel).getByRole("table")).toBeVisible()
        await user.keyboard("{Escape}")
        expect(more).toHaveAttribute("aria-expanded", "false")
        expect(more).toHaveFocus()
        expect(document.getElementById(panel.id)).toBeNull()
    })

    it("draws the method as text with its programs line, so More is the one control of the record", () => {
        show()
        const first = articles()[0]
        const method = first.querySelector(".record-list-method") as HTMLElement
        expect(method.querySelector(".method-cell-levels")).toHaveTextContent("ccsdt/ccpvtz")
        expect(method.querySelector(".method-cell-programs")).toHaveTextContent("ORCA 6")
        expect(method.querySelector(".method-cell-programs")).toHaveTextContent("Arkane 4")
        expect(method.querySelector("button")).toBeNull()
        expect(within(first).getAllByRole("button").map((control) => control.textContent?.trim())).toEqual(["▸ More"])
    })

    it("leaves the unit off an enthalpy the record does not state, in a table of both kinds", () => {
        show([{ ref: "f1", h: 12 }, { ref: "k1", h: 7, kind: null }])
        const pairs = (article: HTMLElement) => Array.from(article.querySelectorAll(".record-list-values > div")).map((div) => div.textContent ?? "")
        const formation = pairs(articles()[0]).find((text) => text.startsWith("Enthalpy of formation, 298 K")) ?? ""
        expect(formation).toContain("12.00")
        expect(formation).toContain("kJ/mol")
        const unstated = pairs(articles()[0]).find((text) => text.startsWith("Enthalpy, 298 K")) ?? ""
        expect(unstated).toContain("–")
        expect(unstated).not.toContain("kJ/mol")
        const other = pairs(articles()[1]).find((text) => text.startsWith("Enthalpy of formation, 298 K")) ?? ""
        expect(other).not.toContain("kJ/mol")
    })
})

describe("filters and sort on the list", () => {
    it("offers a Filter button and a Sort select, and none of the desktop facet buttons", () => {
        show()
        expect(button("Filter")).toBeVisible()
        expect(screen.getByLabelText("Sort")).toBeVisible()
        expect(screen.queryByRole("button", { name: "Status" })).toBeNull()
    })

    it("writes the same URL as the desktop facet when an option is ticked, and counts the filter on the button", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Filter"))
        expect(button("Filter")).toHaveAttribute("aria-expanded", "true")
        await user.click(screen.getByRole("checkbox", { name: /^approved/ }))
        expect(search()).toBe("?thermo.status=approved")
        expect(listIds()).toEqual(["t1", "t4"])
        expect(button(/^Filter/)).toHaveTextContent("Filter (1)")
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Showing 2 of 4 records")
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Status: approved")
    })

    it("stacks the other facets and the ranges in the same panel, and closes with Done or Escape returning focus", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Filter"))
        const panel = screen.getByRole("group", { name: "Filters" })
        for (const name of ["Status filter", "Level of theory filter", "Workflow tool filter"]) expect(within(panel).getByRole("group", { name })).toBeVisible()
        expect(within(panel).getByRole("group", { name: /^Enthalpy of formation, 298 K/ })).toBeVisible()
        await user.click(within(panel).getByRole("button", { name: /^Done/ }))
        expect(screen.queryByRole("group", { name: "Filters" })).toBeNull()
        expect(button("Filter")).toHaveFocus()
        await user.click(button("Filter"))
        await user.keyboard("{Escape}")
        expect(screen.queryByRole("group", { name: "Filters" })).toBeNull()
        expect(button("Filter")).toHaveFocus()
    })

    it("removes a chip with focus going to the Filter button", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.status=approved")
        expect(listIds()).toEqual(["t1", "t4"])
        await user.click(button("Remove filter Status: approved"))
        expect(search()).toBe("")
        expect(listIds()).toEqual(["t1", "t2", "t3", "t4"])
        await vi.waitFor(() => expect(button("Filter")).toHaveFocus())
    })

    it("writes the sort of the select to the URL, reorders the articles and says the sort is the reader's", async () => {
        const user = userEvent.setup()
        show()
        await user.selectOptions(screen.getByLabelText("Sort"), "Enthalpy of formation, 298 K, descending")
        expect(search()).toBe("?thermo.sort=h298f.desc")
        expect(listIds()).toEqual(["t4", "t1", "t2", "t3"])
        expect(screen.getByText(/Sorted by you: Enthalpy of formation, 298 K, descending\. This is not a recommendation\./)).toBeVisible()
        await user.selectOptions(screen.getByLabelText("Sort"), "Enthalpy of formation, 298 K, ascending")
        expect(search()).toBe("?thermo.sort=h298f.asc")
        expect(listIds()).toEqual(["t2", "t1", "t4", "t3"])
        await user.selectOptions(screen.getByLabelText("Sort"), "Archive's order")
        expect(search()).toBe("")
        expect(listIds()).toEqual(["t1", "t2", "t3", "t4"])
        expect(screen.queryByText(/Sorted by you/)).toBeNull()
    })

    it("lists only the columns the list shows in the select, and the one a link sorted by", () => {
        show([{ ref: "z1", h: 10, h0: 8 }, { ref: "z2", h: 20, h0: 9 }])
        const labels = () => within(screen.getByLabelText("Sort")).getAllByRole("option").map((option) => option.textContent ?? "")
        expect(labels().some((text) => text.startsWith("Enthalpy of formation, 298 K"))).toBe(true)
        expect(labels().some((text) => text.startsWith("Enthalpy of formation, 0 K"))).toBe(false)
        cleanup()
        show([{ ref: "z1", h: 10, h0: 8 }, { ref: "z2", h: 20, h0: 9 }], "/?thermo.sort=hf0k.asc")
        expect(labels().some((text) => text.startsWith("Enthalpy of formation, 0 K"))).toBe(true)
    })

    it("moves focus into the panel when Filter is opened with the keyboard, not on to the Sort select", async () => {
        const user = userEvent.setup()
        show()
        button("Filter").focus()
        await user.keyboard("{Enter}")
        const panel = screen.getByRole("group", { name: "Filters" })
        expect(panel.contains(document.activeElement)).toBe(true)
        expect(document.activeElement?.tagName).toBe("INPUT")
    })

    it("sorts by the method line too, and Back to the archive's order returns focus to the select", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.sort=method.asc")
        expect(screen.getByLabelText("Sort")).toHaveValue("method.asc")
        await user.click(button("Back to the archive's order"))
        expect(search()).toBe("")
        expect(screen.getByLabelText("Sort")).toHaveFocus()
    })

    it("shows the same rows in the same order as the table under the same link", () => {
        const link = "/?thermo.sort=h298f.desc&thermo.status=approved&thermo.status=not_reviewed&thermo.level=mp2/ccpvdz"
        show(SPECS, link, { narrow: false })
        const fromTable = tableIds()
        cleanup()
        show(SPECS, link, { narrow: true })
        expect(fromTable.length).toBeGreaterThan(0)
        expect(listIds()).toEqual(fromTable)
        cleanup()
        const sorted = "/?thermo.sort=s298.asc"
        show([{ ref: "a", h: 1, s: 30 }, { ref: "b", h: 2, s: 10 }, { ref: "c", h: 3, s: 20 }], sorted, { narrow: false })
        const tableSorted = tableIds()
        cleanup()
        show([{ ref: "a", h: 1, s: 30 }, { ref: "b", h: 2, s: 10 }, { ref: "c", h: 3, s: 20 }], sorted, { narrow: true })
        expect(tableSorted).toEqual(["b", "c", "a"])
        expect(listIds()).toEqual(tableSorted)
    })

    it("says no record matches, with the way back, and keeps the Filter button", async () => {
        const user = userEvent.setup()
        show()
        await user.click(button("Filter"))
        await user.click(screen.getByRole("checkbox", { name: /^approved/ }))
        await user.click(within(screen.getByRole("group", { name: "Electronic structure program filter" })).getByRole("checkbox", { name: /^Gaussian/ }))
        await user.click(screen.getByRole("checkbox", { name: /^ccsdt\/ccpvtz/ }))
        expect(screen.queryAllByRole("article")).toHaveLength(0)
        expect(screen.getByText("No record matches these filters.")).toBeVisible()
        expect(button(/^Filter/)).toHaveTextContent("Filter (3)")
        await user.click(screen.getAllByRole("button", { name: "Clear all" })[0])
        expect(listIds()).toEqual(["t1", "t2", "t3", "t4"])
    })

    it("has no filter button or sort select without a table id", () => {
        show(SPECS, "/", { tableId: false })
        expect(articles()).toHaveLength(4)
        expect(screen.queryByRole("button", { name: /^Filter/ })).toBeNull()
        expect(screen.queryByLabelText("Sort")).toBeNull()
    })
})

describe("identical records and groups on the list", () => {
    const SAME: Spec[] = [{ ref: "d1", h: 10 }, { ref: "d2", h: 10 }, { ref: "d3", h: 10 }, { ref: "d4", h: 20 }]

    it("collapses identical records to one article, opens to its members and lands on a member by its anchor", async () => {
        const user = userEvent.setup()
        show(SAME)
        expect(articles()).toHaveLength(2)
        const toggle = screen.getByRole("button", { name: "3 identical records" })
        expect(toggle).toHaveAttribute("aria-expanded", "false")
        expect(listIds()).toEqual(["d4"])
        await user.click(toggle)
        expect(toggle).toHaveAttribute("aria-expanded", "true")
        expect(listIds()).toEqual(["d1", "d2", "d3", "d4"])
        expect(toggle.getAttribute("aria-controls")).toBe("thermo-d1 thermo-d2 thermo-d3")
    })

    it("names the More button of each collapsed row by its records, so two rows of the same size are told apart", () => {
        show([{ ref: "a1", h: 10 }, { ref: "a2", h: 10 }, { ref: "b1", h: 20 }, { ref: "b2", h: 20 }])
        expect(screen.getAllByRole("button", { name: /^\d+ identical records$/ })).toHaveLength(2)
        const names = screen.getAllByRole("button", { name: /^More about/ }).map((more) => more.getAttribute("aria-label"))
        expect(names).toEqual(["More about Thermo records 1 and 2", "More about Thermo records 3 and 4"])
        expect(new Set(names).size).toBe(2)
    })

    it("opens the collapsed article that holds the record a link points at", () => {
        matchWidth(true)
        render(
            <MemoryRouter initialEntries={["/#thermo-d2"]}>
                <NumbersTable
                    rows={SAME.map((spec) => thermoRow(record(spec)))} caption="Values" label="Values table" groupLabels={new Map()}
                    hrefs={() => ({ to: null, entryPath: null })} tableIds={{ thermo: "thermo" }} listComplete={{ thermo: true }}
                />
            </MemoryRouter>,
        )
        expect(document.getElementById("thermo-d2")).not.toBeNull()
        expect(document.getElementById("thermo-d2")?.tagName).toBe("ARTICLE")
    })

    it("groups by level with a heading, a count and the group's range, never a mean", () => {
        show(SPECS, "/?thermo.group=energy")
        expect(screen.getAllByRole("button", { name: /\d+ records?$/ }).map((heading) => heading.textContent)).toEqual(["▾ccsdt/ccpvtz · 2 records", "▾mp2/ccpvdz · 2 records"])
        const text = document.body.textContent ?? ""
        expect(text).toContain("Range in this group")
        const ranges = Array.from(document.querySelectorAll(".record-list-range")).map((range) => range.textContent)
        expect(ranges).toHaveLength(2)
        expect(ranges[1]).toMatch(/[-−]5\.00 to 30\.00/)
        expect(text).not.toMatch(/\b(mean|average|median|typical|best)\b/i)
        expect(listIds()).toEqual(["t1", "t3", "t2", "t4"])
    })

    it("hides a collapsed group's articles", async () => {
        const user = userEvent.setup()
        show(SPECS, "/?thermo.group=energy")
        await user.click(screen.getByRole("button", { name: /ccsdt.*2 records/ }))
        expect(listIds()).toEqual(["t2", "t4"])
    })
})

describe("the compact list and the list without a table id", () => {
    it("lists a short form without controls", () => {
        matchWidth(true)
        const rows = SPECS.map((spec) => thermoRow(record(spec)))
        render(
            <MemoryRouter>
                <NumbersTable rows={rows} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} compact />
            </MemoryRouter>,
        )
        expect(screen.queryByRole("table")).toBeNull()
        expect(articles()).toHaveLength(4)
        expect(screen.queryByLabelText("Sort")).toBeNull()
        expect(screen.getAllByRole("heading", { level: 5 })).not.toHaveLength(0)
    })

    it("keeps the layout controls of a list that has no table id", async () => {
        const user = userEvent.setup()
        show(SPECS, "/", { tableId: false })
        await user.selectOptions(screen.getByLabelText("Group by"), "Energy level")
        expect(screen.getAllByRole("button", { name: /\d+ records?$/ })).toHaveLength(2)
        expect(screen.queryByRole("radiogroup", { name: "Row height" })).toBeNull()
    })
})

describe("axe on the list", () => {
    async function violations(): Promise<string[]> {
        const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false }, region: { enabled: false }, "label-content-name-mismatch": { enabled: true } } })
        return result.violations.map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.html).join(" | ")}`)
    }

    it("has no violation in the default list, with More open, with the Filter panel open and when grouped", async () => {
        const user = userEvent.setup()
        show([{ ref: "d1", h: 10 }, { ref: "d2", h: 10 }, ...SPECS], "/?thermo.sort=h298f.asc")
        expect(await violations()).toEqual([])
        await user.click(screen.getByRole("button", { name: "2 identical records" }))
        await user.click(within(articles()[1]).getByRole("button", { name: /^More about/ }))
        expect(await violations()).toEqual([])
        await user.click(button("Filter"))
        expect(await violations()).toEqual([])
        await user.click(screen.getByRole("checkbox", { name: /^approved/ }))
        await user.click(within(screen.getByRole("group", { name: "Filters" })).getByRole("button", { name: /^Done/ }))
        cleanup()
        show(SPECS, "/?thermo.group=energy")
        expect(await violations()).toEqual([])
    })
})
