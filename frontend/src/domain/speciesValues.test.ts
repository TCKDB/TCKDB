import { describe, expect, it } from "vitest"
import type { SpeciesValues } from "../api/speciesValuesApi"
import type { ThermoRecord } from "../api/thermoApi"
import { speciesValueRows } from "./speciesValues"

const record = (ref: string) => ({
    thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" }, h298_kj_mol: 218, s298_j_mol_k: 114.7,
}) as unknown as ThermoRecord

const values = (entries: [string, string | null][]) => ({
    thermo: { records: entries.map(([ref, entryRef]) => ({ entryRef, record: record(ref) })) },
    statmech: { records: [] },
}) as unknown as SpeciesValues

describe("speciesValueRows", () => {
    it("keeps records of different versions apart, and records of one version together", () => {
        const rows = speciesValueRows(values([["thm_1", "spe_a"], ["thm_2", "spe_a"], ["thm_3", "spe_b"], ["thm_4", null]]))
        expect(rows[0].identity).toBe(rows[1].identity)
        expect(rows[0].identity).not.toBe(rows[2].identity)
        expect(rows[2].identity).not.toBe(rows[3].identity)
    })
})
