import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { SpeciesEntryLink } from "./SpeciesEntryLink"
import { ADVERSARIAL, expectNoAdversarialText, expectNoDepositorText, expectPlanted, plantSentinels } from "../test/depositorSentinel"

afterEach(() => cleanup())

/**
 * The "Species entry" fact never renders `species_entry_label` ALONE as
 * the link text (a bare "R", no context): link text is `SpeciesFace` (the
 * SMILES), with the structured facet chips appended when present, and the
 * words "Species entry" when there is no SMILES.
 */
function renderLink(props: { speciesEntryRef: string; smiles?: string | null; speciesEntryLabel?: string | null }) {
    return render(
        <MemoryRouter>
            <SpeciesEntryLink {...props} />
        </MemoryRouter>,
    )
}

describe("SpeciesEntryLink", () => {
    it("link text is the SMILES in a data-face code element, with no formula", () => {
        const { container } = renderLink({ speciesEntryRef: "se_abc123", smiles: "CC1=CC=CC=C1" })
        const link = container.querySelector("a")
        expect(link).not.toBeNull()
        expect(link!.getAttribute("href")).toBe("/species-entries/se_abc123")
        expect(link!.textContent).toBe("CC1=CC=CC=C1")
        expect(link!.querySelector("sub")).toBeNull()
        expect(link!.querySelector("code.data")?.textContent).toBe("CC1=CC=CC=C1")
    })

    it("two species entries of one formula render different link text ([CH2]SO vs OC[S])", () => {
        const reactant = renderLink({ speciesEntryRef: "se_reactant", smiles: "[CH2]SO" })
        const reactantText = reactant.container.querySelector("a")!.textContent
        reactant.unmount()

        const product = renderLink({ speciesEntryRef: "se_product", smiles: "OC[S]" })
        const productText = product.container.querySelector("a")!.textContent

        expect(reactantText).not.toBe(productText)
        expect(reactantText).toBe("[CH2]SO")
        expect(productText).toBe("OC[S]")
    })

    // Adversarial labels that pass every shape check: a typed electronic_state_label `R` on a ground-state
    // entry reads exactly like a stereo descriptor, so nothing from the joined label is ever printed.
    it.each(["R", "S", "E", "Z", "excited R,S,R,S,E,Z", "[2H]POOP", "PISS", "C1"])(
        "never prints anything from species_entry_label (%s), no stereo wording either",
        (label) => {
            const { container } = renderLink({ speciesEntryRef: "se_abc123", smiles: "C1=CC=CC=C1C", speciesEntryLabel: label })
            const link = container.querySelector("a")!
            expect(link.textContent).toBe("C1=CC=CC=C1C")
            expect(link.textContent).not.toMatch(/enantiomer|isomer|allene|excited|POOP|PISS/)
        },
    )

    it("keeps the SMILES in a data-face code element", () => {
        const { container } = renderLink({ speciesEntryRef: "se_abc123", smiles: "[N-]=[NH2+]" })
        const link = container.querySelector("a")!
        expect(link.textContent).toBe("[N-]=[NH2+]")
        expect(link.querySelector("code.data")?.textContent).toBe("[N-]=[NH2+]")
    })

    // With no SMILES the link reads as words, never the ref.
    it("falls back to the words 'Species entry', not the ref, when there is no SMILES and no label", () => {
        const { container } = renderLink({ speciesEntryRef: "se_abc123", smiles: null })
        const link = container.querySelector("a")!
        expect(link.textContent).toBe("Species entry")
        expect(link.textContent).not.toContain("se_abc123")
        expect(link.querySelector("code")).toBeNull()
        expect(link.getAttribute("href")).toBe("/species-entries/se_abc123")
    })

    it("treats an empty-string SMILES the same as absent -- falls back to the words", () => {
        const { container } = renderLink({ speciesEntryRef: "se_abc123", smiles: "" })
        expect(container.querySelector("a")!.textContent).toBe("Species entry")
    })
})

describe("SpeciesEntryLink -- structured facets", () => {
    it("appends chips built from the structured facets, and nothing from a joined label", () => {
        const { container } = render(
            <MemoryRouter>
                <SpeciesEntryLink
                    speciesEntryRef="se_abc123"
                    smiles="CC=CC"
                    facets={{ species_entry_kind: "minimum", electronic_state_kind: "ground", stereo_label: "Z", stereo_descriptor: "Z" }}
                />
            </MemoryRouter>,
        )
        expect(container.querySelector("a")!.textContent).toBe("CC=CC · Z isomer")
    })
})

describe("SpeciesEntryLink -- no depositor-typed text", () => {
    it("scans the whole link: a typed label is never in its text or any attribute", () => {
        const planted = plantSentinels({ speciesEntryRef: "se_abc123", smiles: "CC", speciesEntryLabel: "x" }, ["speciesEntryLabel"])
        expectPlanted(planted)
        const { container } = renderLink({ ...planted.value, speciesEntryLabel: `${ADVERSARIAL.stereoMark} ${ADVERSARIAL.smilesWord} ${planted.value.speciesEntryLabel}` })
        // The fixture reached the component: the link rendered the SMILES.
        expect(container.querySelector("a")!.textContent).toBe("CC")

        expectNoDepositorText()
        expectNoAdversarialText()
    })
})
