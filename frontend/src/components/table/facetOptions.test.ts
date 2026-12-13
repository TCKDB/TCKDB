import { describe, expect, it } from "vitest"
import { buildPairOptions, listOptions, splitToken, type Pair } from "./facetOptions"

type Row = { pairs: Pair[] }
const row = (...pairs: [string, string][]): Row => ({ pairs: pairs.map(([value, step]) => ({ value, step })) })
const NAMES = { value: (id: string) => id.toUpperCase() }
const build = (rows: Row[]) => buildPairOptions(rows, (item) => item.pairs, NAMES)
const labels = (rows: Row[]) => build(rows).map((option) => option.label)

describe("buildPairOptions", () => {
    it("offers one option per value and step that occurs, and never a pair no record has", () => {
        const options = build([row(["orca", "energy"], ["arkane", "fitting"]), row(["orca", "energy"], ["gauss", "geometry"], ["arkane", "fitting"])])
        expect(options.map((option) => option.label)).toEqual(["ARKANE · fitting", "GAUSS · geometry", "ORCA · energy"])
        expect(options.map((option) => option.tokens)).toEqual([["arkane.fitting"], ["gauss.geometry"], ["orca.energy"]])
    })

    it("gives a value used in several steps one option per step when the records differ", () => {
        const options = build([row(["b3", "geometry"], ["b3", "frequency"], ["b3", "energy"]), row(["b3", "geometry"], ["b3", "frequency"])])
        expect(options.map((option) => option.label)).toEqual(["B3 · geometry", "B3 · frequencies", "B3 · energy"])
    })

    it("merges a value used in exactly the same steps on every record into one option naming them in step order", () => {
        const options = build([row(["orca", "energy"], ["orca", "geometry"], ["orca", "frequency"]), row(["orca", "frequency"], ["orca", "geometry"], ["orca", "energy"])])
        expect(options).toHaveLength(1)
        expect(options[0].label).toBe("ORCA · geometry, frequencies, energy")
        expect(options[0].tokens).toEqual(["orca.geometry", "orca.frequency", "orca.energy"])
    })

    it("keeps the words of each token of a merged option, for a link that ticked only some of them", () => {
        const [option] = build([row(["orca", "energy"], ["orca", "geometry"], ["orca", "frequency"])])
        expect(option.tokenLabels).toEqual({ "orca.geometry": "ORCA · geometry", "orca.frequency": "ORCA · frequencies", "orca.energy": "ORCA · energy" })
    })

    it("does not merge a value whose steps differ even when one record has them all", () => {
        expect(labels([row(["orca", "geometry"], ["orca", "energy"]), row(["orca", "energy"])])).toEqual(["ORCA · geometry", "ORCA · energy"])
    })

    it("does not merge a value that is used in one step only", () => {
        const options = build([row(["orca", "energy"]), row(["orca", "energy"])])
        expect(options.map((option) => option.label)).toEqual(["ORCA · energy"])
        expect(options[0].tokens).toEqual(["orca.energy"])
    })

    it("orders steps geometry, frequencies, energy, fitting, then other steps as they first appear", () => {
        const rows = [row(["x", "fitting"], ["x", "dipole"], ["x", "energy"], ["x", "polarizability"], ["x", "geometry"]), row(["x", "fitting"])]
        expect(labels(rows)).toEqual(["X · geometry", "X · energy", "X · fitting", "X · dipole", "X · polarizability"])
    })

    it("counts a record once however many of an option's steps it uses, and lists the same pair once", () => {
        const options = build([row(["a", "energy"], ["a", "energy"])])
        expect(options).toHaveLength(1)
        expect(options[0].tokens).toEqual(["a.energy"])
    })

    it("sorts by label, then by step order", () => {
        expect(labels([row(["b", "energy"]), row(["a", "fitting"]), row(["a", "energy"])])).toEqual(["A · energy", "A · fitting", "B · energy"])
    })

    it("uses the names it is given for values and steps", () => {
        const options = buildPairOptions([row(["a", "frequency"])], (item) => item.pairs, { value: () => "ωB97X-D/def2-TZVP", step: (step) => `step ${step}` })
        expect(options[0].label).toBe("ωB97X-D/def2-TZVP · step frequency")
    })

    it("builds nothing for no records", () => {
        expect(build([])).toEqual([])
        expect(build([row()])).toEqual([])
    })
})

describe("listOptions", () => {
    it("lists each value once by its words, sorted, as a plain option", () => {
        const options = listOptions([["b", "Beta"], ["a", "Alpha"], ["b", "Beta"]])
        expect(options).toEqual([{ id: "a", tokens: ["a"], label: "Alpha" }, { id: "b", tokens: ["b"], label: "Beta" }])
    })
})

describe("splitToken", () => {
    it("reads a token at its last dot when the rest is a known step", () => {
        expect(splitToken("lot_a.energy", ["energy", "fitting"])).toEqual({ value: "lot_a", step: "energy" })
        expect(splitToken("ORCA:6.0.0.energy", ["energy"])).toEqual({ value: "ORCA:6.0.0", step: "energy" })
    })

    it("reads a value that merely contains dots as no pair", () => {
        expect(splitToken("ORCA:6.0.0", ["energy"])).toBeNull()
        expect(splitToken("ORCA", ["energy"])).toBeNull()
        expect(splitToken("lot_a.", ["energy"])).toBeNull()
    })
})
