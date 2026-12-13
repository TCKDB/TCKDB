import { describe, expect, it } from "vitest"
import { buildEquationSides, equationText, schemeAriaLabel, writtenEquation, type EquationParticipantInput } from "./reactionEquation"

function participant(overrides: Partial<EquationParticipantInput> & Pick<EquationParticipantInput, "species_entry_ref" | "smiles" | "participant_index">): EquationParticipantInput {
    return { stoichiometry: 1, ...overrides }
}

describe("buildEquationSides", () => {
    it("passes through a single reactant/product on each side unchanged", () => {
        const sides = buildEquationSides(
            [participant({ species_entry_ref: "spe_a", smiles: "O", formula: "H2O", participant_index: 0 })],
            [participant({ species_entry_ref: "spe_b", smiles: "C", formula: "CH4", participant_index: 0 })],
        )
        expect(sides.reactants).toEqual([{ speciesEntryRef: "spe_a", chips: [], smiles: "O", coefficient: 1 }])
        expect(sides.products).toEqual([{ speciesEntryRef: "spe_b", chips: [], smiles: "C", coefficient: 1 }])
    })

    // `[NH2] + [NH2] <=> NN` -- two SEPARATE
    // participant rows sharing one `species_entry_ref` (a depositor writing
    // the equation out atom by atom, stoichiometry 1 each), collapsed into
    // ONE displayed reactant with an EXACT summed coefficient of 2, never a
    // guess and never a re-count of rows independent of each row's own
    // `stoichiometry`.
    it("collapses repeated identical species_entry_refs on one side into one participant with a summed coefficient", () => {
        const sides = buildEquationSides(
            [
                participant({ species_entry_ref: "spe_nh2", smiles: "[NH2]", formula: "H2N", participant_index: 0 }),
                participant({ species_entry_ref: "spe_nh2", smiles: "[NH2]", formula: "H2N", participant_index: 1 }),
            ],
            [participant({ species_entry_ref: "spe_nn", smiles: "NN", formula: "H4N2", participant_index: 0 })],
        )
        expect(sides.reactants).toHaveLength(1)
        expect(sides.reactants[0]).toMatchObject({ speciesEntryRef: "spe_nh2", coefficient: 2 })
        expect(sides.products).toEqual([{ speciesEntryRef: "spe_nn", chips: [], smiles: "NN", coefficient: 1 }])
    })

    it("a single row already carrying stoichiometry 2 collapses to the same shape trivially", () => {
        const sides = buildEquationSides(
            [participant({ species_entry_ref: "spe_nh2", smiles: "[NH2]", formula: "H2N", participant_index: 0, stoichiometry: 2 })],
            [],
        )
        expect(sides.reactants[0]).toMatchObject({ coefficient: 2 })
    })

    it("sums stoichiometry across more than two repeated rows", () => {
        const sides = buildEquationSides(
            [
                participant({ species_entry_ref: "spe_x", smiles: "X", participant_index: 2, stoichiometry: 1 }),
                participant({ species_entry_ref: "spe_x", smiles: "X", participant_index: 0, stoichiometry: 2 }),
                participant({ species_entry_ref: "spe_x", smiles: "X", participant_index: 1, stoichiometry: 1 }),
            ],
            [],
        )
        expect(sides.reactants).toHaveLength(1)
        expect(sides.reactants[0].coefficient).toBe(4)
    })

    it("orders participants by participant_index, not input array order", () => {
        const sides = buildEquationSides(
            [
                participant({ species_entry_ref: "spe_second", smiles: "B", participant_index: 1 }),
                participant({ species_entry_ref: "spe_first", smiles: "A", participant_index: 0 }),
            ],
            [],
        )
        expect(sides.reactants.map((p) => p.speciesEntryRef)).toEqual(["spe_first", "spe_second"])
    })

    it("keeps distinct species on one side as separate participants, uncollapsed", () => {
        const sides = buildEquationSides(
            [
                participant({ species_entry_ref: "spe_a", smiles: "A", participant_index: 0 }),
                participant({ species_entry_ref: "spe_b", smiles: "B", participant_index: 1 }),
            ],
            [],
        )
        expect(sides.reactants).toHaveLength(2)
    })

    it("carries no formula and drops species_entry_label", () => {
        const sides = buildEquationSides(
            [participant({ species_entry_ref: "spe_a", smiles: "N=N", formula: null, species_entry_label: "Z", participant_index: 0 })],
            [],
        )
        expect(sides.reactants[0]).toMatchObject({ smiles: "N=N" })
        expect(sides.reactants[0]).not.toHaveProperty("formula")
        expect(sides.reactants[0]).not.toHaveProperty("speciesEntryLabel")
        expect(sides.reactants[0].chips).toEqual([])
    })

    it("builds chips from the structured facets only: a structured stereo R reads as an enantiomer, a typed state label does not", () => {
        const sides = buildEquationSides(
            [
                participant({ species_entry_ref: "spe_r", smiles: "CC(F)Cl", participant_index: 0, species_entry_kind: "minimum", electronic_state_kind: "ground", stereo_label: "R", stereo_descriptor: "R" }),
                // A depositor typed "R" as the electronic state label: it only reaches the joined label.
                participant({ species_entry_ref: "spe_typed", smiles: "[H]", participant_index: 1, species_entry_label: "R", species_entry_kind: "minimum", electronic_state_kind: "ground" }),
            ],
            [],
        )
        expect(sides.reactants[0].chips).toEqual(["R enantiomer"])
        expect(sides.reactants[1].chips).toEqual([])
    })
})

describe("equationText", () => {
    it("writes SMILES with coefficients; an entry's sides are joined by →, a rate's by its own arrow", () => {
        const reactants = [
            participant({ species_entry_ref: "spe_a", smiles: "[NH2]", formula: "NH2", participant_index: 0 }),
            participant({ species_entry_ref: "spe_a", smiles: "[NH2]", formula: "NH2", participant_index: 1 }),
        ]
        const products = [participant({ species_entry_ref: "spe_b", smiles: "NN", participant_index: 0 })]
        expect(equationText(reactants, products)).toBe("2 [NH2] → NN")
        expect(equationText(reactants, products, "reversible")).toBe("2 [NH2] ⇌ NN")
        expect(equationText(reactants, products, "one_way")).toBe("2 [NH2] → NN")
    })

    it("never names a participant by its formula, even when no two share one", () => {
        const text = equationText(
            [participant({ species_entry_ref: "a", smiles: "C", formula: "CH4", participant_index: 0 }), participant({ species_entry_ref: "b", smiles: "[OH]", formula: "HO", participant_index: 1 })],
            [participant({ species_entry_ref: "c", smiles: "[CH3]", formula: "CH3", participant_index: 0 }), participant({ species_entry_ref: "d", smiles: "O", formula: "H2O", participant_index: 1 })],
        )
        expect(text).toBe("C + [OH] → [CH3] + O")
    })
})

describe("schemeAriaLabel", () => {
    it("reads the SMILES, with plus between molecules and the sign in words", () => {
        const sides = buildEquationSides(
            [participant({ species_entry_ref: "a", smiles: "C", formula: "CH4", participant_index: 0 }), participant({ species_entry_ref: "b", smiles: "[OH]", formula: "HO", participant_index: 1 })],
            [participant({ species_entry_ref: "c", smiles: "O", formula: "H2O", participant_index: 0 })],
        )
        expect(schemeAriaLabel(sides.reactants, sides.products, "one_way")).toBe("C plus [OH] reacts to form O")
    })
})

describe("writtenEquation", () => {
    it("writes the served separator as an arrow and leaves a double bond in a SMILES alone", () => {
        expect(writtenEquation("NN = [H][H] + N=N")).toBe("NN → [H][H] + N=N")
        expect(writtenEquation("A = B")).toBe("A → B")
    })

    it("returns a string without exactly one separator unchanged", () => {
        expect(writtenEquation("N=N")).toBe("N=N")
        expect(writtenEquation("A = B = C")).toBe("A = B = C")
        expect(writtenEquation("")).toBe("")
    })
})
