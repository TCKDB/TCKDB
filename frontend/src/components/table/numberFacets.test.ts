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

// A level with no catalogue ref, named by the catalogue's own spelling.
const unreferenced = { method: "dlpno-ccsd(t)-f12", basis: "cc-pvtz-f12", display: "dlpno-ccsd(t)-f12/cc-pvtz-f12", method_name: "DLPNO-CCSD(T)-F12", basis_name: "cc-pVTZ-F12" } as unknown as LevelOfTheory
const row = thermoRow({
    thermo_ref: "t", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 1,
    levels: { geometry: unreferenced, frequency: unreferenced, energy: unreferenced, energy_source: "sp" },
    provenance: {},
} as unknown as ThermoRecord)

describe("the level facet", () => {
    it("names a level that has no ref by the same key its values use, not by the raw key", () => {
        const [value] = level.values(row, "energy")
        expect(value).toBe(levelKey(unreferenced))
        const label = level.labels([row], "energy").get(value)
        expect(label).toBeDefined()
        expect(label).not.toContain("\u0000")
    })

    it("names the levels of every role whatever role is read", () => {
        const [value] = level.values(row, "geometry")
        expect(level.labels([row], "energy").get(value)).toBe(level.labels([row], "geometry").get(value))
    })
})

describe("the enum facets", () => {
    const thermo = (ref: string, extra: Record<string, unknown>) => thermoRow({
        thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 1, phase: "gas", ...extra,
    } as unknown as ThermoRecord)
    const rows = [thermo("a", {}), thermo("b", { phase: "liquid", model_kind: "points" }), thermo("c", { phase: "gas", model_kind: "nasa" })]
    const facet = (id: string) => THERMO_FACETS.find((candidate) => candidate.id === id)!

    it("offers only the codes present, with their wording, and keeps the code as the value", () => {
        expect(facet("phase").values(rows[1], "")).toEqual(["liquid"])
        expect([...facet("phase").labels(rows, "")]).toEqual([["gas", "Gas"], ["liquid", "Liquid"]])
        expect([...facet("model").labels(rows, "")].map(([code]) => code)).toEqual(["nasa", "points"])
    })

    it("has no value for a record that states none, so the record matches no ticked code", () => {
        expect(facet("phase").values(thermo("d", { phase: null }), "")).toEqual([])
    })

    it("puts the enum filters under More filters and the others on buttons", () => {
        expect(THERMO_FACETS.filter((candidate) => candidate.more).map((candidate) => candidate.id)).toEqual(["phase", "model"])
        expect(STATMECH_FACETS.filter((candidate) => candidate.more).map((candidate) => candidate.id)).toEqual(["treatment", "rotor"])
    })

    it("reads statmech treatment and rigid-rotor kind from their codes", () => {
        const stat = statmechRow({ statmech: { statmech_ref: "s", scientific_origin: "computed", statmech_treatment: "rrho_1d", rigid_rotor_kind: "atom", review: { status: "not_reviewed" } } } as unknown as StatmechRecord)
        expect(STATMECH_FACETS.find((candidate) => candidate.id === "treatment")?.values(stat, "")).toEqual(["rrho_1d"])
        expect(STATMECH_FACETS.find((candidate) => candidate.id === "rotor")?.values(stat, "")).toEqual(["atom"])
    })
})

describe("the transport facets", () => {
    it("have one level role, so the menu shows no role choice, and program any or fitting", () => {
        const facets = Object.fromEntries(TRANSPORT_FACETS.map((candidate) => [candidate.id, candidate]))
        expect(facets.level.roles?.map((role) => role.id)).toEqual(["any"])
        expect(facets.program.roles?.map((role) => role.id)).toEqual(["any", "fitting"])
        expect(Object.keys(facets)).toEqual(["status", "level", "program", "tool"])
        expect(FACETS_BY_KIND.transport).toBe(TRANSPORT_FACETS)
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
