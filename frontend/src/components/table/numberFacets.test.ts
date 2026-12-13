import { describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { ThermoRecord } from "../../api/thermoApi"
import { thermoRow } from "../../domain/entryNumbers"
import { levelKey } from "../../domain/levelLabel"
import { NUMBER_FACETS } from "./numberFacets"

const level = NUMBER_FACETS.find((facet) => facet.id === "level")!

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
