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
const fitting = THERMO_FACETS.find((facet) => facet.id === "fitting")!
const version = THERMO_FACETS.find((facet) => facet.id === "version")!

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

const molpro = { software_release_ref: "s_mp", software: "Molpro", version: "2022.3" }
const qchem = { software_release_ref: "s_qc", software: "Q-Chem", version: "6.1" }
const gaussian09 = { software_release_ref: "s_g09", software: "Gaussian", version: "09" }
const unversioned = { software_release_ref: "s_gnone", software: "Gaussian", version: null }
const countOf = (facet: typeof program, rows: ReturnType<typeof withPrograms>[], label: string) => {
    const option = facet.options(rows).find((candidate) => candidate.label === label)
    return rows.filter((item) => facet.values(item).some((token) => option?.tokens.includes(token))).length
}

describe("the electronic structure program facet", () => {
    it("is named for the role and lists electronic-structure programs by name, never the program that fitted the record", () => {
        expect(program.label).toBe("Electronic structure program")
        expect(program.chipLabel).toBe("Electronic structure program")
        const rows = [withPrograms("a", null, orca)]
        expect(program.values(rows[0])).toEqual(["ORCA"])
        expect(program.options(rows).map((option) => option.label)).toEqual(["ORCA"])
        expect(program.options(rows).flatMap((option) => option.tokens)).not.toContain("Arkane")
    })

    it("offers one option per name across versions and steps", () => {
        const rows = [withPrograms("a", gaussian, orca), withPrograms("b", gaussian09, gaussian), withPrograms("c", molpro, qchem)]
        expect(program.options(rows).map((option) => [option.label, option.tokens])).toEqual([
            ["Gaussian", ["Gaussian"]], ["Molpro", ["Molpro"]], ["ORCA", ["ORCA"]], ["Q-Chem", ["Q-Chem"]],
        ])
        expect(program.values(rows[1])).toEqual(["Gaussian"])
    })

    it("counts the records that used a program in any step, once each", () => {
        const rows = [withPrograms("a", gaussian, orca), withPrograms("b", gaussian09, gaussian), withPrograms("c", null, orca)]
        expect(countOf(program, rows, "Gaussian")).toBe(2)
        expect(countOf(program, rows, "ORCA")).toBe(2)
    })

    it("invents no program for a step with none", () => {
        expect(program.values(withPrograms("b", null, null))).toEqual([])
    })

    it("names a release that has no ref by its program name", () => {
        const bare = { software: "ORCA", version: "6.1.0" }
        expect(program.values(withPrograms("b", null, bare))).toEqual(["ORCA"])
    })
})

describe("the statmech program facet", () => {
    it("is named for the role, lists the fitting program by name and has no electronic-structure program in it", () => {
        expect(fitting.label).toBe("Statmech program")
        expect(fitting.chipLabel).toBe("Statmech program")
        const rows = [withPrograms("a", gaussian, orca), withPrograms("b", null, orca, { ...arkane, version: "4.0.2" })]
        expect(fitting.values(rows[0])).toEqual(["Arkane"])
        expect(fitting.options(rows).map((option) => [option.label, option.tokens])).toEqual([["Arkane", ["Arkane"]]])
        expect(countOf(fitting, rows, "Arkane")).toBe(2)
    })

    it("has no value for a record with no fitting program, and hides itself on a table where none has one", () => {
        expect(fitting.values(withPrograms("a", null, orca, null))).toEqual([])
        expect(fitting.options([withPrograms("a", null, orca, null)])).toEqual([])
        expect(fitting.hideEmpty).toBe(true)
    })

    it("lists an electronic-structure program only when some record was fitted with it", () => {
        const rows = [withPrograms("a", gaussian, orca, { software_release_ref: "s_mess", software: "MESS", version: "1.0" }), withPrograms("b", null, orca, gaussian)]
        expect(fitting.options(rows).map((option) => option.label)).toEqual(["Gaussian", "MESS"])
        expect(program.options(rows).map((option) => option.label)).toEqual(["Gaussian", "ORCA"])
    })

    it("adopts what an older link's program filter could not read", () => {
        expect(fitting.adopts).toBe("program")
    })
})

describe("the program version facet", () => {
    it("sits under More filters and is named Program version", () => {
        expect(version.label).toBe("Program version")
        expect(version.chipLabel).toBe("Program version")
        expect(version.more).toBe(true)
    })

    it("lists both kinds of program, one option per name and version, worded as the program and its version", () => {
        const rows = [withPrograms("a", gaussian09, gaussian), withPrograms("b", molpro, qchem)]
        expect(version.options(rows).map((option) => option.label)).toEqual(["Arkane 4", "Gaussian 09", "Gaussian 16", "Molpro 2022.3", "Q-Chem 6.1"])
    })

    it("keeps ORCA 6.1 and Q-Chem 6.1 apart and merges ORCA 6.0.0 with ORCA 6", () => {
        const rows = [
            withPrograms("a", null, { ...orca, version: "6.1" }, null),
            withPrograms("b", null, { ...qchem, version: "6.1" }, null),
            withPrograms("c", null, { ...orca, software_release_ref: "s_o2", version: "6.0.0" }, null),
            withPrograms("d", null, { ...orca, software_release_ref: "s_o3", version: "6" }, null),
        ]
        const options = version.options(rows)
        expect(options.map((option) => option.label)).toEqual(["ORCA 6", "ORCA 6.1", "Q-Chem 6.1"])
        expect(new Set(options.flatMap((option) => option.tokens)).size).toBe(3)
        expect(version.values(rows[2])).toEqual(version.values(rows[3]))
        expect(version.values(rows[0])).not.toEqual(version.values(rows[1]))
        expect(countOf(version, rows, "ORCA 6")).toBe(2)
    })

    it("says so for a release with no version, and keeps it apart from the versioned ones", () => {
        const rows = [withPrograms("a", null, unversioned, null), withPrograms("b", null, gaussian, null)]
        expect(version.options(rows).map((option) => option.label)).toEqual(["Gaussian (version not recorded)", "Gaussian 16"])
        expect(version.values(rows[0])).not.toEqual(version.values(rows[1]))
    })

    it("does not list the workflow tool", () => {
        const row = thermoRow({
            thermo_ref: "t", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 1,
            levels: { geometry: B3, frequency: B3, energy: CC, energy_source: "sp" },
            provenance: { software_release: arkane, workflow_tool_release: { workflow_tool: "ARC", version: "1.1.0", workflow_tool_release_ref: "w_arc" } },
        } as unknown as ThermoRecord)
        expect(row.method.tool?.name).toBe("ARC")
        expect(version.options([row]).map((option) => option.label)).toEqual(["Arkane 4"])
    })

    it("counts the records that have a version, once each", () => {
        const rows = [withPrograms("a", gaussian, orca), withPrograms("b", gaussian, gaussian), withPrograms("c", null, orca)]
        expect(countOf(version, rows, "Gaussian 16")).toBe(2)
        expect(countOf(version, rows, "Arkane 4")).toBe(3)
        expect(countOf(version, rows, "ORCA 6")).toBe(2)
    })

    it("lists only the versions of a ticked program, whichever program filter ticked it, and everything when none is", () => {
        const rows = [withPrograms("a", gaussian, orca), withPrograms("b", gaussian09, gaussian)]
        const g16 = version.options(rows).find((option) => option.label === "Gaussian 16")!.tokens
        const g09 = version.options(rows).find((option) => option.label === "Gaussian 09")!.tokens
        const o6 = version.options(rows).find((option) => option.label === "ORCA 6")!.tokens
        const ark = version.options(rows).find((option) => option.label === "Arkane 4")!.tokens
        expect(version.within?.(rows, {})).toBeNull()
        expect(version.within?.(rows, { program: [], fitting: [] })).toBeNull()
        const gaussianOnly = version.within?.(rows, { program: ["Gaussian"] })
        expect([...gaussianOnly!].sort()).toEqual([...g16, ...g09].sort())
        expect(gaussianOnly!.has(o6[0])).toBe(false)
        expect(gaussianOnly!.has(ark[0])).toBe(false)
        const both = version.within?.(rows, { program: ["Gaussian"], fitting: ["Arkane"] })
        expect([...both!].sort()).toEqual([...g16, ...g09, ...ark].sort())
        expect([...version.within!(rows, { fitting: ["Arkane"] })!]).toEqual(ark)
    })
})

describe("older links", () => {
    const rows = [withPrograms("a", gaussian, orca), withPrograms("b", null, gaussian)]
    const levelRows = [withPrograms("a", gaussian, orca)]
    const tokensOf = (label: string) => level.options(levelRows).find((option) => option.label === label)?.tokens

    it("reads an old program value by its name, in the filter for the role it was read under", () => {
        expect(program.legacy?.(rows, "ORCA", "energy")).toEqual(["ORCA"])
        expect(program.legacy?.(rows, "Gaussian", "energy")).toEqual(["Gaussian"])
        expect(program.legacy?.(rows, "Gaussian", "geometry")).toEqual(["Gaussian"])
        expect(program.legacy?.(rows, "Gaussian", "any")).toEqual(["Gaussian"])
        expect(program.legacy?.(rows, "Gaussian", null)).toEqual(["Gaussian"])
        expect(program.legacy?.(rows, "Arkane", "fitting")).toEqual([])
        expect(program.legacy?.(rows, "Arkane", null)).toEqual([])
        expect(fitting.legacy?.(rows, "Arkane", "fitting")).toEqual(["Arkane"])
        expect(fitting.legacy?.(rows, "Arkane", "any")).toEqual(["Arkane"])
        expect(fitting.legacy?.(rows, "Arkane", null)).toEqual(["Arkane"])
        expect(fitting.legacy?.(rows, "Gaussian", "energy")).toEqual([])
    })

    it("reads an old release key as the program's name, in the filter for the role it ran in", () => {
        expect(program.legacy?.(rows, "s_g16", null)).toEqual(["Gaussian"])
        expect(program.legacy?.(rows, "s_orca", null)).toEqual(["ORCA"])
        expect(program.legacy?.(rows, "s_ark", null)).toEqual([])
        expect(fitting.legacy?.(rows, "s_ark", null)).toEqual(["Arkane"])
        expect(fitting.legacy?.(rows, "s_g16", null)).toEqual([])
        const bare = [withPrograms("a", null, { software: "ORCA", version: "6.1.0" })]
        expect(program.legacy?.(bare, "ORCA:6.1.0", null)).toEqual(["ORCA"])
    })

    it("reads an old program value that carried a step as its program's name, in the filter that step belongs to", () => {
        expect(program.legacy?.(rows, "s_g16.energy", null)).toEqual(["Gaussian"])
        expect(program.legacy?.(rows, "s_g16.geometry", null)).toEqual(["Gaussian"])
        expect(program.legacy?.(rows, "s_ark.fitting", null)).toEqual([])
        expect(fitting.legacy?.(rows, "s_ark.fitting", null)).toEqual(["Arkane"])
        expect(fitting.legacy?.(rows, "s_g16.energy", null)).toEqual([])
        const bare = [withPrograms("a", null, { software: "ORCA", version: "6.1.0" })]
        expect(program.legacy?.(bare, "ORCA:6.1.0.energy", null)).toEqual(["ORCA"])
    })

    it("reads a pair that does not exist as nothing", () => {
        expect(program.legacy?.(rows, "ORCA", "fitting")).toEqual([])
        expect(fitting.legacy?.(rows, "ORCA", "fitting")).toEqual([])
        expect(program.legacy?.(rows, "ORCA", "geometry")).toEqual([])
        expect(program.legacy?.(rows, "Molpro", null)).toEqual([])
        expect(program.legacy?.(rows, "ORCA", "nonsense")).toEqual([])
        expect(program.legacy?.(rows, "s_gone.energy", null)).toEqual([])
        expect(fitting.legacy?.(rows, "s_gone.fitting", null)).toEqual([])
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
        expect(THERMO_FACETS.filter((candidate) => candidate.more).map((candidate) => candidate.id)).toEqual(["version", "phase", "model"])
        expect(STATMECH_FACETS.filter((candidate) => candidate.more).map((candidate) => candidate.id)).toEqual(["version", "treatment", "rotor"])
        expect(TRANSPORT_FACETS.filter((candidate) => candidate.more).map((candidate) => candidate.id)).toEqual(["version"])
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

    it("offers the same filters, and lists a level and a program once whatever calculation they served", () => {
        const facets = Object.fromEntries(TRANSPORT_FACETS.map((candidate) => [candidate.id, candidate]))
        expect(Object.keys(facets)).toEqual(["status", "level", "program", "fitting", "tool", "version"])
        expect(FACETS_BY_KIND.transport).toBe(TRANSPORT_FACETS)
        expect(facets.level.options([transport]).map((option) => option.label)).toEqual(["ccsdt/ccpvtz"])
        expect(facets.program.options([transport]).map((option) => option.label)).toEqual(["ORCA"])
        expect(facets.program.values(transport)).toEqual(["ORCA"])
        expect(facets.fitting.options([transport]).map((option) => option.label)).toEqual(["Arkane"])
        expect(facets.fitting.label).toBe("Statmech program")
        expect(facets.version.options([transport]).map((option) => option.label)).toEqual(["Arkane 4", "ORCA 6"])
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

describe("the lists of facets", () => {
    it("put the two program filters after the level, then the tool, then the version, which sits under More filters", () => {
        expect(THERMO_FACETS.map((facet) => facet.id)).toEqual(["status", "level", "program", "fitting", "tool", "version", "phase", "model"])
        expect(STATMECH_FACETS.map((facet) => facet.id)).toEqual(["status", "level", "program", "fitting", "tool", "version", "treatment", "rotor"])
        expect(TRANSPORT_FACETS.map((facet) => facet.id)).toEqual(["status", "level", "program", "fitting", "tool", "version"])
    })

    it("reserve the keys they use", () => {
        for (const id of ["fitting", "version"]) expect(RESERVED_KEYS as readonly string[]).toContain(id)
    })
})
