import { describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { ThermoRecord } from "../../api/thermoApi"
import { thermoRow } from "../../domain/entryNumbers"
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
    const named = (ref: string, method: string, basis: string, extra: Record<string, unknown> = {}) =>
        ({ method: method.toLowerCase(), basis: basis.toLowerCase(), method_name: method, basis_name: basis, level_of_theory_ref: ref, ...extra }) as unknown as LevelOfTheory
    const WG = named("lot_w_g", "ωB97X-D", "def2-TZVP")
    const WU = named("lot_w_u", "ωB97X-D", "def2-TZVP", { spin_treatment: "unrestricted" })
    const BR = named("lot_b_r", "B3LYP", "def2-TZVP", { spin_treatment: "restricted" })
    const BU = named("lot_b_u", "B3LYP", "def2-TZVP", { spin_treatment: "unrestricted" })
    const row3 = (ref: string, geometry: LevelOfTheory, frequency: LevelOfTheory, energy: LevelOfTheory) => thermoRow({
        thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 1,
        levels: { geometry, frequency, energy, energy_source: "sp" },
    } as unknown as ThermoRecord)
    const rows = [row3("a", WG, WU, WU), row3("b", WU, WU, WU), row3("c", BR, BU, BR)]
    const counts = (facetRows: typeof rows) => {
        const options = level.options(facetRows)
        return options.map((option) => [option.label, facetRows.filter((item) => level.values(item).some((token) => option.tokens.includes(token))).length])
    }

    it("lists one option per method and basis across steps and spin treatments, with no step or spin word in its label", () => {
        const options = level.options(rows)
        expect(options.map((option) => [option.label, option.tokens.length])).toEqual([["B3LYP/def2-TZVP", 1], ["ωB97X-D/def2-TZVP", 1]])
        for (const option of options) expect(option.label).not.toMatch(/geometry|frequenc|energy|restricted|spin/i)
    })

    it("counts the records that used a level at any step", () => {
        expect(counts(rows)).toEqual([["B3LYP/def2-TZVP", 1], ["ωB97X-D/def2-TZVP", 2]])
        const frequencyOnly = row3("d", BR, WU, BR)
        expect(counts([...rows, frequencyOnly])).toEqual([["B3LYP/def2-TZVP", 2], ["ωB97X-D/def2-TZVP", 3]])
    })

    it("gives a record one token per level, with no step on it", () => {
        const [token] = level.values(rows[0])
        expect(level.values(rows[0])).toEqual([token])
        expect(token).toBe(level.options(rows).find((option) => option.label === "ωB97X-D/def2-TZVP")?.tokens[0])
        expect(token).not.toMatch(/\.(geometry|frequency|energy)$/)
        expect(token).not.toContain("lot_w")
        expect(token).not.toContain("\u0000")
    })

    it("keys a level that has no ref by the catalogue spelling, never by the raw key", () => {
        const [option] = level.options([row])
        expect(option.label).toBe("DLPNO-CCSD(T)-F12/cc-pVTZ-F12")
        expect(level.values(row)).toEqual(option.tokens)
        expect(option.tokens[0]).not.toContain("\u0000")
    })

    it("keeps levels apart that differ by a qualifier other than spin, and names only that qualifier", () => {
        const d3 = named("lot_d3", "B3LYP", "def2-TZVP", { dispersion: "D3BJ", spin_treatment: "unrestricted" })
        const plain = named("lot_pl", "B3LYP", "def2-TZVP", { spin_treatment: "restricted" })
        const options = level.options([row3("a", d3, d3, d3), row3("b", plain, plain, plain)])
        expect(options.map((option) => option.label)).toEqual(["B3LYP/def2-TZVP", "B3LYP/def2-TZVP · dispersion D3BJ"])
        expect(new Set(options.flatMap((option) => option.tokens)).size).toBe(2)
    })

    it("merges levels that differ only by an unstated spin treatment", () => {
        const unknown = named("lot_w_x", "ωB97X-D", "def2-TZVP", { spin_treatment: "unknown" })
        expect(level.options([row3("a", WG, WG, WG), row3("b", unknown, unknown, unknown)]).map((option) => option.label)).toEqual(["ωB97X-D/def2-TZVP"])
    })
})

describe("the program facet", () => {
    it("lists a program once whatever step it ran in, takes the fitting program from the fitting record, and invents none for a step with no program", () => {
        const rows = [withPrograms("a", null, orca)]
        expect(program.values(rows[0])).toEqual(["s_orca", "s_ark"])
        expect(program.options(rows).map((option) => option.label)).toEqual(["Arkane 4", "ORCA 6"])
        expect(program.values(withPrograms("b", null, orca, null))).toEqual(["s_orca"])
    })

    it("offers one option for a program that ran several steps, with no step word", () => {
        const rows = [withPrograms("a", gaussian, gaussian)]
        expect(program.options(rows).map((option) => option.label)).toEqual(["Arkane 4", "Gaussian 16"])
        expect(program.values(rows[0])).toEqual(["s_g16", "s_ark"])
    })

    it("falls back to the name and version when a release has no ref, and splits two versions of one program", () => {
        const bare = { software: "ORCA", version: "6.1.0" }
        const rows = [withPrograms("a", null, orca), withPrograms("b", null, bare)]
        expect(program.values(rows[1])[0]).toBe("ORCA:6.1.0")
        expect(program.options(rows).map((option) => option.label)).toEqual(["Arkane 4", "ORCA 6.0", "ORCA 6.1"])
    })
})

describe("older links", () => {
    const rows = [withPrograms("a", gaussian, orca), withPrograms("b", null, gaussian)]
    const levelRows = [withPrograms("a", gaussian, orca)]
    const tokensOf = (label: string) => level.options(levelRows).find((option) => option.label === label)?.tokens

    it("reads an old program value by its name across every release and by the role it was read under", () => {
        expect(program.legacy?.(rows, "ORCA", "energy")).toEqual(["s_orca"])
        expect(program.legacy?.(rows, "Gaussian", "energy")).toEqual(["s_g16"])
        expect(program.legacy?.(rows, "Gaussian", "geometry")).toEqual(["s_g16"])
        expect(program.legacy?.(rows, "Gaussian", "any")).toEqual(["s_g16"])
        expect(program.legacy?.(rows, "Gaussian", null)).toEqual(["s_g16"])
        expect(program.legacy?.(rows, "Arkane", "fitting")).toEqual(["s_ark"])
    })

    it("reads an old program value that carried a step as its program, whatever the step", () => {
        expect(program.legacy?.(rows, "s_g16.energy", null)).toEqual(["s_g16"])
        expect(program.legacy?.(rows, "s_g16.geometry", null)).toEqual(["s_g16"])
        expect(program.legacy?.(rows, "s_ark.fitting", null)).toEqual(["s_ark"])
        const bare = [withPrograms("a", null, { software: "ORCA", version: "6.1.0" })]
        expect(program.legacy?.(bare, "ORCA:6.1.0.energy", null)).toEqual(["ORCA:6.1.0"])
    })

    it("reads a pair that does not exist as nothing", () => {
        expect(program.legacy?.(rows, "ORCA", "fitting")).toEqual([])
        expect(program.legacy?.(rows, "ORCA", "geometry")).toEqual([])
        expect(program.legacy?.(rows, "Molpro", null)).toEqual([])
        expect(program.legacy?.(rows, "ORCA", "nonsense")).toEqual([])
        expect(program.legacy?.(rows, "s_gone.energy", null)).toEqual([])
    })

    it("reads an old level value that carried a step as its level, whatever the step", () => {
        expect(level.legacy?.(levelRows, "lot_b3.geometry", null)).toEqual(tokensOf("b3lyp/def2tzvp"))
        expect(level.legacy?.(levelRows, "lot_b3.frequency", null)).toEqual(tokensOf("b3lyp/def2tzvp"))
        expect(level.legacy?.(levelRows, "lot_cc.energy", null)).toEqual(tokensOf("ccsdt/ccpvtz"))
        expect(level.legacy?.(levelRows, "lot_cc.geometry", null)).toEqual([])
        expect(level.legacy?.(levelRows, "lot_gone.energy", null)).toEqual([])
    })

    it("reads a level that names no step under the energy step, and a named role as that step", () => {
        expect(level.legacy?.(levelRows, "lot_cc", null)).toEqual(tokensOf("ccsdt/ccpvtz"))
        expect(level.legacy?.(levelRows, "lot_b3", null)).toEqual([])
        expect(level.legacy?.(levelRows, "lot_b3", "geometry")).toEqual(tokensOf("b3lyp/def2tzvp"))
        expect(level.legacy?.(levelRows, "lot_b3", "any")).toEqual(tokensOf("b3lyp/def2tzvp"))
        expect(level.legacy?.(levelRows, "lot_gone", "any")).toEqual([])
    })

    it("reads the old level value of a spin variant as the one merged level", () => {
        const WG = { method: "wb97x-d", basis: "def2-tzvp", method_name: "ωB97X-D", basis_name: "def2-TZVP", level_of_theory_ref: "lot_g" }
        const WU = { ...WG, level_of_theory_ref: "lot_u", spin_treatment: "unrestricted" }
        const spin = [thermoRow({
            thermo_ref: "s", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 1,
            levels: { geometry: WG, frequency: WU, energy: WU, energy_source: "sp" },
        } as unknown as ThermoRecord)]
        const [merged] = level.options(spin)
        expect(level.legacy?.(spin, "lot_g.geometry", null)).toEqual(merged.tokens)
        expect(level.legacy?.(spin, "lot_u.frequency", null)).toEqual(merged.tokens)
        expect(level.legacy?.(spin, "lot_u", null)).toEqual(merged.tokens)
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
        expect(facet.legacy?.([transport], "lot_cc", null)).toEqual(facet.options([transport])[0].tokens)
        expect(facet.legacy?.([transport], "lot_cc.dipole", null)).toEqual(facet.options([transport])[0].tokens)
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

    it("offers the same four filters, and lists a level and a program once whatever calculation they served", () => {
        const facets = Object.fromEntries(TRANSPORT_FACETS.map((candidate) => [candidate.id, candidate]))
        expect(Object.keys(facets)).toEqual(["status", "level", "program", "tool"])
        expect(FACETS_BY_KIND.transport).toBe(TRANSPORT_FACETS)
        expect(facets.level.options([transport]).map((option) => option.label)).toEqual(["ccsdt/ccpvtz"])
        expect(facets.program.options([transport]).map((option) => option.label)).toEqual(["Arkane 4", "ORCA 6"])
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
