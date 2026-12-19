import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { StatmechRecord } from "../../api/statmechApi"
import type { ThermoRecord } from "../../api/thermoApi"
import { statmechRow, thermoRow, type NumberRow } from "../../domain/entryNumbers"
import { calculationMethod, programLabeler } from "../../domain/methodSummary"
import { NumbersTable } from "../NumbersTable"
import { MethodCell } from "./MethodCell"
import { MethodDetails } from "./MethodDetails"

afterEach(cleanup)

const lot = (ref: string, method: string, basis: string, extra: Record<string, unknown> = {}) => ({ method, basis, level_of_theory_ref: ref, display: `${method}/${basis}`, ...extra }) as LevelOfTheory
const dlpno = lot("lot_dlpno", "dlpno-ccsd(t)-f12", "cc-pvtz-f12", { aux_basis: "aug-cc-pVTZ/C", method_name: "DLPNO-CCSD(T)-F12", basis_name: "cc-pVTZ-F12" })
const wb97 = lot("lot_wb97", "wb97xd", "def2tzvp")
const b3lyp = lot("lot_b3", "b3lyp", "def2tzvp")
const hf = lot("lot_hf", "hf", "cc-pvtz-f12")
const arkane = { software_release_ref: "s_ark", software: "Arkane", version: "4.0.0" }
const arc = { workflow_tool_release_ref: "w_arc", workflow_tool: "ARC", version: "1.1.0" }

function thermo(extra: Record<string, unknown>): NumberRow {
    return thermoRow({
        thermo_ref: "thm_x", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 1,
        provenance: { software_release: arkane, workflow_tool_release: arc },
        ...extra,
    } as unknown as ThermoRecord)
}

function cell(row: NumberRow, name = "Thermo record 2") {
    render(
        <MemoryRouter>
            <MethodCell summary={row.method} recordName={name} label={programLabeler([row.method])} open={false} detailId="d" onToggle={() => {}} />
        </MemoryRouter>,
    )
    return screen.getByRole("button", { name: new RegExp(`^Method of ${name}:`) })
}
const lines = (button: HTMLElement) => [button.querySelector(".method-cell-levels")?.textContent, button.querySelector(".method-cell-programs")?.textContent]

const orcaEnergy = thermo({
    levels: { geometry: wb97, frequency: wb97, energy: dlpno, energy_source: "sp" },
    calculation_settings: [
        { role: "geometry", calculation_ref: "calc_opt", calculation_type: "opt" },
        { role: "frequency", calculation_ref: "calc_freq", calculation_type: "freq" },
        { role: "energy", calculation_ref: "calc_sp", calculation_type: "sp" },
    ],
    provenance: {
        primary_calculation: { calculation_ref: "calc_sp", calculation_type: "sp", geometry_validation_status: "ok", scf_stability_status: "ok", software: { software_release_ref: "s_orca", software: "ORCA", version: "6.0.0" } },
        software_release: arkane, workflow_tool_release: arc,
    },
})

describe("the method cell", () => {
    it("is one button named for its record, with no link inside it", () => {
        const button = cell(orcaEnergy)
        expect(button.querySelector("a")).toBeNull()
        expect(screen.getAllByRole("button")).toHaveLength(1)
    })

    it("is named by its record and its visible text together, so a spoken level activates it", () => {
        const button = cell(orcaEnergy)
        expect(button).not.toHaveAttribute("aria-label")
        const name = button.textContent ?? ""
        expect(name).toMatch(/^Method of Thermo record 2: /)
        expect(name).toContain(button.querySelector(".method-cell-levels")?.textContent ?? "never")
        expect(name).toContain(button.querySelector(".method-cell-programs")?.textContent ?? "never")
        expect(name).toMatch(/, details$/)
    })

    it("example 1: a different-program geometry. Energy and geometry on line 1, ORCA against energy only on line 2", () => {
        expect(lines(cell(orcaEnergy))).toEqual(["DLPNO-CCSD(T)-F12/cc-pVTZ-F12 // wb97xd/def2tzvp", "ORCA 6 │ Arkane 4 · ARC 1"])
    })

    it("example 3: one level throughout, its program, then the fitting program and tool", () => {
        const row = thermo({
            levels: { geometry: b3lyp, frequency: { ...b3lyp, spin_treatment: "unrestricted" }, energy: b3lyp, energy_source: "opt" },
            calculation_settings: [{ role: "geometry", calculation_ref: "c_opt" }, { role: "energy", calculation_ref: "c_opt" }],
            provenance: { primary_calculation: { calculation_ref: "c_opt", calculation_type: "opt", geometry_validation_status: "ok", scf_stability_status: "ok", software: { software_release_ref: "s_g", software: "Gaussian", version: "16" } }, software_release: arkane, workflow_tool_release: arc },
        })
        expect(lines(cell(row, "Thermo record 1"))).toEqual(["b3lyp/def2tzvp", "Gaussian 16 │ Arkane 4 · ARC 1"])
    })

    it("example 4: a statmech record with no electronic-structure program names only the fitting program and the tool", () => {
        const row = statmechRow({
            statmech: { statmech_ref: "stm_h", scientific_origin: "computed", created_at: "x", review: { status: "not_reviewed" } },
            software_release: arkane, workflow_tool_release: arc,
            levels: { geometry: hf, frequency: hf, energy: hf, energy_source: "opt" },
            evidence_summary: {}, available_sections: {},
        } as unknown as StatmechRecord)
        expect(lines(cell(row, "Statistical mechanics record 3"))).toEqual(["hf/cc-pvtz-f12", "│ Arkane 4 · ARC 1"])
    })

    it("example 5: a program with no version prints its name only, and the details say the version is not recorded", () => {
        const row = statmechRow({
            statmech: { statmech_ref: "stm_m", scientific_origin: "computed", created_at: "x", review: { status: "not_reviewed" } },
            levels: { geometry: hf, frequency: hf, energy: hf, energy_source: "sp" },
            source_calculations: [{ role: "sp", calculation_ref: "calc_m", calculation_type: "sp", level_of_theory: hf, software_release: { software_release_ref: "s_m", software: "Molpro", version: null } }],
            evidence_summary: {}, available_sections: {},
        } as unknown as StatmechRecord)
        expect(lines(cell(row, "Statistical mechanics record"))).toEqual(["hf/cc-pvtz-f12", "Molpro"])
        cleanup()
        render(<MemoryRouter><MethodDetails summary={row.method} recordName="Statistical mechanics record" /></MemoryRouter>)
        expect(screen.getByText("Molpro (version not recorded)")).toBeVisible()
    })

    it("prints a qualifier inline only where it tells two levels of one table apart", () => {
        const plain = thermo({ levels: { geometry: b3lyp, frequency: b3lyp, energy: b3lyp } })
        expect(lines(cell(plain))[0]).toBe("b3lyp/def2tzvp")
    })
})

describe("the method details", () => {
    function details(row: NumberRow) {
        render(<MemoryRouter><MethodDetails summary={row.method} recordName="Thermo record 2" /></MemoryRouter>)
    }

    it("lists role, level, qualifiers, program and where each comes from, with the full version", () => {
        details(orcaEnergy)
        const table = screen.getByRole("table")
        expect(within(table).getAllByRole("columnheader").map((head) => head.textContent)).toEqual(["Role", "Level", "Qualifiers", "Program", "From"])
        const energy = within(table).getByRole("row", { name: /^Energy/ })
        expect(energy).toHaveTextContent("ORCA 6.0.0")
        expect(energy).toHaveTextContent("aux aug-cc-pVTZ/C")
        expect(energy).not.toHaveTextContent("deposited as")
        expect(within(energy).getByRole("link", { name: "Single-point calculation" })).toHaveAttribute("href", "/calculations/calc_sp")
        expect(within(energy).getByRole("link", { name: /DLPNO-CCSD\(T\)-F12\/cc-pVTZ-F12/ })).toHaveAttribute("href", "/methods/lot_dlpno")
        const geometry = within(table).getByRole("row", { name: /^Geometry/ })
        expect(geometry).toHaveTextContent("program not on this record")
        expect(geometry).toHaveTextContent("none stated")
        expect(within(geometry).getByRole("link", { name: "Optimisation calculation" })).toHaveAttribute("href", "/calculations/calc_opt")
        expect(screen.getByText(/Fitted with/)).toHaveTextContent("Fitted with Arkane 4.0.0. Workflow tool ARC 1.1.0.")
    })

    it("shows the deposited spelling only where it differs from the catalogue spelling by more than letter case", () => {
        const renamed = lot("lot_ren", "wb97x-d3", "def2tzvp", { method_name: "ωB97X-D3", basis_name: "def2-TZVP" })
        details(thermo({ levels: { geometry: wb97, frequency: wb97, energy: renamed, energy_source: "sp" }, calculation_settings: null }))
        expect(screen.getByRole("row", { name: /^Energy/ })).toHaveTextContent("deposited as wb97x-d3/def2tzvp")
        expect(screen.getByRole("row", { name: /^Geometry/ })).not.toHaveTextContent("deposited as")
    })

    it("never shows ORCA against the geometry or frequency role, nor Arkane or ARC against a level", () => {
        details(orcaEnergy)
        for (const role of [/^Geometry/, /^Frequencies/]) {
            const row = within(screen.getByRole("table")).getByRole("row", { name: role })
            expect(row).not.toHaveTextContent(/ORCA|Arkane|ARC/)
        }
    })

    it("says where a calculation is not on the record", () => {
        details(thermo({ levels: { geometry: wb97, frequency: wb97, energy: wb97 }, calculation_settings: null }))
        expect(within(screen.getByRole("row", { name: /^Energy/ })).getByText("not on this record")).toBeVisible()
    })
})

describe("the method column in a table", () => {
    it("opens its details from the table row", async () => {
        const user = userEvent.setup()
        render(
            <MemoryRouter>
                <NumbersTable rows={[orcaEnergy]} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} />
            </MemoryRouter>,
        )
        await user.click(screen.getByRole("button", { name: /^Method of Thermo record:/ }))
        expect(screen.getByRole("group", { name: "Method of Thermo record" })).toBeVisible()
    })
})

describe("the details of one calculation", () => {
    it("name its level and program and leave out the fitting program and the workflow tool", () => {
        const summary = calculationMethod({ ref: "calc_1", type: "sp", level: wb97, programName: "Gaussian", programVersion: "16" })
        render(<MemoryRouter><MethodDetails summary={summary} recordName="Single-point energy" /></MemoryRouter>)
        const row = within(screen.getByRole("table")).getByRole("row", { name: /^Single-point/ })
        expect(row).toHaveTextContent("Gaussian 16")
        expect(row).toHaveTextContent("wb97xd/def2tzvp")
        expect(screen.getByRole("group", { name: "Method of Single-point energy" })).not.toHaveTextContent(/Fitting program|Workflow tool/)
    })
})
