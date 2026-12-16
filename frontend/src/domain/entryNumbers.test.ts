import { describe, expect, it } from "vitest"
import type { SpeciesEntryProjection } from "../api/speciesEntryApi"
import { entryLede } from "./entryLede"
import type { LevelOfTheory } from "../api/scientificSchemas"
import type { ThermoRecord } from "../api/thermoApi"
import type { StatmechRecord } from "../api/statmechApi"
import type { TransportRecord } from "../api/transportApi"
import { inThermoUnit, levelPartKey, levelParts, numberColumnPriority, numberColumns, numbersOrderSentence, pointGroupParts, statmechRow, thermoRow, transportRow, type NumberValue } from "./entryNumbers"
import { THERMO_MODEL_KIND_WORDS } from "./thermoModelKind"
import { orderWords } from "./paging"

const sort = (...keys: [string, string, string][]) => ({ keys: keys.map(([key, direction, meaning]) => ({ key, direction, meaning })) })
const reviewThenNewest = sort(["review_rank", "asc", "review status"], ["created_at", "desc", "newest deposited"], ["id", "desc", "unique tie-breaker"])

describe("pointGroupParts", () => {
    it("subscripts the whole suffix", () => {
        expect(pointGroupParts("D3h")).toEqual({ symbol: "D", subscript: "3h" })
        expect(pointGroupParts("C2v")).toEqual({ symbol: "C", subscript: "2v" })
        expect(pointGroupParts("Cinfv")).toEqual({ symbol: "C", subscript: "∞v" })
        expect(pointGroupParts("C∞v")).toEqual({ symbol: "C", subscript: "∞v" })
        expect(pointGroupParts("Td")).toEqual({ symbol: "T", subscript: "d" })
        expect(pointGroupParts("D*h")).toEqual({ symbol: "D", subscript: "∞h" })
        expect(pointGroupParts("Dinfh")).toEqual({ symbol: "D", subscript: "∞h" })
    })

    it("replaces the infinity marker only at the start of the subscript", () => {
        // `publicPointGroup` never lets such a string through; the split itself still must not rewrite it.
        expect(pointGroupParts("C2*v")).toEqual({ symbol: "C", subscript: "2*v" })
        expect(pointGroupParts("C2infv")).toEqual({ symbol: "C", subscript: "2infv" })
        expect(pointGroupParts("C**v")).toEqual({ symbol: "C", subscript: "∞*v" })
    })
})

describe("orderWords and numbersOrderSentence", () => {
    it("words the keys without the tie-breaker", () => {
        expect(orderWords(reviewThenNewest)).toBe("approved first, then newest deposited first")
        expect(orderWords(null)).toBeNull()
    })

    it("says identical orders once and names only the lists given", () => {
        expect(numbersOrderSentence([{ kind: "thermo", sort: reviewThenNewest }, { kind: "transport", sort: reviewThenNewest }]))
            .toBe("Thermochemistry, then transport; approved first, then newest deposited first.")
        expect(numbersOrderSentence([{ kind: "statmech", sort: reviewThenNewest }]))
            .toBe("Statistical mechanics: approved first, then newest deposited first.")
    })

    it("spells out lists whose orders differ or are not stated", () => {
        expect(numbersOrderSentence([{ kind: "thermo", sort: reviewThenNewest }, { kind: "statmech", sort: null }]))
            .toBe("Thermochemistry, then statistical mechanics. Thermochemistry: approved first, then newest deposited first. Statistical mechanics: the archive did not state an order.")
    })
})

describe("entryLede", () => {
    const entry = (multiplicity: number, state = "ground") => ({
        charge: -1, multiplicity, electronic_state_kind: state, species_entry_kind: "minimum",
    }) as unknown as SpeciesEntryProjection

    it("words a recorded multiplicity, falling back to the number, never to 'not recorded'", () => {
        expect(entryLede(entry(3))).toContain("Charge −1, triplet, ground state")
        expect(entryLede(entry(9))).toContain("multiplicity 9")
        expect(entryLede(entry(9, "doubly_excited"))).toContain("doubly excited")
        expect(entryLede(entry(9))).not.toContain("not recorded")
    })
})

describe("thermo model kinds", () => {
    it("are keyed on the values the read API sends, not on the database enum", () => {
        // `thermo.py` sends `nasa` for a NASA 7 record and `points` for a tabulated one; `EntryThermoSection` picks its model block by the same values.
        expect(Object.keys(THERMO_MODEL_KIND_WORDS)).toEqual(["nasa", "nasa9", "wilhoit", "points", "scalar"])
        expect(THERMO_MODEL_KIND_WORDS).not.toHaveProperty("nasa7")
        expect(THERMO_MODEL_KIND_WORDS).not.toHaveProperty("tabulated")
    })
})

const lot = (ref: string, method = "b3lyp"): LevelOfTheory => ({ method, basis: "def2tzvp", level_of_theory_ref: ref }) as LevelOfTheory
const stages = (geometry: LevelOfTheory, frequency: LevelOfTheory, energy: LevelOfTheory) => [
    { role: "geometry", label: "b3lyp/def2tzvp", level: geometry },
    { role: "frequency", label: "b3lyp/def2tzvp", level: frequency },
    { role: "energy", label: "b3lyp/def2tzvp", level: energy },
]

describe("levelParts", () => {
    it("keeps the roles apart when the levels share a label but have different refs", () => {
        const split = stages(lot("lot_a"), lot("lot_a"), lot("lot_b"))
        expect(levelParts(split).map((part) => part.roles)).toEqual([["geometry", "frequency"], ["energy"]])
    })

    it("marks a level copied from provenance into all three stages", () => {
        const record = {
            thermo_ref: "thm_p", scientific_origin: "computed", review: { status: "not_reviewed" }, h298_kj_mol: 1,
            provenance: { level_of_theory: lot("lot_a"), software_release: { software: "Gaussian", version: "16" } },
        } as unknown as ThermoRecord
        const row = thermoRow(record)
        expect(row.levelsFromProvenance).toBe(true)
        expect(row.levels.map((level) => level.role)).toEqual(["geometry", "frequency", "energy"])
    })
})

describe("column ids", () => {
    const base = { thermo_ref: "thm_c", scientific_origin: "computed", review: { status: "not_reviewed" }, h298_kj_mol: 1, s298_j_mol_k: 2 }
    const ids = (extra: Record<string, unknown>) => thermoRow({ ...base, ...extra } as unknown as ThermoRecord).values.map((value) => value.id)

    it("gives every value a stable id, keeping formation and non-formation enthalpy apart", () => {
        expect(ids({ enthalpy_reference_kind: "formation_298k" })).toEqual(["h298f", "s298", "hf0k", "pref", "trange", "phase", "model"])
        expect(ids({ enthalpy_reference_kind: null })[0]).toBe("h298")
    })

    it("keeps the stored number for sorting", () => {
        const values = thermoRow({ ...base, h298_kj_mol: 143.9004 } as unknown as ThermoRecord).values
        expect(values.find((value) => value.id === "h298")?.raw).toBe(143.9004)
    })

    it("builds columns from ids, so the two enthalpies are two columns", () => {
        const formation = thermoRow({ ...base, enthalpy_reference_kind: "formation_298k" } as unknown as ThermoRecord)
        const plain = thermoRow({ ...base, enthalpy_reference_kind: null } as unknown as ThermoRecord)
        expect(numberColumns([formation, plain]).map((column) => column.id).slice(0, 2)).toEqual(["h298f", "s298"])
        expect(numberColumns([formation, plain]).map((column) => column.id)).toContain("h298")
    })
})

describe("numberColumns", () => {
    const value = (label: string, text: string | null, extra: Partial<NumberValue> = {}): NumberValue => ({ id: label, label, kind: "number", value: text, unit: "kJ/mol", raw: null, ...extra })

    it("folds a field that is missing in a single record", () => {
        const columns = numberColumns([{ values: [value("H", "1"), value("S", null)] }])
        expect(columns.map((column) => [column.label, column.allAbsent])).toEqual([["H", false], ["S", true]])
    })

    it("keeps a field recorded in some records as a column", () => {
        const columns = numberColumns([{ values: [value("H", "1"), value("S", null)] }, { values: [value("H", "2"), value("S", "3")] }])
        expect(columns.map((column) => column.allAbsent)).toEqual([false, false])
    })

    it("folds a field no record carries, whether the label is missing or null", () => {
        const columns = numberColumns([{ values: [value("H", "1")] }, { values: [value("H", "2"), value("S", null)] }])
        expect(columns.find((column) => column.label === "S")?.allAbsent).toBe(true)
    })

    it("treats a value of 0 as recorded", () => {
        const columns = numberColumns([{ values: [value("H", "0")] }, { values: [value("H", null)] }])
        expect(columns[0].allAbsent).toBe(false)
    })

    it("does not fold a field kept back with its own wording, such as Not shown", () => {
        const kept = (text: string | null): NumberValue => ({ label: "Point group", kind: "pointGroup", value: text, unit: null, absent: "Not shown" })
        expect(numberColumns([{ values: [kept(null)] }, { values: [kept(null)] }])[0].allAbsent).toBe(false)
    })

    it("puts a unit in the header only when the records agree on one", () => {
        const agree = numberColumns([{ values: [value("H", "1")] }, { values: [value("H", "2")] }])[0]
        expect([agree.unit, agree.unitInCell]).toEqual(["kJ/mol", false])
        const differ = numberColumns([{ values: [value("H", "1")] }, { values: [value("H", "2", { unit: "kcal/mol" })] }])[0]
        expect([differ.unit, differ.unitInCell]).toEqual([null, true])
    })
})

describe("grouping by level of theory", () => {
    const row = (ref: string, levelRef: string) => thermoRow({
        thermo_ref: ref, scientific_origin: "computed", review: { status: "not_reviewed" }, h298_kj_mol: 1,
        levels: { geometry: lot(levelRef), frequency: lot(levelRef), energy: lot(levelRef), energy_source: "opt" },
        provenance: { software_release: { software: "Gaussian", version: "16" } },
    } as unknown as ThermoRecord)

    it("keys records whose levels share a label but have different refs apart", () => {
        const a = row("thm_a", "lot_a")
        const b = row("thm_b", "lot_b")
        const c = row("thm_c", "lot_a")
        expect(a.levelKey).not.toBe(b.levelKey)
        expect(a.levelKey).toBe(c.levelKey)
    })

    it("keys a level part by its ref, else by its label", () => {
        expect(levelPartKey({ label: "b3lyp/def2tzvp", level: lot("lot_a") })).toBe("lot_a")
        expect(levelPartKey({ label: "b3lyp/def2tzvp" })).toBe("b3lyp/def2tzvp")
    })
})

describe("record identity", () => {
    const arkane = { software_release_ref: "s_ark", software: "Arkane", version: "4.0.0" }
    const arc = { workflow_tool_release_ref: "w_arc", workflow_tool: "ARC", version: "1.1.0" }
    const level = lot("lot_h", "hf")
    const thermo = (extra: Record<string, unknown> = {}): ThermoRecord => ({
        thermo_ref: "thm_1", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" },
        h298_kj_mol: 218, h298_uncertainty_kj_mol: 0.501, s298_j_mol_k: 114.7, enthalpy_reference_kind: "formation_298k", phase: "gas",
        reference_pressure_bar: 1,
        nasa: { t_low: 100, t_mid: 1000, t_high: 3000, low_temperature_coefficients: [1, 2, 3, 4, 5, 6, 7], high_temperature_coefficients: [8, 9, 10, 11, 12, 13, 14] },
        temperature_coverage: { record_min_k: 100, record_max_k: 3000, covers_requested_range: true, extrapolation_distance_k: 0 },
        thermodynamic_target: { kind: "equilibrium_ensemble", conformer_group_ref: null, declared_by: "depositor" },
        levels: { geometry: level, frequency: level, energy: level, energy_source: "opt" },
        provenance: { software_release: arkane, workflow_tool_release: arc, conformer_group_ref: null },
        ...extra,
    }) as unknown as ThermoRecord
    const identity = (extra: Record<string, unknown> = {}) => thermoRow(thermo(extra)).identity

    it("is equal for two thermo records that match in values and method, whatever their refs", () => {
        expect(identity({ thermo_ref: "thm_2" })).toBe(identity())
    })

    it("differs when any one of these differs on its own", () => {
        const base = identity()
        const changes: Record<string, Record<string, unknown>> = {
            "fitting version": { provenance: { software_release: { ...arkane, version: "3.2.0" }, workflow_tool_release: arc, conformer_group_ref: null } },
            "workflow tool": { provenance: { software_release: arkane, workflow_tool_release: null, conformer_group_ref: null } },
            "review status": { review: { status: "approved" } },
            "conformer group": { provenance: { software_release: arkane, workflow_tool_release: arc, conformer_group_ref: "cg_1" } },
            "described target": { thermodynamic_target: { kind: "single_conformer", conformer_group_ref: "cg_1", declared_by: "depositor" } },
            "NASA coefficients": { nasa: { t_low: 100, t_mid: 1000, t_high: 3000, low_temperature_coefficients: [1, 2, 3, 4, 5, 6, 7.5], high_temperature_coefficients: [8, 9, 10, 11, 12, 13, 14] } },
            "uncertainty beyond rounding": { h298_uncertainty_kj_mol: 0.504 },
            "phase": { phase: "liquid" },
            "reference pressure": { reference_pressure_bar: 2 },
            "enthalpy reference": { enthalpy_reference_kind: null },
            "0 K enthalpy": { enthalpy_formation_0k_kj_mol: 215.2 },
            "level": { levels: { geometry: level, frequency: level, energy: lot("lot_other", "mp2"), energy_source: "opt" } },
        }
        for (const [name, patch] of Object.entries(changes)) expect(identity(patch), name).not.toBe(base)
    })

    it("builds statmech and transport identities from values, review and method", () => {
        const statmech = (core: Record<string, unknown> = {}, software = arkane) => statmechRow({
            statmech: { statmech_ref: "stm_1", scientific_origin: "computed", point_group: "Kh", external_symmetry: 1, review: { status: "not_reviewed" }, ...core },
            levels: { geometry: level, frequency: level, energy: level, energy_source: "opt" }, software_release: software, workflow_tool_release: arc,
        } as unknown as StatmechRecord).identity
        expect(statmech({ statmech_ref: "stm_2" })).toBe(statmech())
        expect(statmech({ external_symmetry: 2 })).not.toBe(statmech())
        expect(statmech({ review: { status: "approved" } })).not.toBe(statmech())
        expect(statmech({}, { ...arkane, version: "3.2.0" })).not.toBe(statmech())
        const transport = (core: Record<string, unknown> = {}, program = "Molpro") => transportRow({
            transport: { transport_ref: "trn_1", scientific_origin: "computed", sigma_angstrom: 3.8, review: { status: "not_reviewed" }, ...core },
            source_calculations: [{ role: "dipole", calculation_ref: "c1", level_of_theory: level, software_release: { software: program, version: "2022" } }],
        } as unknown as TransportRecord).identity
        expect(transport({ transport_ref: "trn_2" })).toBe(transport())
        expect(transport({ sigma_angstrom: 3.9 })).not.toBe(transport())
        expect(transport({}, "ORCA")).not.toBe(transport())
    })

    it("carries the temperature range a record covers, as a pair", () => {
        expect(thermoRow(thermo()).coverage).toEqual([100, 3000])
        expect(thermoRow(thermo({ temperature_coverage: null })).coverage).toBeNull()
    })

    it("carries stored codes for the enum values, so filters never store words", () => {
        const values = thermoRow(thermo()).values
        expect(values.find((value) => value.id === "phase")?.code).toBe("gas")
        expect(values.find((value) => value.id === "model")?.code).toBe("nasa")
    })
})

describe("inThermoUnit", () => {
    const row = thermoRow({
        thermo_ref: "thm_u", scientific_origin: "computed", review: { status: "not_reviewed" }, enthalpy_reference_kind: "formation_298k",
        h298_kj_mol: 143.9, h298_uncertainty_kj_mol: 4.184, s298_j_mol_k: 200.5,
    } as unknown as ThermoRecord)
    const value = (id: string) => row.values.find((candidate) => candidate.id === id) as NumberValue

    it("converts kJ/mol to kcal/mol and J/mol·K to cal/mol·K from the stored number, keeping the spec's two digits", () => {
        const h = inThermoUnit(value("h298f"), "kcal")
        expect([h.value, h.unit]).toEqual(["34.39 ± 1.00", "kcal/mol"])
        const s = inThermoUnit(value("s298"), "kcal")
        expect([s.value, s.unit]).toEqual(["47.92", "cal/mol·K"])
    })

    it("leaves the stored unit alone for kJ, and any value that is not an energy or entropy", () => {
        expect(inThermoUnit(value("h298f"), "kj")).toBe(value("h298f"))
        const phase = thermoRow({ thermo_ref: "t", scientific_origin: "computed", review: { status: "not_reviewed" }, phase: "gas" } as unknown as ThermoRecord).values.find((candidate) => candidate.id === "phase") as NumberValue
        expect(inThermoUnit(phase, "kcal")).toBe(phase)
    })

    it("keeps an absent value absent", () => {
        const missing = thermoRow({ thermo_ref: "t", scientific_origin: "computed", review: { status: "not_reviewed" }, h298_kj_mol: null } as unknown as ThermoRecord).values[0]
        expect(inThermoUnit(missing, "kcal").value).toBeNull()
    })
})

describe("column priority", () => {
    it("always shows the values a phone row leads with, whichever enthalpy the record states", () => {
        for (const id of ["h298f", "h298", "s298", "pg", "sym", "sigma", "epsilon"]) expect(numberColumnPriority(id), id).toBe(1)
    })

    it("keeps the 0 K enthalpy off by default and every other value on", () => {
        expect(numberColumnPriority("hf0k")).toBe(3)
        for (const id of ["pref", "trange", "phase", "model", "dipole", "rot_a"]) expect(numberColumnPriority(id), id).toBe(2)
    })
})
