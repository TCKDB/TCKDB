import { describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../api/scientificSchemas"
import { energyLevelsText, recordCountsText } from "./browseRecordSummary"

const level = (fields: Partial<LevelOfTheory> & Record<string, unknown>): LevelOfTheory => ({ method: "wb97xd", basis: "def2tzvp", level_of_theory_ref: "lot_x", ...fields }) as LevelOfTheory

describe("recordCountsText", () => {
    it("joins the kinds that have records", () => {
        expect(recordCountsText([["thermo", 2], ["statmech", 1]])).toBe("2 thermo · 1 statmech")
    })

    it("leaves out a zero or a missing count rather than printing 0", () => {
        expect(recordCountsText([["thermo", 2], ["statmech", 0]])).toBe("2 thermo")
        expect(recordCountsText([["thermo", undefined], ["statmech", 3]])).toBe("3 statmech")
    })

    it("says nothing when every count is zero or missing", () => {
        expect(recordCountsText([["thermo", 0], ["statmech", 0]])).toBeNull()
        expect(recordCountsText([["thermo", undefined], ["statmech", null]])).toBeNull()
    })
})

describe("energyLevelsText", () => {
    it("says nothing for no levels", () => {
        expect(energyLevelsText([], 0)).toBeNull()
        expect(energyLevelsText(undefined, undefined)).toBeNull()
    })

    it("prints the catalogue spelling and keeps the server's order", () => {
        const text = energyLevelsText(
            [level({ level_of_theory_ref: "lot_a", method: "dlpno-ccsd(t)-f12", basis: "cc-pvtz-f12", method_name: "DLPNO-CCSD(T)-F12", basis_name: "cc-pVTZ-F12" }), level({ method_name: "ωB97X-D", basis_name: "def2-TZVP" })],
            0,
        )
        expect(text).toBe("DLPNO-CCSD(T)-F12/cc-pVTZ-F12, ωB97X-D/def2-TZVP")
    })

    it("prints the stored spelling for a level the catalogue does not know", () => {
        expect(energyLevelsText([level({ method: "MyMethod", basis: "my-basis" })], 0)).toBe("MyMethod/my-basis")
    })

    it("adds 'and N more' only when more levels exist", () => {
        const levels = [level({ level_of_theory_ref: "lot_a", method: "a" }), level({ level_of_theory_ref: "lot_b", method: "b" }), level({ level_of_theory_ref: "lot_c", method: "c" })]
        expect(energyLevelsText(levels, 2)).toBe("a/def2tzvp, b/def2tzvp, c/def2tzvp and 2 more")
        expect(energyLevelsText(levels, 0)).toBe("a/def2tzvp, b/def2tzvp, c/def2tzvp")
        expect(energyLevelsText(levels, undefined)).toBe("a/def2tzvp, b/def2tzvp, c/def2tzvp")
    })

    it("names a composite level by its scheme", () => {
        const composite = level({ method: "cbs-qb3", basis: null, composite_scheme: { composite_scheme_ref: "cs_1", kind: "named_method", name: "CBS-QB3" } })
        expect(energyLevelsText([composite], 0)).toBe("CBS-QB3")
    })

    it("tells two levels with the same label apart by the qualifier that differs", () => {
        const text = energyLevelsText(
            [level({ level_of_theory_ref: "lot_r", spin_treatment: "restricted" }), level({ level_of_theory_ref: "lot_u", spin_treatment: "unrestricted" })],
            0,
        )
        expect(text).toBe("wb97xd/def2tzvp · restricted, wb97xd/def2tzvp · unrestricted")
    })

    it("never ranks a level", () => {
        const text = energyLevelsText([level({}), level({ level_of_theory_ref: "lot_y", method: "b3lyp" })], 4) ?? ""
        expect(text).not.toMatch(/best|top|recommended|preferred/i)
    })
})
