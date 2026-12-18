import { describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../api/scientificSchemas"
import type { StatmechRecord } from "../api/statmechApi"
import type { ThermoRecord } from "../api/thermoApi"
import type { TransportRecord } from "../api/transportApi"
import { statmechRow, thermoRow, transportRow } from "./entryNumbers"
import { calculationMethod, calculationMethodFromWire, depositedAs, familyToken, levelFamily, methodFingerprint, programLabeler, programLine, shortLine, versionOptionLabel, versionToken, type MethodSummary } from "./methodSummary"

const lot = (ref: string, method: string, basis: string, extra: Record<string, unknown> = {}): LevelOfTheory => ({
    method, basis, display: `${method}/${basis}`, level_of_theory_ref: ref, ...extra,
}) as LevelOfTheory
const orcaSp = lot("lot_sp", "dlpno-ccsd(t)-f12", "cc-pvtz-f12")
const gauss = lot("lot_geo", "wb97xd", "def2tzvp")
const arkane = { software_release_ref: "srel_ark", software: "Arkane", version: "4.0.0" }
const arc = { workflow_tool_release_ref: "wrel_arc", workflow_tool: "ARC", version: "1.1.0" }
const orca = { software_release_ref: "srel_orca", software: "ORCA", version: "6.0.0" }
const g16 = { software_release_ref: "srel_g16", software: "Gaussian", version: "16" }

function thermo(extra: Record<string, unknown> = {}): ThermoRecord {
    return {
        thermo_ref: "thm_x", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 1,
        levels: { geometry: gauss, frequency: gauss, energy: orcaSp, energy_source: "sp" },
        calculation_settings: [
            { role: "geometry", calculation_ref: "calc_opt", calculation_type: "opt" },
            { role: "frequency", calculation_ref: "calc_freq", calculation_type: "freq" },
            { role: "energy", calculation_ref: "calc_sp", calculation_type: "sp" },
        ],
        provenance: {
            primary_calculation: { calculation_ref: "calc_sp", calculation_type: "sp", geometry_validation_status: "ok", scf_stability_status: "ok", software: orca },
            software_release: arkane, workflow_tool_release: arc,
        },
        ...extra,
    } as unknown as ThermoRecord
}

const method = (record: ThermoRecord): MethodSummary => thermoRow(record).method
const role = (summary: MethodSummary, name: string) => summary.roles.find((candidate) => candidate.role === name)

describe("thermo method: a program belongs to the role it ran in", () => {
    it("ties the primary calculation's program to the energy role and says the geometry program is not on the record", () => {
        const summary = method(thermo())
        expect(role(summary, "energy")?.program).toMatchObject({ name: "ORCA", version: "6.0.0" })
        expect(role(summary, "energy")?.programState).toBe("recorded")
        expect(role(summary, "geometry")?.program).toBeNull()
        expect(role(summary, "geometry")?.programState).toBe("not_on_record")
        expect(role(summary, "frequency")?.programState).toBe("not_on_record")
    })

    it("keeps the fitting program and the workflow tool off every level", () => {
        const summary = method(thermo())
        expect(summary.fitting).toMatchObject({ name: "Arkane", version: "4.0.0" })
        expect(summary.tool).toMatchObject({ name: "ARC", version: "1.1.0" })
        for (const item of summary.roles) expect(["Arkane", "ARC"]).not.toContain(item.program?.name)
    })

    it("never fills a role's program from the primary calculation when the calculations differ", () => {
        const summary = method(thermo({ calculation_settings: [{ role: "energy", calculation_ref: "calc_other", calculation_type: "sp" }] }))
        expect(role(summary, "energy")?.programState).toBe("not_on_record")
    })

    it("reads per-role software from the raw record levels, ahead of the primary calculation", () => {
        const record = thermo({
            levels: {
                geometry: gauss, frequency: gauss, energy: orcaSp, energy_source: "sp",
                geometry_software_release: g16, frequency_software_release: g16, energy_software_release: { ...orca, version: "6.1.0" },
            },
        })
        const summary = method(record)
        expect(role(summary, "geometry")?.program).toMatchObject({ name: "Gaussian", version: "16", ref: "srel_g16" })
        expect(role(summary, "frequency")?.program).toMatchObject({ name: "Gaussian" })
        expect(role(summary, "energy")?.program).toMatchObject({ name: "ORCA", version: "6.1.0" })
        expect(programLine(summary, programLabeler([summary]))).toBe("ORCA 6 · Gaussian 16 │ Arkane 4 · ARC 1")
    })

    it("reads the program of a source calculation by role when the response carries them", () => {
        const record = thermo({
            levels: null, calculation_settings: null,
            source_calculations: [
                { role: "opt", calculation_ref: "c1", level_of_theory: gauss, software_release: g16 },
                { role: "sp", calculation_ref: "c2", level_of_theory: orcaSp, software_release: orca },
            ],
            provenance: { software_release: arkane },
        })
        const summary = method(record)
        expect(role(summary, "geometry")?.program).toMatchObject({ name: "Gaussian" })
        expect(role(summary, "energy")?.program).toMatchObject({ name: "ORCA" })
    })

    it("records where each role's calculation is, when the record links it", () => {
        const summary = method(thermo())
        expect(role(summary, "energy")).toMatchObject({ calculationRef: "calc_sp", calculationType: "sp" })
        expect(role(summary, "geometry")).toMatchObject({ calculationRef: "calc_opt", calculationType: "opt" })
    })
})

describe("statmech and transport methods", () => {
    const statmech = (extra: Record<string, unknown> = {}): StatmechRecord => ({
        statmech: { statmech_ref: "stm_x", scientific_origin: "computed", created_at: "x", review: { status: "not_reviewed" } },
        software_release: arkane, workflow_tool_release: arc,
        levels: { geometry: gauss, frequency: gauss, energy: orcaSp, energy_source: "sp" },
        evidence_summary: {}, available_sections: {},
        ...extra,
    }) as unknown as StatmechRecord

    it("names no electronic-structure program when the response carries none; Arkane is the fitting program", () => {
        const summary = statmechRow(statmech()).method
        expect(summary.roles.every((item) => item.programState === "not_on_record")).toBe(true)
        expect(summary.fitting).toMatchObject({ name: "Arkane" })
        expect(programLine(summary, programLabeler([summary]))).toBe("│ Arkane 4 · ARC 1")
    })

    it("takes per-role programs from source calculations by their role", () => {
        const summary = statmechRow(statmech({
            source_calculations: [
                { role: "opt", calculation_ref: "c1", calculation_type: "opt", level_of_theory: gauss, software_release: g16 },
                { role: "freq", calculation_ref: "c2", calculation_type: "freq", level_of_theory: gauss, software_release: g16 },
                { role: "sp", calculation_ref: "c3", calculation_type: "sp", level_of_theory: orcaSp, software_release: orca },
            ],
        })).method
        expect(role(summary, "geometry")?.program).toMatchObject({ name: "Gaussian" })
        expect(role(summary, "energy")?.program).toMatchObject({ name: "ORCA" })
        expect(role(summary, "energy")).toMatchObject({ calculationRef: "c3", calculationType: "sp" })
    })

    it("keeps transport roles under their own role words, each with its calculation's program", () => {
        const record = {
            transport: { transport_ref: "trn_1", scientific_origin: "computed", created_at: "x", review: { status: "not_reviewed" } },
            software_release: null,
            source_calculations: [
                { role: "dipole", calculation_ref: "c1", calculation_type: "sp", level_of_theory: orcaSp, software_release: orca },
                { role: "polarizability", calculation_ref: "c2", calculation_type: "sp", level_of_theory: gauss, software_release: g16 },
            ],
        } as unknown as TransportRecord
        const summary = transportRow(record).method
        expect(summary.roles.map((item) => item.role)).toEqual(["dipole", "polarizability"])
        expect(summary.roles.map((item) => item.program?.name)).toEqual(["ORCA", "Gaussian"])
        expect(shortLine(summary)).toBe("dlpno-ccsd(t)-f12/cc-pvtz-f12 (dipole) · wb97xd/def2tzvp (polarizability)")
    })
})

describe("shortLine", () => {
    it("is one level when all three stages share it", () => {
        const level = lot("lot_a", "b3lyp", "def2tzvp")
        expect(shortLine(method(thermo({ levels: { geometry: level, frequency: level, energy: level, energy_source: "opt" } })))).toBe("b3lyp/def2tzvp")
    })

    it("joins energy and geometry with // only when they differ", () => {
        expect(shortLine(method(thermo()))).toBe("dlpno-ccsd(t)-f12/cc-pvtz-f12 // wb97xd/def2tzvp")
    })

    it("adds the frequency level only when it differs from the geometry level in method or basis", () => {
        const spinOnly = { ...gauss, spin_treatment: "unrestricted" } as LevelOfTheory
        expect(shortLine(method(thermo({ levels: { geometry: gauss, frequency: spinOnly, energy: orcaSp } })))).toBe("dlpno-ccsd(t)-f12/cc-pvtz-f12 // wb97xd/def2tzvp")
        const other = lot("lot_f", "b3lyp", "6-31gd")
        expect(shortLine(method(thermo({ levels: { geometry: gauss, frequency: other, energy: orcaSp } })))).toBe("dlpno-ccsd(t)-f12/cc-pvtz-f12 // wb97xd/def2tzvp (freq: b3lyp/6-31gd)")
    })

    it("puts the stages recorded in brackets when fewer than three are", () => {
        expect(shortLine(method(thermo({ levels: { geometry: gauss, energy: orcaSp } }))))
            .toBe("dlpno-ccsd(t)-f12/cc-pvtz-f12 (energy) · wb97xd/def2tzvp (geometry)")
    })

    it("says the stage is not recorded when one provenance level stands in for all three", () => {
        const record = thermo({ levels: null, calculation_settings: null, provenance: { level_of_theory: gauss, software_release: arkane } })
        const summary = method(record)
        expect(summary.levelsFromProvenance).toBe(true)
        expect(shortLine(summary)).toBe("wb97xd/def2tzvp (stage not recorded)")
    })

    it("lets a composite recipe's name stand for its level", () => {
        const composite = lot("lot_cbs", "cbs-qb3", "", { composite_scheme: { composite_scheme_ref: "cs_1", kind: "recipe", name: "CBS-QB3" } })
        const summary = method(thermo({ levels: { geometry: gauss, frequency: gauss, energy: composite, energy_source: "composite" } }))
        expect(summary.composite).toEqual({ name: "CBS-QB3", ref: "cs_1" })
        expect(shortLine(summary)).toBe("CBS-QB3 // wb97xd/def2tzvp")
    })

    it("uses catalogue names when the level carries them and the stored spelling otherwise", () => {
        const named = lot("lot_n", "wb97xd", "def2tzvp", { method_name: "ωB97X-D", basis_name: "def2-TZVP" })
        const summary = method(thermo({ levels: { geometry: named, frequency: named, energy: orcaSp } }))
        expect(shortLine(summary)).toBe("dlpno-ccsd(t)-f12/cc-pvtz-f12 // ωB97X-D/def2-TZVP")
    })

    it("says no level was recorded for a record without levels", () => {
        expect(shortLine(method(thermo({ levels: null, calculation_settings: null, provenance: {} })))).toBe("No level of theory recorded")
    })
})

describe("programLabeler", () => {
    const summaryOf = (...programs: { name: string; version: string | null }[]): MethodSummary => ({
        roles: programs.map((program, index) => ({ role: ["energy", "geometry", "frequency"][index], level: gauss, program: { ...program, ref: null }, programState: "recorded", calculationRef: null, calculationType: null })),
        fitting: null, tool: null, composite: null, levelsFromProvenance: false, energySource: null, style: "stages",
    })
    const label = (summaries: MethodSummary[], name: string, version: string | null) => programLabeler(summaries)({ name, version, ref: null })

    it("prints the name and the major version", () => {
        const all = [summaryOf({ name: "ORCA", version: "6.0.0" })]
        expect(label(all, "ORCA", "6.0.0")).toBe("ORCA 6")
        expect(label(all, "ORCA", "ORCA 6.0.0")).toBe("ORCA 6")
    })

    it("widens only where two programs of one name and major differ inside the major", () => {
        const all = [summaryOf({ name: "ORCA", version: "6.0" }), summaryOf({ name: "ORCA", version: "6.1" }), summaryOf({ name: "Gaussian", version: "16" })]
        expect(label(all, "ORCA", "6.0")).toBe("ORCA 6.0")
        expect(label(all, "ORCA", "6.1")).toBe("ORCA 6.1")
        expect(label(all, "Gaussian", "16")).toBe("Gaussian 16")
    })

    it("prints up to the first part that differs, not the full version", () => {
        const all = [summaryOf({ name: "ORCA", version: "6.0.0" }), summaryOf({ name: "ORCA", version: "6.1.0" }), summaryOf({ name: "Arkane", version: "4.0.0" }), summaryOf({ name: "Arkane", version: "4.0.2" })]
        expect(label(all, "ORCA", "6.0.0")).toBe("ORCA 6.0")
        expect(label(all, "ORCA", "6.1.0")).toBe("ORCA 6.1")
        expect(label(all, "Arkane", "4.0.0")).toBe("Arkane 4.0.0")
        expect(label(all, "Arkane", "4.0.2")).toBe("Arkane 4.0.2")
    })

    it("treats 6, 6.0 and 6.0.0 as one version", () => {
        const all = [summaryOf({ name: "ORCA", version: "6.0.0" }), summaryOf({ name: "ORCA", version: "6" })]
        expect(label(all, "ORCA", "6.0.0")).toBe("ORCA 6")
    })

    it("keeps a year, prints a missing version as the name, and a version with no leading number whole", () => {
        const all = [summaryOf({ name: "Molpro", version: "2022.1" }), summaryOf({ name: "Mystery", version: null }), summaryOf({ name: "Odd", version: "rev-b" })]
        expect(label(all, "Molpro", "2022.1")).toBe("Molpro 2022")
        expect(label(all, "Mystery", null)).toBe("Mystery")
        expect(label(all, "Odd", "rev-b")).toBe("Odd rev-b")
    })
})

describe("methodFingerprint", () => {
    const base = () => methodFingerprint(method(thermo()))
    const withProvenance = (patch: Record<string, unknown>) => thermo({
        provenance: { primary_calculation: { calculation_ref: "calc_sp", calculation_type: "sp", geometry_validation_status: "ok", scf_stability_status: "ok", software: orca }, software_release: arkane, workflow_tool_release: arc, ...patch },
    })

    it("is equal for records whose levels and programs match, whatever calculations they cite", () => {
        const other = thermo({
            calculation_settings: [
                { role: "geometry", calculation_ref: "calc_opt_2", calculation_type: "opt" },
                { role: "energy", calculation_ref: "calc_sp", calculation_type: "sp" },
            ],
        })
        expect(methodFingerprint(method(other))).toBe(base())
    })

    it("differs when only the fitting program's full version differs", () => {
        expect(methodFingerprint(method(withProvenance({ software_release: { ...arkane, version: "3.2.0" } })))).not.toBe(base())
        expect(methodFingerprint(method(withProvenance({ software_release: { ...arkane, version: "4.0.1" } })))).not.toBe(base())
    })

    it("differs when only the workflow tool differs", () => {
        expect(methodFingerprint(method(withProvenance({ workflow_tool_release: null })))).not.toBe(base())
        expect(methodFingerprint(method(withProvenance({ workflow_tool_release: { ...arc, workflow_tool: "T3" } })))).not.toBe(base())
    })

    it("differs when only one role's program differs", () => {
        expect(methodFingerprint(method(withProvenance({ primary_calculation: { calculation_ref: "calc_sp", calculation_type: "sp", geometry_validation_status: "ok", scf_stability_status: "ok", software: g16 } })))).not.toBe(base())
        const geometryOnly = thermo({ levels: { geometry: gauss, frequency: gauss, energy: orcaSp, energy_source: "sp", geometry_software_release: g16 } })
        expect(methodFingerprint(method(geometryOnly))).not.toBe(base())
    })

    it("differs when only a level qualifier differs, for a level with no ref", () => {
        // A level without a ref is told apart by its qualifiers; one with a ref is that ref.
        const noRef = (extra: Record<string, unknown>) => ({ ...lot("x", "ccsd(t)", "cc-pvtz", extra), level_of_theory_ref: undefined }) as LevelOfTheory
        const a = thermo({ levels: { geometry: gauss, frequency: gauss, energy: noRef({}), energy_source: "sp" } })
        const b = thermo({ levels: { geometry: gauss, frequency: gauss, energy: noRef({ core_treatment: "frozen_core" }), energy_source: "sp" } })
        expect(methodFingerprint(method(a))).not.toBe(methodFingerprint(method(b)))
    })

    it("differs when only the composite recipe differs", () => {
        const recipe = lot("lot_sp", "cbs-qb3", "", { composite_scheme: { name: "CBS-QB3", composite_scheme_ref: "cs_1" } })
        const record = thermo({ levels: { geometry: gauss, frequency: gauss, energy: recipe, energy_source: "composite" } })
        expect(methodFingerprint(method(record))).not.toBe(base())
    })

    it("says a program that is not on the record differently from one that is", () => {
        const none = thermo({ provenance: { primary_calculation: null, software_release: arkane, workflow_tool_release: arc } })
        expect(methodFingerprint(method(none))).not.toBe(base())
    })
})

describe("the version helpers", () => {
    const program = (name: string, version: string | null) => ({ name, version, ref: null })

    it("keys a program by name and bare version, so one version spelled two ways is one token and two programs never merge", () => {
        expect(versionToken(program("ORCA", "6.0.0"))).toBe("ORCA 6")
        expect(versionToken(program("ORCA", "6.0.0"))).toBe(versionToken(program("ORCA", "6")))
        expect(versionToken(program("ORCA", "ORCA 6.0.0"))).toBe(versionToken(program("ORCA", "6")))
        expect(versionToken(program("ORCA", "6.1"))).not.toBe(versionToken(program("Q-Chem", "6.1")))
        expect(versionToken(program("ORCA", "6.1"))).not.toBe(versionToken(program("ORCA", "6.0.1")))
        expect(versionToken(program("ORCA", null))).not.toBe(versionToken(program("ORCA", "6")))
        expect(versionToken(program("ORCA", ""))).toBe(versionToken(program("ORCA", null)))
    })

    it("words a release with a version as the program and its version, and one without by saying so", () => {
        expect(versionOptionLabel(program("Q-Chem", "6.1"))).toBe("Q-Chem 6.1")
        expect(versionOptionLabel(program("Arkane", "4.0.0"))).toBe("Arkane 4")
        expect(versionOptionLabel(program("Gaussian", "Gaussian 16"))).toBe("Gaussian 16")
        expect(versionOptionLabel(program("Gaussian", null))).toBe("Gaussian (version not recorded)")
        expect(versionOptionLabel(program("Gaussian", "Gaussian"))).toBe("Gaussian (version not recorded)")
    })
})

describe("the level family", () => {
    const lot = (extra: Record<string, unknown> = {}) => ({ method: "wb97x-d3", basis: "def2tzvp", level_of_theory_ref: "lot_1", method_name: "ωB97X-D3", basis_name: "def2-TZVP", ...extra }) as unknown as LevelOfTheory

    it("keeps the catalogue names and drops the spin treatment and the ref", () => {
        const family = levelFamily(lot({ spin_treatment: "unrestricted" }))
        expect(family).toMatchObject({ method: "ωB97X-D3", basis: "def2-TZVP", spin_treatment: null })
        expect(family.level_of_theory_ref).toBeUndefined()
    })

    it("gives spin variants one token and a different dispersion another", () => {
        expect(familyToken(lot({ spin_treatment: "restricted" }))).toBe(familyToken(lot({ spin_treatment: "unrestricted", level_of_theory_ref: "lot_2" })))
        expect(familyToken(lot({ dispersion: "d3bj" }))).not.toBe(familyToken(lot()))
        expect(familyToken(lot())).toContain("ωB97X-D3/def2-TZVP")
    })
})

describe("the deposited spelling", () => {
    const lot = (method: string, basis: string, extra: Record<string, unknown> = {}) => ({ method, basis, level_of_theory_ref: "lot_1", method_name: "DLPNO-CCSD(T)-F12", basis_name: "cc-pVTZ-F12", ...extra }) as unknown as LevelOfTheory

    it("is absent when the stored spelling differs from the catalogue spelling only in letter case or spacing", () => {
        expect(depositedAs(lot("dlpno-ccsd(t)-f12", "cc-pvtz-f12"))).toBeNull()
        expect(depositedAs(lot("DLPNO-CCSD(T)-F12", " cc-pVTZ-F12 "))).toBeNull()
    })

    it("is the stored spelling when it differs by more than that", () => {
        const renamed = { method_name: "ωB97X-D3", basis_name: "def2-TZVP" }
        expect(depositedAs(lot("wb97x-d3", "def2tzvp", renamed))).toBe("wb97x-d3/def2tzvp")
        expect(depositedAs(lot("wb97xd3", "def2-tzvp", renamed))).toBe("wb97xd3/def2-tzvp")
    })

    it("is absent for a level with no catalogue names", () => {
        expect(depositedAs({ method: "b3lyp", basis: "def2tzvp", level_of_theory_ref: "lot_2" } as unknown as LevelOfTheory)).toBeNull()
    })
})

describe("a calculation's method", () => {
    const b3lyp = lot("lot_b3", "b3lyp", "def2tzvp", { method_name: "B3LYP", basis_name: "def2-TZVP" })

    it("is one role named for the kind, with the program and no fitting program or tool", () => {
        const summary = calculationMethod({ ref: "calc_1", type: "opt", level: b3lyp, programName: "Gaussian", programVersion: "16" })
        expect(summary.style).toBe("calculation")
        expect(summary.roles).toHaveLength(1)
        expect(summary.roles[0]).toMatchObject({ level: b3lyp, programState: "recorded", calculationRef: "calc_1", calculationType: "opt" })
        expect(summary.roles[0].program).toMatchObject({ name: "Gaussian", version: "16" })
        expect(summary.fitting).toBeNull()
        expect(summary.tool).toBeNull()
    })

    it("prints the level alone, with no role in brackets", () => {
        const summary = calculationMethod({ ref: "calc_1", type: "opt", level: b3lyp, programName: "Gaussian", programVersion: "16" })
        expect(shortLine(summary)).toBe("B3LYP/def2-TZVP")
        expect(programLine(summary, programLabeler([summary]))).toBe("Gaussian 16")
    })

    it("says no level is recorded, and no program, when the calculation names neither", () => {
        const summary = calculationMethod({ ref: "calc_2", type: "sp", level: null, programName: null, programVersion: null })
        expect(summary.roles).toHaveLength(0)
        expect(shortLine(summary)).toBe("No level of theory recorded")
        expect(programLine(summary, programLabeler([summary]))).toBe("")
    })

    it("keeps the program of a calculation that has no level, so the cell still names it", () => {
        const summary = calculationMethod({ ref: "calc_2", type: "sp", level: null, programName: "ORCA", programVersion: "6.0.0" })
        expect(summary.roles).toHaveLength(0)
        expect(shortLine(summary)).toBe("No level of theory recorded")
        expect(programLine(summary, programLabeler([summary]))).toBe("ORCA 6")
        expect(methodFingerprint(summary)).not.toBe(methodFingerprint(calculationMethod({ ref: "calc_2", type: "sp", level: null, programName: null, programVersion: null })))
    })

    it("keeps a level with no program as a role that says the program is not on the record", () => {
        const summary = calculationMethod({ ref: "calc_3", type: "sp", level: b3lyp, programName: null, programVersion: null })
        expect(summary.roles[0]).toMatchObject({ program: null, programState: "not_on_record" })
    })

    it("is read from a wire row's level and software release, and leaves the workflow tool for its own column", () => {
        const summary = calculationMethodFromWire({ calculation_ref: "calc_4", calculation_type: "sp", level_of_theory: b3lyp, software_release: orca, workflow_tool_release: arc })
        expect(shortLine(summary)).toBe("B3LYP/def2-TZVP")
        expect(summary.roles[0].program).toMatchObject({ name: "ORCA", version: "6.0.0" })
        expect(summary.tool).toBeNull()
        expect(summary.roles[0].calculationRef).toBe("calc_4")
    })

    it("does not change how the other styles print their levels", () => {
        const record = method(thermo())
        expect(shortLine(record)).toContain(" // ")
    })
})
