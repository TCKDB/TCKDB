import { describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../api/scientificSchemas"
import type { ReactionFullCalculationEvidence, ReactionKineticsRecord } from "../api/reactionEntryApi"
import { kineticsMethod, methodFingerprint, programLine, shortLine, type MethodSummary } from "./methodSummary"
import { resolveProductLevels } from "./productLevels"
import { buildCalculationsByRef, buildDependencyEdgesByChildRef, deriveKineticsLevelsFallback } from "./reactionKineticsLevels"

const lot = (ref: string, method: string, basis: string): LevelOfTheory => ({ method, basis, display: `${method}/${basis}`, level_of_theory_ref: ref }) as LevelOfTheory
const DLPNO = lot("lot_sp", "dlpno-ccsd(t)-f12", "cc-pvtz-f12")
const WB97 = lot("lot_geo", "wb97xd", "def2tzvp")
const CCSDT = lot("lot_ccsdt", "ccsd(t)", "cc-pvtz")
const orca = { software_release_ref: "srel_orca", software: "ORCA", version: "6.0.0" }
const g16 = { software_release_ref: "srel_g16", software: "Gaussian", version: "16" }
const arkane = { software_release_ref: "srel_ark", software: "Arkane", version: "4.0.0" }
const arc = { workflow_tool_release_ref: "wrel_arc", workflow_tool: "ARC", version: "1.1.0" }
const molpro = { software_release_ref: "srel_mol", software: "Molpro", version: "2022.1" }

function record(patch: Record<string, unknown> = {}, provenance: Record<string, unknown> = {}): ReactionKineticsRecord {
    return {
        kinetics_ref: "kin_x", scientific_origin: "computed", model_kind: "modified_arrhenius", review: { status: "not_reviewed" },
        parameters: { A: 1, A_units: "cm3_mol_s", n: 0, Ea_kj_mol: 10 }, uncertainty: {}, evidence_completeness: { score: 0, max: 0, checklist: {} },
        provenance: {
            transition_state_entry_ref: "tse_1", ts_opt_calculation_ref: null, ts_freq_calculation_ref: "calc_freq", ts_sp_calculation_ref: "calc_sp",
            primary_level_of_theory: DLPNO, primary_software: molpro, software_release: arkane, workflow_tool_release: arc, ...provenance,
        },
        ...patch,
    } as unknown as ReactionKineticsRecord
}

const CALCULATIONS = [
    { calculation_ref: "calc_opt", calculation_type: "opt", level_of_theory: WB97, software: g16 },
    { calculation_ref: "calc_freq", calculation_type: "freq", level_of_theory: WB97, software: g16 },
    { calculation_ref: "calc_sp", calculation_type: "sp", level_of_theory: DLPNO, software: orca },
] as unknown as ReactionFullCalculationEvidence[]
const EDGES = buildDependencyEdgesByChildRef([{
    dependencies: [
        { parent_calculation_ref: "calc_opt", child_calculation_ref: "calc_freq", role: "freq_on" },
        { parent_calculation_ref: "calc_opt", child_calculation_ref: "calc_sp", role: "single_point_on" },
    ],
}])

function method(rec: ReactionKineticsRecord, calculations = CALCULATIONS): MethodSummary {
    const byRef = buildCalculationsByRef(calculations)
    const { levels } = rec.levels
        ? { levels: resolveProductLevels(rec.levels, undefined) }
        : deriveKineticsLevelsFallback(rec.provenance, byRef, EDGES)
    return kineticsMethod(rec, levels, byRef, EDGES)
}
const role = (summary: MethodSummary, name: string) => summary.roles.find((candidate) => candidate.role === name)

describe("kinetics method: a program belongs to the stage it ran", () => {
    it("takes each stage's own program from the levels the server sends", () => {
        const summary = method(record({
            levels: { geometry: WB97, frequency: WB97, energy: DLPNO, energy_source: "sp", energy_software_release: orca, geometry_software_release: g16, frequency_software_release: g16 },
        }), [])
        expect(role(summary, "energy")?.program).toMatchObject({ name: "ORCA", version: "6.0.0" })
        expect(role(summary, "geometry")?.program).toMatchObject({ name: "Gaussian", version: "16" })
        expect(role(summary, "frequency")?.program).toMatchObject({ name: "Gaussian", version: "16" })
        expect(role(summary, "energy")?.programState).toBe("recorded")
    })

    it("reads a stage's program from the calculation it cites when the levels carry none", () => {
        const summary = method(record({ levels: { geometry: WB97, frequency: WB97, energy: DLPNO, energy_source: "sp" } }))
        expect(role(summary, "energy")?.program).toMatchObject({ name: "ORCA" })
        expect(role(summary, "energy")?.calculationRef).toBe("calc_sp")
        expect(role(summary, "frequency")?.program).toMatchObject({ name: "Gaussian" })
        // The geometry is the optimisation the frequency job ran on.
        expect(role(summary, "geometry")?.program).toMatchObject({ name: "Gaussian" })
        expect(role(summary, "geometry")?.calculationRef).toBe("calc_opt")
    })

    it("works when the record carries no levels at all, from the calculations and their dependency edges", () => {
        const summary = method(record())
        expect(shortLine(summary)).toBe("dlpno-ccsd(t)-f12/cc-pvtz-f12 // wb97xd/def2tzvp")
        expect(role(summary, "energy")?.program?.name).toBe("ORCA")
        expect(role(summary, "geometry")?.program?.name).toBe("Gaussian")
    })

    it("never attaches the primary software to a stage", () => {
        const summary = method(record({ levels: { geometry: WB97, frequency: WB97, energy: DLPNO, energy_source: "sp" } }), [])
        for (const item of summary.roles) {
            expect(item.program).toBeNull()
            expect(item.programState).toBe("not_on_record")
        }
        expect(programLine(summary, (program) => program.name)).toBe("│ Arkane · ARC")
    })

    it("names the fitting program and the workflow tool apart from every stage", () => {
        const summary = method(record({ levels: { geometry: WB97, frequency: WB97, energy: DLPNO, energy_source: "sp" } }))
        expect(summary.fitting).toMatchObject({ name: "Arkane", version: "4.0.0" })
        expect(summary.tool).toMatchObject({ name: "ARC", version: "1.1.0" })
        for (const item of summary.roles) expect(["Arkane", "ARC"]).not.toContain(item.program?.name)
    })

    it("is a stage list, not a calculation list, for an ordinary record", () => {
        expect(method(record()).style).toBe("stages")
    })
})

describe("kinetics method of a rate with no saddle point", () => {
    const barrierless = (extra: Record<string, unknown> = {}) => record({
        levels: { geometry: null, frequency: null, energy: null, energy_source: null },
        barrierless: { method: "variational_tst_scan", potential_basis: "scanned_path", path_points: [], files: [], sampling_level_of_theory: CCSDT, ...extra },
    }, { ts_freq_calculation_ref: null, ts_sp_calculation_ref: null, primary_level_of_theory: null })

    it("names the sampling level and the correction level by their own roles, as calculations", () => {
        const summary = method(barrierless({ correction_level_of_theory: WB97 }))
        expect(summary.style).toBe("calculations")
        expect(summary.roles.map((item) => [item.role, item.level.method])).toEqual([["sampling", "ccsd(t)"], ["correction", "wb97xd"]])
        expect(shortLine(summary)).toBe("ccsd(t)/cc-pvtz (sampling) · wb97xd/def2tzvp (correction)")
        for (const item of summary.roles) expect(item.programState).toBe("not_on_record")
    })

    it("has no role when the record states neither level", () => {
        const summary = method(barrierless({ sampling_level_of_theory: null }))
        expect(summary.roles).toEqual([])
    })

    it("keeps the stage levels when the record has them, ignoring the sampling level for the line", () => {
        const summary = method(record({
            levels: { geometry: WB97, frequency: WB97, energy: DLPNO, energy_source: "sp" },
            barrierless: { method: "vrc_tst", potential_basis: "scanned_path", path_points: [], files: [], sampling_level_of_theory: CCSDT },
        }))
        expect(summary.style).toBe("stages")
        expect(summary.roles.map((item) => item.role)).toEqual(["energy", "geometry", "frequency"])
    })
})

describe("kinetics method identity", () => {
    it("is equal for two records with the same method and differs when a stage program differs", () => {
        const base = { levels: { geometry: WB97, frequency: WB97, energy: DLPNO, energy_source: "sp" } }
        const a = method(record(base))
        const b = method(record({ ...base, kinetics_ref: "kin_y" }))
        expect(methodFingerprint(a)).toBe(methodFingerprint(b))
        const other = method(record(base), CALCULATIONS.map((calculation) => (calculation.calculation_ref === "calc_sp" ? { ...calculation, software: molpro } : calculation)) as ReactionFullCalculationEvidence[])
        expect(methodFingerprint(a)).not.toBe(methodFingerprint(other))
    })
})
