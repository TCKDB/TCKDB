import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import type { ConformerProjection } from "../api/speciesEntryApi"
import type { SpeciesCalculationEnergyRecord } from "../api/speciesCalculationsApi"
import type { SinglePointsState } from "../hooks/useSpeciesSinglePoints"
import { ConformerSinglePointTab } from "./ConformerSinglePointTab"

afterEach(() => cleanup())

function conformer(observations: ConformerProjection["observations"]): ConformerProjection {
    return {
        conformer_group: { conformer_group_ref: "cg_one", label: "conformer_1" },
        observations_summary: { total: (observations ?? []).length },
        evidence_summary: {
            calculation_count: 1, optimization_chain_count: 1, geometry_count: 1,
            evidence_coverage: { opt: 1, freq: 1, sp: 1 }, levels_of_theory: {},
        },
        observations, calculations: [], geometries: [],
    } as unknown as ConformerProjection
}

function page(observations: ConformerProjection["observations"], spEnergies: SpeciesCalculationEnergyRecord[] = [], state?: SinglePointsState) {
    return render(
        <MemoryRouter>
            <ConformerSinglePointTab conformer={conformer(observations)} spEnergies={state ?? { status: "ready", records: spEnergies, capped: false }} />
        </MemoryRouter>,
    )
}

// A cell's own DOM row -- lets an assertion bind a value to the OBSERVATION
// it belongs to, not just assert the value appears somewhere on the page.
const OBSERVATION_LINK = /^Conformer observation: Observation \d+$|^Observation \d+$/

function rowFor(observationRef: string): HTMLElement {
    const cell = document.querySelector(`a[href="/conformer-observations/${observationRef}"]`)
    if (!cell) throw new Error(`no observation link for ${observationRef}`)
    return cell.closest("tr") as HTMLElement
}

describe("ConformerSinglePointTab", () => {
    it("renders one table, not one card per observation -- observation/calculation/energy/level of theory/software columns", async () => {
        page([{
            conformer_observation: { conformer_observation_ref: "co_1" },
            calculations: [{ calculation_ref: "calc_sp_1", type: "sp", level_of_theory: { method: "b3lyp", basis: "def2tzvp" }, software_release: { software: "Gaussian" } }],
        }] as unknown as ConformerProjection["observations"], [
            { calculation: { calculation_ref: "calc_sp_1", calculation_type: "sp" }, energy: { energy_hartree: -78.623756, energy_kind: "electronic_energy" } },
        ])

        const table = await screen.findByRole("table", { name: "Single-point energies" })
        expect(table).toHaveClass("record-table")
        const headers = within(table).getAllByRole("columnheader").map((cell) => cell.textContent)
        expect(headers).toEqual(["Observation", "Calculation", "Energy (hartree)", "Method", "Tool", "Review"])

        const row = rowFor("co_1")
        const calculationLink = within(row).getByRole("link", { name: "Calculation 1" })
        expect(calculationLink).toBeVisible()
        expect(calculationLink).toHaveAttribute("href", "/calculations/calc_sp_1")
        expect(row.textContent).not.toMatch(/co_1|calc_sp_1/)
        expect(within(row).getByText("-78.623756")).toBeVisible()
        // The level and the program are in the method cell; nothing says hartree in the cell itself.
        const method = within(row).getByRole("button", { name: /^Method of Calculation 1:/ })
        expect(method.querySelector(".method-cell-levels")).toHaveTextContent("b3lyp/def2tzvp")
        expect(method.querySelector(".method-cell-programs")).toHaveTextContent("Gaussian")
        expect(row.textContent).not.toMatch(/hartree/)
    })

    it("names the workflow tool in its own column and the review in another, and keeps the tool out of the method cell", async () => {
        page([{
            conformer_observation: { conformer_observation_ref: "co_1" },
            calculations: [{
                calculation_ref: "calc_sp_1", type: "sp", level_of_theory: { method: "b3lyp", basis: "def2tzvp" }, software_release: { software: "ORCA", version: "6.0.0" },
                workflow_tool_release: { workflow_tool: "ARC", version: "1.1.0" }, review: { status: "approved" },
            }],
        }] as unknown as ConformerProjection["observations"], [])
        const row = rowFor("co_1")
        const cells = [...row.querySelectorAll("th, td")].map((cell) => cell.textContent ?? "")
        expect(cells[4]).toBe("ARC 1.1.0")
        expect(cells[5]).toMatch(/approved/i)
        expect(within(row).getByRole("button", { name: /^Method of/ })).not.toHaveTextContent("ARC")
    })

    it("keeps an observation with NO single-point calculation as its own row, rather than dropping it", async () => {
        page([
            {
                conformer_observation: { conformer_observation_ref: "co_1" },
                calculations: [{ calculation_ref: "calc_sp_1", type: "sp" }],
            },
            {
                conformer_observation: { conformer_observation_ref: "co_2" },
                calculations: [{ calculation_ref: "calc_opt_2", type: "opt" }],
            },
        ] as unknown as ConformerProjection["observations"])

        expect(await screen.findAllByRole("link", { name: OBSERVATION_LINK })).toHaveLength(2)
        const emptyRow = rowFor("co_2")
        expect(within(emptyRow).getByText("no single-point calculation recorded")).toBeVisible()
        expect(within(emptyRow).queryByRole("link", { name: /^Calculation \d$/ })).not.toBeInTheDocument()
    })

    it("gives an observation with TWO single-point calculations two rows, never merging them", async () => {
        page([{
            conformer_observation: { conformer_observation_ref: "co_1" },
            calculations: [
                { calculation_ref: "calc_sp_1", type: "sp" },
                { calculation_ref: "calc_sp_2", type: "sp" },
            ],
        }] as unknown as ConformerProjection["observations"])

        const rows = (await screen.findAllByRole("link", { name: OBSERVATION_LINK })).map((link) => link.closest("tr"))
        expect(rows).toHaveLength(2)
        const calculationLinks = screen.getAllByRole("link", { name: /^Calculation \d$/ })
        expect(calculationLinks.map((link) => link.getAttribute("href"))).toEqual(["/calculations/calc_sp_1", "/calculations/calc_sp_2"])
        expect(calculationLinks.map((link) => link.textContent)).toEqual(["Calculation 1", "Calculation 2"])
        expect((await screen.findAllByRole("link", { name: OBSERVATION_LINK })).map((link) => link.textContent)).toEqual(["Observation 1", "Observation 1"])
    })

    it("tells the rows apart by visible words: each observation and each calculation has its own number", async () => {
        page([
            { conformer_observation: { conformer_observation_ref: "co_1" }, calculations: [{ calculation_ref: "calc_sp_1", type: "sp" }] },
            { conformer_observation: { conformer_observation_ref: "co_2" }, calculations: [{ calculation_ref: "calc_sp_2", type: "sp" }] },
        ] as unknown as ConformerProjection["observations"])
        const observationTexts = (await screen.findAllByRole("link", { name: OBSERVATION_LINK })).map((link) => link.textContent)
        const calculationTexts = screen.getAllByRole("link", { name: /^Calculation \d$/ }).map((link) => link.textContent)
        expect(observationTexts).toEqual(["Observation 1", "Observation 2"])
        expect(calculationTexts).toEqual(["Calculation 1", "Calculation 2"])
    })

    it("shows 'not recorded' for a calculation ref with no matching energy record, without dropping the row", async () => {
        page([{
            conformer_observation: { conformer_observation_ref: "co_1" },
            calculations: [{ calculation_ref: "calc_sp_missing", type: "sp" }],
        }] as unknown as ConformerProjection["observations"], [])

        const row = rowFor("co_1")
        expect(await within(row).findByRole("link", { name: "Calculation 1" })).toBeVisible()
        // Scoped to the Energy cell specifically -- the level-of-theory and
        // software cells ALSO say "not recorded" for this bare fixture, so
        // a bare `getByText` here would match three cells, not one.
        expect(within(row).getByText("not recorded")).toBeVisible()
    })

    it("has ONE unit choice for the whole table, in the toolbar, and switching it converts every row and the header together", async () => {
        const user = userEvent.setup()
        page([
            {
                conformer_observation: { conformer_observation_ref: "co_1" },
                calculations: [{ calculation_ref: "calc_sp_1", type: "sp" }],
            },
            {
                conformer_observation: { conformer_observation_ref: "co_2" },
                calculations: [{ calculation_ref: "calc_sp_2", type: "sp" }],
            },
        ] as unknown as ConformerProjection["observations"], [
            { calculation: { calculation_ref: "calc_sp_1", calculation_type: "sp" }, energy: { energy_hartree: -1, energy_kind: "electronic_energy" } },
            { calculation: { calculation_ref: "calc_sp_2", calculation_type: "sp" }, energy: { energy_hartree: -2, energy_kind: "electronic_energy" } },
        ])

        await screen.findAllByRole("link", { name: OBSERVATION_LINK })
        // Exactly one group of unit choices on the page, not one per row.
        expect(screen.getAllByRole("group", { name: "Unit" })).toHaveLength(1)
        expect(screen.queryByRole("group", { name: /Energy display unit/ })).toBeNull()

        await user.click(screen.getByRole("radio", { name: "eV" }))
        expect(within(rowFor("co_1")).getByText("-27.2114")).toBeVisible()
        expect(within(rowFor("co_2")).getByText("-54.4228")).toBeVisible()
        expect(screen.getByRole("columnheader", { name: /^Energy\s*\(eV\)/ })).toBeVisible()
        await user.click(screen.getByRole("radio", { name: "kJ/mol" }))
        expect(within(rowFor("co_1")).getByText("-2625.50")).toBeVisible()
        expect(screen.getByRole("columnheader", { name: /^Energy\s*\(kJ\/mol\)/ })).toBeVisible()
        // Switching away and back reproduces the exact original string: every render recomputes from the stored hartree value.
        await user.click(screen.getByRole("radio", { name: "hartree" }))
        expect(within(rowFor("co_1")).getByText("-1.000000")).toBeVisible()
    })

    it("does not repeat the hartree/conversion-rule sentence under the energy toggle", async () => {
        page([{
            conformer_observation: { conformer_observation_ref: "co_1" },
            calculations: [{ calculation_ref: "calc_sp_1", type: "sp" }],
        }] as unknown as ConformerProjection["observations"], [
            { calculation: { calculation_ref: "calc_sp_1", calculation_type: "sp" }, energy: { energy_hartree: -76.5, energy_kind: "electronic_energy" } },
        ])
        await screen.findByRole("link", { name: "Calculation 1" })
        expect(screen.queryByText(/Always stored in hartree/)).not.toBeInTheDocument()
        // The unit still carries on the displayed value regardless.
        expect(screen.getByText("-76.500000")).toBeVisible()
        expect(document.querySelector("thead th.record-table-num")?.textContent).toBe("Energy (hartree)")
    })

    const oneObservation = [{
        conformer_observation: { conformer_observation_ref: "co_1" },
        calculations: [{ calculation_ref: "calc_sp_1", type: "sp", level_of_theory: { method: "b3lyp", basis: "def2tzvp" }, software_release: { software: "Gaussian" } }],
    }] as unknown as ConformerProjection["observations"]

    it("says the energies are still being read while they load, so 'not recorded' is not shown as a finding", () => {
        page(oneObservation, [], { status: "loading" })
        expect(screen.getByText(/still being read from the archive/)).toBeVisible()
    })

    it("says so when the walk hit its page cap, so an unread energy is not presented as missing from the archive", () => {
        page(oneObservation, [], { status: "ready", records: [], capped: true })
        expect(screen.getByText(/more single-point energies than this page reads/)).toBeVisible()
    })

    it("makes neither statement when every energy was read", () => {
        page(oneObservation, [])
        expect(screen.queryByText(/still being read/)).not.toBeInTheDocument()
        expect(screen.queryByText(/more single-point energies than this page reads/)).not.toBeInTheDocument()
    })
})
