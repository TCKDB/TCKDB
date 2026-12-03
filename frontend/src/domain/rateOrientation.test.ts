import { describe, expect, it } from "vitest"
import { orientationBasisWord, RATE_ARROW, rateEquationSides, rateOrientationKey, rateOrientationText, reversibleWord } from "./rateOrientation"

const species = (ref: string, stoichiometry = 1) => ({ species_entry_ref: ref, stoichiometry })
const participant = (ref: string, smiles: string, formula: string, index: number) => ({
    species_entry_ref: ref, smiles, formula, stoichiometry: 1, participant_index: index,
})
const participants = [participant("spe_h", "[H]", "H", 0), participant("spe_h2", "[H][H]", "H2", 0)]
const forward = { consumes: [species("spe_h", 2)], produces: [species("spe_h2")], basis: "entry_as_written", reaction_entry_ref: "rxe_one" }
const reverse = { consumes: [species("spe_h2")], produces: [species("spe_h", 2)], basis: "entry_reversed", reaction_entry_ref: "rxe_one" }
const notStated = { consumes: null, produces: null, basis: "not_recorded", reaction_entry_ref: "rxe_one" }
const labels = new Map([["spe_h", "H"], ["spe_h2", "H2"]])
const label = (ref: string) => labels.get(ref) ?? ref

describe("rateEquationSides", () => {
    it("takes each species from the entry's participants and the count from the rate", () => {
        const sides = rateEquationSides(forward, participants)
        expect(sides?.consumes).toEqual([{ ...participants[0], stoichiometry: 2, participant_index: 1 }])
        expect(sides?.produces).toEqual([{ ...participants[1], stoichiometry: 1, participant_index: 1 }])
    })

    it("puts what a reverse rate consumes first", () => {
        expect(rateEquationSides(reverse, participants)?.consumes[0].species_entry_ref).toBe("spe_h2")
    })

    it("is null when no direction is stated, when the block is absent, and when a species is not a participant", () => {
        expect(rateEquationSides(notStated, participants)).toBeNull()
        expect(rateEquationSides(null, participants)).toBeNull()
        expect(rateEquationSides(forward, [participants[0]])).toBeNull()
    })
})

describe("rateOrientationKey", () => {
    it("is the same for one rate whichever order a side lists its species in, and differs for the opposite rate", () => {
        const ab = { consumes: [species("spe_a"), species("spe_b")], produces: [species("spe_c")], basis: "entry_as_written" }
        const ba = { consumes: [species("spe_b"), species("spe_a")], produces: [species("spe_c")], basis: "entry_reversed" }
        expect(rateOrientationKey(ab)).toBe(rateOrientationKey(ba))
        expect(rateOrientationKey(forward)).not.toBe(rateOrientationKey(reverse))
        expect(rateOrientationKey(notStated)).toBeNull()
    })

    it("compares at species level when given the species of each entry", () => {
        const speciesOf = (ref: string) => ({ spe_a: "spc_a", spe_a2: "spc_a", spe_b: "spc_b" })[ref] ?? ref
        const one = { consumes: [species("spe_a")], produces: [species("spe_b")], basis: "entry_as_written" }
        const other = { consumes: [species("spe_a2")], produces: [species("spe_b")], basis: "entry_as_written" }
        expect(rateOrientationKey(one)).not.toBe(rateOrientationKey(other))
        expect(rateOrientationKey(one, speciesOf)).toBe(rateOrientationKey(other, speciesOf))
        expect(rateOrientationKey(one, speciesOf)).toBe("1 spc_a>1 spc_b")
    })
})

describe("the words and arrow of a rate", () => {
    it("draws a rate with the one-way arrow: the sides name what the coefficient consumes", () => {
        expect(RATE_ARROW).toBe("one_way")
    })

    it("never reads a null reversible as no", () => {
        expect(reversibleWord(true)).toBe("Yes")
        expect(reversibleWord(false)).toBe("No")
        expect(reversibleWord(null)).toBe("Not stated")
        expect(reversibleWord(undefined)).toBe("Not stated")
    })

    it("words every basis the archive sends and leaves an unknown one to be shown as code", () => {
        expect(orientationBasisWord("entry_as_written")).toBe("Forward, as this entry is written")
        expect(orientationBasisWord("entry_reversed")).toBe("Reverse, opposite to how this entry is written")
        expect(orientationBasisWord("symmetric")).toBe("Both sides of this entry are the same species")
        expect(orientationBasisWord("not_recorded")).toBe("Not stated")
        expect(orientationBasisWord("net_of_entry")).toBeNull()
    })

    it("writes the rate as text with coefficients", () => {
        expect(rateOrientationText({ rate_orientation: forward, reversible: true }, label)).toBe("2 H → H2")
        expect(rateOrientationText({ rate_orientation: reverse, reversible: null }, label)).toBe("H2 → 2 H")
        expect(rateOrientationText({ rate_orientation: notStated, reversible: true }, label)).toBeNull()
    })
})
