import { describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { ThermoRecord } from "../../api/thermoApi"
import { thermoRow } from "../../domain/entryNumbers"
import { levelKey } from "../../domain/levelLabel"
import type { StatmechRecord } from "../../api/statmechApi"
import { statmechRow, transportRow, valueId } from "../../domain/entryNumbers"
import type { TransportRecord } from "../../api/transportApi"
import { RESERVED_KEYS } from "./useTableUrlState"
import { FACETS_BY_KIND, STATMECH_FACETS, THERMO_FACETS, TRANSPORT_FACETS } from "./numberFacets"

const level = THERMO_FACETS.find((facet) => facet.id === "level")!
const program = THERMO_FACETS.find((facet) => facet.id === "program")!

// A level with no catalogue ref, named by the catalogue's own spelling.
const unreferenced = { method: "dlpno-ccsd(t)-f12", basis: "cc-pvtz-f12", display: "dlpno-ccsd(t)-f12/cc-pvtz-f12", method_name: "DLPNO-CCSD(T)-F12", basis_name: "cc-pVTZ-F12" } as unknown as LevelOfTheory
const row = thermoRow({
    thermo_ref: "t", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 1,
    levels: { geometry: unreferenced, frequency: unreferenced, energy: unreferenced, energy_source: "sp" },
    provenance: {},
} as unknown as ThermoRecord)

const orca = { software_release_ref: "s_orca", software: "ORCA", version: "6.0.0" }
const gaussian = { software_release_ref: "s_g16", software: "Gaussian", version: "16" }
const arkane = { software_release_ref: "s_ark", software: "Arkane", version: "4.0.0" }
const lot = (ref: string, method: string, basis: string) => ({ method, basis, level_of_theory_ref: ref, display: `${method}/${basis}` }) as unknown as LevelOfTheory
const B3 = lot("lot_b3", "b3lyp", "def2tzvp")
const CC = lot("lot_cc", "ccsdt", "ccpvtz")
const withPrograms = (ref: string, geometryProgram: unknown, energyProgram: unknown, fitting: unknown = arkane) => thermoRow({
    thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 1,
    levels: {
        geometry: B3, frequency: B3, energy: CC, energy_source: "sp",
        ...(geometryProgram ? { geometry_software_release: geometryProgram, frequency_software_release: geometryProgram } : {}),
    },
    calculation_settings: [{ role: "energy", calculation_ref: `calc_${ref}`, calculation_type: "sp" }],
    provenance: { primary_calculation: { calculation_ref: `calc_${ref}`, calculation_type: "sp", software: energyProgram }, software_release: fitting },
} as unknown as ThermoRecord)

describe("the level facet", () => {
    it("keys a level that has no ref by the same key its tokens use, and names it by the catalogue spelling, never by the raw key", () => {
        const tokens = level.values(row)
        expect(new Set(tokens)).toEqual(new Set(["geometry", "frequency", "energy"].map((step) => `${levelKey(unreferenced)}.${step}`)))
        const [option] = level.options([row])
        expect(option.label).toBe("DLPNO-CCSD(T)-F12/cc-pVTZ-F12 · geometry, frequencies, energy")
        expect(option.label).not.toContain("\u0000")
        expect(new Set(option.tokens)).toEqual(new Set(tokens))
    })

    it("offers one option per step when the records differ and names the programs of the steps they ran in", () => {
        const rows = [withPrograms("a", gaussian, orca), withPrograms("b", null, orca)]
        expect(level.options(rows).map((option) => option.label)).toEqual(["b3lyp/def2tzvp · geometry, frequencies", "ccsdt/ccpvtz · energy"])
        expect(program.options(rows).map((option) => option.label)).toEqual(["Arkane 4 · fitting", "Gaussian 16 · geometry, frequencies", "ORCA 6 · energy"])
    })
})

describe("the program facet", () => {
    it("pairs a program with the step it ran, takes the fitting program from the fitting record, and invents none for a step with no program", () => {
        const rows = [withPrograms("a", null, orca)]
        expect(program.values(rows[0])).toEqual(["s_orca.energy", "s_ark.fitting"])
        expect(program.options(rows).map((option) => option.label)).toEqual(["Arkane 4 · fitting", "ORCA 6 · energy"])
        expect(program.values(withPrograms("b", null, orca, null))).toEqual(["s_orca.energy"])
    })

    it("falls back to the name and version when a release has no ref, and splits two versions of one program", () => {
        const bare = { software: "ORCA", version: "6.1.0" }
        const rows = [withPrograms("a", null, orca), withPrograms("b", null, bare)]
        expect(program.values(rows[1])[0]).toBe("ORCA:6.1.0.energy")
        expect(program.options(rows).map((option) => option.label)).toEqual(["Arkane 4 · fitting", "ORCA 6.0 · energy", "ORCA 6.1 · energy"])
    })
})

describe("older links", () => {
    const rows = [withPrograms("a", gaussian, orca), withPrograms("b", null, gaussian)]

    it("reads an old program value by its name across every release and by the role it was read under", () => {
        expect(program.legacy?.(rows, "ORCA", "energy")).toEqual(["s_orca.energy"])
        expect(program.legacy?.(rows, "Gaussian", "energy")).toEqual(["s_g16.energy"])
        expect(program.legacy?.(rows, "Gaussian", "geometry")).toEqual(["s_g16.geometry", "s_g16.frequency"])
        expect(program.legacy?.(rows, "Gaussian", "any")).toEqual(["s_g16.geometry", "s_g16.frequency", "s_g16.energy"])
        expect(program.legacy?.(rows, "Gaussian", null)).toEqual(["s_g16.geometry", "s_g16.frequency", "s_g16.energy"])
        expect(program.legacy?.(rows, "Arkane", "fitting")).toEqual(["s_ark.fitting"])
    })

    it("reads a pair that does not exist as nothing", () => {
        expect(program.legacy?.(rows, "ORCA", "fitting")).toEqual([])
        expect(program.legacy?.(rows, "ORCA", "geometry")).toEqual([])
        expect(program.legacy?.(rows, "Molpro", null)).toEqual([])
        expect(program.legacy?.(rows, "ORCA", "nonsense")).toEqual([])
    })

    it("reads an old level value under the role it named, with the energy level for a thermo or statmech link that named none", () => {
        expect(level.legacy?.(rows, "lot_cc", null)).toEqual(["lot_cc.energy"])
        expect(level.legacy?.(rows, "lot_b3", null)).toEqual([])
        expect(level.legacy?.(rows, "lot_b3", "geometry")).toEqual(["lot_b3.geometry"])
        expect(level.legacy?.(rows, "lot_b3", "any")).toEqual(["lot_b3.geometry", "lot_b3.frequency"])
        expect(level.legacy?.(rows, "lot_gone", "any")).toEqual([])
    })

    it("reads an old transport level value as any of the calculation roles", () => {
        const facet = TRANSPORT_FACETS.find((candidate) => candidate.id === "level")!
        const transport = transportRow({
            transport: { transport_ref: "r", scientific_origin: "computed", review: { status: "not_reviewed" } },
            source_calculations: [
                { role: "dipole", calculation_ref: "c1", calculation_type: "sp", level_of_theory: CC },
                { role: "single_point", calculation_ref: "c2", calculation_type: "sp", level_of_theory: CC },
            ],
        } as unknown as TransportRecord)
        expect(facet.legacy?.([transport], "lot_cc", null)).toEqual(["lot_cc.dipole", "lot_cc.single-point"])
    })
})

describe("the enum facets", () => {
    const thermo = (ref: string, extra: Record<string, unknown>) => thermoRow({
        thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 1, phase: "gas", ...extra,
    } as unknown as ThermoRecord)
    const rows = [thermo("a", {}), thermo("b", { phase: "liquid", model_kind: "points" }), thermo("c", { phase: "gas", model_kind: "nasa" })]
    const facet = (id: string) => THERMO_FACETS.find((candidate) => candidate.id === id)!

    it("offers only the codes present, with their wording, and keeps the code as the value", () => {
        expect(facet("phase").values(rows[1])).toEqual(["liquid"])
        expect(facet("phase").options(rows).map((option) => [option.tokens[0], option.label])).toEqual([["gas", "Gas"], ["liquid", "Liquid"]])
        expect(facet("model").options(rows).map((option) => option.tokens[0])).toEqual(["nasa", "points"])
    })

    it("has no value for a record that states none, so the record matches no ticked code", () => {
        expect(facet("phase").values(thermo("d", { phase: null }))).toEqual([])
    })

    it("puts the enum filters under More filters and the others on buttons", () => {
        expect(THERMO_FACETS.filter((candidate) => candidate.more).map((candidate) => candidate.id)).toEqual(["phase", "model"])
        expect(STATMECH_FACETS.filter((candidate) => candidate.more).map((candidate) => candidate.id)).toEqual(["treatment", "rotor"])
    })

    it("reads statmech treatment and rigid-rotor kind from their codes", () => {
        const stat = statmechRow({ statmech: { statmech_ref: "s", scientific_origin: "computed", statmech_treatment: "rrho_1d", rigid_rotor_kind: "atom", review: { status: "not_reviewed" } } } as unknown as StatmechRecord)
        expect(STATMECH_FACETS.find((candidate) => candidate.id === "treatment")?.values(stat)).toEqual(["rrho_1d"])
        expect(STATMECH_FACETS.find((candidate) => candidate.id === "rotor")?.values(stat)).toEqual(["atom"])
    })
})

describe("the transport facets", () => {
    const transport = transportRow({
        transport: { transport_ref: "r", scientific_origin: "computed", review: { status: "not_reviewed" } },
        software_release: arkane,
        source_calculations: [
            { role: "dipole", calculation_ref: "c1", calculation_type: "sp", level_of_theory: CC, software_release: orca },
            { role: "polarizability", calculation_ref: "c2", calculation_type: "sp", level_of_theory: CC, software_release: orca },
        ],
    } as unknown as TransportRecord)

    it("offers the same four filters, names a level by the calculation roles it served, and pairs a program with them", () => {
        const facets = Object.fromEntries(TRANSPORT_FACETS.map((candidate) => [candidate.id, candidate]))
        expect(Object.keys(facets)).toEqual(["status", "level", "program", "tool"])
        expect(FACETS_BY_KIND.transport).toBe(TRANSPORT_FACETS)
        expect(facets.level.options([transport]).map((option) => option.label)).toEqual(["ccsdt/ccpvtz · dipole, polarizability"])
        expect(facets.program.options([transport]).map((option) => option.label)).toEqual(["Arkane 4 · fitting", "ORCA 6 · dipole, polarizability"])
    })
})

describe("table keys", () => {
    it("never share a name with a column that can hold a range, so a link's key is read one way only", () => {
        const thermo = thermoRow({ thermo_ref: "t", scientific_origin: "computed", review: { status: "not_reviewed" } } as unknown as ThermoRecord)
        const statmech = statmechRow({ statmech: { statmech_ref: "s", scientific_origin: "computed", review: { status: "not_reviewed" } } } as unknown as StatmechRecord)
        const transport = transportRow({ transport: { transport_ref: "r", scientific_origin: "computed", review: { status: "not_reviewed" } } } as unknown as TransportRecord)
        const numeric = [thermo, statmech, transport].flatMap((row) => row.values.filter((value) => value.kind === "number").map(valueId))
        expect(numeric.length).toBeGreaterThan(5)
        for (const id of numeric) expect(RESERVED_KEYS as readonly string[]).not.toContain(id)
        const facetIds = new Set(Object.values(FACETS_BY_KIND).flat().map((facet) => facet.id))
        for (const id of numeric) expect(facetIds.has(id)).toBe(false)
        const all = [thermo, statmech, transport].flatMap((row) => row.values.map(valueId))
        for (const id of all) expect(RESERVED_KEYS as readonly string[]).not.toContain(id)
    })
})
