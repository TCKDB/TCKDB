import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { ReactionEquation } from "./ReactionEquation"
import type { EquationArrow, EquationParticipantInput } from "../domain/reactionEquation"

afterEach(() => cleanup())

function participant(overrides: Partial<EquationParticipantInput> & Pick<EquationParticipantInput, "species_entry_ref" | "smiles" | "participant_index">): EquationParticipantInput {
    return { stoichiometry: 1, ...overrides }
}

function renderEquation(reactants: EquationParticipantInput[], products: EquationParticipantInput[], arrow?: EquationArrow) {
    return render(
        <MemoryRouter>
            <h1><ReactionEquation reactants={reactants} products={products} arrow={arrow} /></h1>
        </MemoryRouter>,
    )
}

describe("ReactionEquation", () => {
    // A formula-only face cannot tell apart a reactant and a product that
    // share a formula but are different structures (`[CH2]SO`, the carbon
    // radical, vs `OC[S]`, the sulfur radical). SMILES leads, so the
    // two participants must never render the same text -- this is the
    // regression test for that specific pair, and it is also the invariant
    // this whole change exists to guarantee: no two DIFFERENT species in
    // one equation may render identically.
    it("never renders two structurally different participants identically, even when they share a formula ([CH2]SO vs OC[S])", () => {
        const { container } = renderEquation(
            [participant({ species_entry_ref: "spe_reactant", smiles: "[CH2]SO", formula: "CH3OS", participant_index: 0 })],
            [participant({ species_entry_ref: "spe_product", smiles: "OC[S]", formula: "CH3OS", participant_index: 0 })],
        )
        const reactantLink = container.querySelector('a[href="/species-entries/spe_reactant"]')!
        const productLink = container.querySelector('a[href="/species-entries/spe_product"]')!
        expect(reactantLink.textContent).not.toBe(productLink.textContent)
        expect(reactantLink.textContent).toBe("[CH2]SO")
        expect(productLink.textContent).toBe("OC[S]")
    })

    it("names every participant by its SMILES in a data-face code element, with no formula and no subscript", () => {
        const { container } = renderEquation(
            [participant({ species_entry_ref: "spe_a", smiles: "O", formula: "H2O", participant_index: 0 })],
            [participant({ species_entry_ref: "spe_b", smiles: "C", formula: "CH4", participant_index: 0 })],
        )
        const link = container.querySelector('a[href="/species-entries/spe_a"]')!
        const code = link.querySelector("code.data")
        expect(code).not.toBeNull()
        expect(code!.textContent).toBe("O")
        expect(link.querySelector("sub")).toBeNull()
        expect(link.textContent).toBe("O")
        expect(container.querySelector(".species-face-formula")).toBeNull()
    })

    // Formula absent -> the participant's SMILES
    // stands alone, never the bare species-entry ref, in the data face.
    it("falls back to the SMILES alone (not the ref) in a data-face code element when formula is absent", () => {
        const { container } = renderEquation(
            [participant({ species_entry_ref: "spe_a", smiles: "[N-]=[NH2+]", formula: null, participant_index: 0 })],
            [participant({ species_entry_ref: "spe_b", smiles: "C", formula: "CH4", participant_index: 0 })],
        )
        const link = container.querySelector('a[href="/species-entries/spe_a"]')!
        const code = link.querySelector("code.data")
        expect(code).not.toBeNull()
        expect(code!.textContent).toBe("[N-]=[NH2+]")
        expect(link.textContent).toBe("[N-]=[NH2+]")
        expect(link.textContent).not.toContain("spe_a")
    })

    it("shows a leading coefficient only when greater than 1, from the collapsed equation sides", () => {
        const { container } = renderEquation(
            [
                participant({ species_entry_ref: "spe_nh2", smiles: "[NH2]", formula: "H2N", participant_index: 0 }),
                participant({ species_entry_ref: "spe_nh2", smiles: "[NH2]", formula: "H2N", participant_index: 1 }),
            ],
            [participant({ species_entry_ref: "spe_nn", smiles: "NN", formula: "H4N2", participant_index: 0 })],
        )
        expect(container.textContent).toContain("2 [NH2]")
        // The product side has coefficient 1 -- no leading "1 ".
        expect(container.textContent).not.toContain("1 NN")
    })

    it("uses <wbr> after the + and after the arrow, with a non-breaking space before each", () => {
        const { container } = renderEquation(
            [
                participant({ species_entry_ref: "spe_a", smiles: "O", formula: "H2O", participant_index: 0 }),
                participant({ species_entry_ref: "spe_b", smiles: "[CH3]", formula: "CH3", participant_index: 1 }),
            ],
            [participant({ species_entry_ref: "spe_c", smiles: "C", formula: "CH4", participant_index: 0 })],
        )
        const wbrs = container.querySelectorAll("wbr")
        // One after the "+" between the two reactants, one after the arrow.
        expect(wbrs.length).toBe(2)
        expect(container.textContent).toContain(" +")
    })

    // `species_entry_label` joins in depositor-typed parts, so it is never printed;
    // the equation shows the SMILES/formula only.
    it("never prints a served species_entry_label, with the formula present", () => {
        const { container } = renderEquation(
            [participant({ species_entry_ref: "spe_a", smiles: "N=N", formula: "H2N2", species_entry_label: "R DEPOSITOR_SENTINEL_label", participant_index: 0 })],
            [participant({ species_entry_ref: "spe_b", smiles: "C", formula: "CH4", participant_index: 0 })],
        )
        const link = container.querySelector('a[href="/species-entries/spe_a"]')!
        expect(link.textContent).toBe("N=N")
        expect(container.innerHTML).not.toContain("DEPOSITOR_SENTINEL")
        expect(container.textContent).not.toContain("enantiomer")
    })

    it("never prints a served species_entry_label, with the SMILES fallback", () => {
        const { container } = renderEquation(
            [participant({ species_entry_ref: "spe_a", smiles: "N=N", formula: null, species_entry_label: "Z", participant_index: 0 })],
            [participant({ species_entry_ref: "spe_b", smiles: "C", formula: "CH4", participant_index: 0 })],
        )
        const link = container.querySelector('a[href="/species-entries/spe_a"]')!
        expect(link.textContent).not.toContain("isomer")
        expect(link.querySelector("code.data")?.textContent).toBe("N=N")
    })

    const water = [participant({ species_entry_ref: "spe_a", smiles: "O", formula: "H2O", participant_index: 0 })]
    const methane = [participant({ species_entry_ref: "spe_b", smiles: "C", formula: "CH4", participant_index: 0 })]

    it("joins an entry's two sides with → when no arrow is given", () => {
        const { container } = renderEquation(water, methane)
        expect(container.querySelector('[aria-label="reacts to form"]')?.textContent).toBe("→")
        expect(container.querySelector('[aria-label="equals"]')).toBeNull()
        expect(container.textContent).not.toContain("⇌")
        expect(container.textContent).not.toContain("=")
    })

    it("draws a rate with ⇌ when reversible and → when one way, each with its own aria-label", () => {
        const reversible = renderEquation(water, methane, "reversible")
        expect(reversible.container.querySelector('[aria-label="reacts reversibly with"]')?.textContent).toBe("⇌")
        reversible.unmount()

        const oneWay = renderEquation(water, methane, "one_way")
        expect(oneWay.container.querySelector('[aria-label="reacts to form"]')?.textContent).toBe("→")
    })
})

// `linkParticipants` opt-out (added for `ReactionBrowseRow`, which wraps
// the WHOLE equation in its own single `<Link>` to the reaction entry --
// leaving participant links on there would nest `<a>` inside `<a>`). The
// prop must default to `true` so every caller that does not pass it
// (`ReactionEntryPage`, `ReactionOverviewPage`) is unaffected -- covered
// by every other test in this file, which never passes the prop and
// still asserts `a[href="/species-entries/..."]` exists.
describe("ReactionEquation: linkParticipants opt-out", () => {
    it("linkParticipants=false: renders no <a> element at all, the SMILES still present", () => {
        const { container } = render(
            <MemoryRouter>
                <p>
                    <ReactionEquation
                        linkParticipants={false}
                        reactants={[participant({ species_entry_ref: "spe_a", smiles: "O", formula: "H2O", participant_index: 0 })]}
                        products={[participant({ species_entry_ref: "spe_b", smiles: "C", formula: "CH4", participant_index: 0 })]}
                    />
                </p>
            </MemoryRouter>,
        )
        expect(container.querySelector("a")).toBeNull()
        expect(container.querySelector("sub")).toBeNull()
        expect(container.textContent?.replace(/\s/g, " ")).toBe("O → C")
    })

    // Same collision the linked test above guards, without the per-
    // participant links `ReactionBrowseRow` opts out of -- the browse row
    // is exactly the surface the live defect was measured on.
    it("linkParticipants=false: two participants sharing a formula still render different text", () => {
        const { container } = render(
            <MemoryRouter>
                <p>
                    <ReactionEquation
                        linkParticipants={false}
                        reactants={[participant({ species_entry_ref: "spe_reactant", smiles: "[CH2]SO", formula: "CH3OS", participant_index: 0 })]}
                        products={[participant({ species_entry_ref: "spe_product", smiles: "OC[S]", formula: "CH3OS", participant_index: 0 })]}
                    />
                </p>
            </MemoryRouter>,
        )
        expect(container.textContent).toContain("[CH2]SO")
        expect(container.textContent).toContain("OC[S]")
        expect(container.textContent).not.toContain("CH3OS")
    })

    it("linkParticipants=false: the SMILES fallback still renders as plain text", () => {
        const { container } = render(
            <MemoryRouter>
                <p>
                    <ReactionEquation
                        linkParticipants={false}
                        reactants={[participant({ species_entry_ref: "spe_a", smiles: "N=N", formula: null, species_entry_label: "Z", participant_index: 0 })]}
                        products={[participant({ species_entry_ref: "spe_b", smiles: "C", formula: "CH4", participant_index: 0 })]}
                    />
                </p>
            </MemoryRouter>,
        )
        expect(container.querySelector("a")).toBeNull()
        expect(container.querySelector("code.data")?.textContent).toBe("N=N")
        expect(container.textContent).not.toContain("isomer")
    })

    it("linkParticipants omitted (default): participant links are still rendered -- the default stays 'linked'", () => {
        const { container } = renderEquation(
            [participant({ species_entry_ref: "spe_a", smiles: "O", formula: "H2O", participant_index: 0 })],
            [participant({ species_entry_ref: "spe_b", smiles: "C", formula: "CH4", participant_index: 0 })],
        )
        expect(container.querySelector('a[href="/species-entries/spe_a"]')).not.toBeNull()
        expect(container.querySelector('a[href="/species-entries/spe_b"]')).not.toBeNull()
    })
})
