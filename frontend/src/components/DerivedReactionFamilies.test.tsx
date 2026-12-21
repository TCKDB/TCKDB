import { cleanup, render } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import type { ReactionFamilyDerivation } from "../api/reactionFamilyDerivationSchema"
import { DerivedReactionFamilies } from "./DerivedReactionFamilies"

afterEach(cleanup)

const base: ReactionFamilyDerivation = {
    status: "derived",
    method_version: "1",
    matches: [],
    checked_families: ["H_Abstraction", "R_Recombination"],
    inconclusive_families: [],
    declared_family_check: "fits",
    warnings: [],
}

describe("DerivedReactionFamilies", () => {
    it("lists each derived family once with the routes that found it", () => {
        const { container } = render(<DerivedReactionFamilies derivation={{
            ...base,
            matches: [
                { family: "H_Abstraction", display_name: "Hydrogen Abstraction", route: "atom_map", direction: "as_written" },
                { family: "H_Abstraction", display_name: "Hydrogen Abstraction", route: "product_match", direction: "as_written" },
            ],
        }} />)
        expect(container.textContent).toBe("Derived from the structures: Hydrogen Abstraction (atom map and product match).")
    })

    it("says a family runs in reverse when the reaction is written the other way", () => {
        const { container } = render(<DerivedReactionFamilies derivation={{
            ...base,
            matches: [{ family: "R_Recombination", display_name: "Radical Recombination", route: "product_match", direction: "reverse" }],
        }} />)
        expect(container.textContent).toContain("Radical Recombination (product match and reversed)")
    })

    it("says which family is TCKDB's own", () => {
        const { container } = render(<DerivedReactionFamilies derivation={{
            ...base,
            matches: [{ family: "TCKDB_1,2_H2_elimination", display_name: "1,2-Elimination of H2", origin: "tckdb", route: "product_match", direction: "reverse" }],
        }} />)
        expect(container.textContent).toBe("Derived from the structures: 1,2-Elimination of H2 (TCKDB family, product match and reversed).")
    })

    it("shows the warning in the server's words and an unfinished check in words", () => {
        const { container } = render(<DerivedReactionFamilies derivation={{
            ...base,
            declared_family_check: "not_derived",
            inconclusive_families: [{ family: "Intra_R_Add_Endocyclic", display_name: "Intra Radical Addition Endocyclic", reason: "enumeration_limit" }],
            warnings: [{ code: "reaction_family_declared_not_derived", message: "The declared family H_Abstraction is not among the derived families." }],
        }} />)
        expect(container.textContent).toContain("No family derived from the structures.")
        expect(container.textContent).toContain("Check not completed for Intra Radical Addition Endocyclic, so not ruled out.")
        expect(container.querySelector(".derived-families-warning")?.textContent).toContain("is not among the derived families")
    })

    it("says why nothing was derived when the structures are missing or unreadable", () => {
        const missing = render(<DerivedReactionFamilies derivation={{ ...base, status: "structures_missing" }} />)
        expect(missing.container.textContent).toMatch(/has no structure/)
        cleanup()
        const unreadable = render(<DerivedReactionFamilies derivation={{ ...base, status: "structures_unreadable" }} />)
        expect(unreadable.container.textContent).toMatch(/could not be read/)
    })

    it("renders nothing for a response that carries no derivation", () => {
        expect(render(<DerivedReactionFamilies derivation={null} />).container.innerHTML).toBe("")
    })
})
