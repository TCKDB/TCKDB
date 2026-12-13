import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { ReactionScheme } from "./ReactionScheme"
import { stageGeometryRef } from "../domain/transitionStateStage"

afterEach(cleanup)

const participant = (ref: string, formula: string | null, smiles: string, index: number, stoichiometry = 1) => ({
    species_entry_ref: ref, formula, smiles, stoichiometry, participant_index: index,
})

describe("ReactionScheme", () => {
    it("spells out SMILES, plus signs and the sign between the sides for a screen reader, with coefficients", () => {
        render(
            <MemoryRouter>
                <ReactionScheme
                    reactants={[participant("spe_a", "NH2", "[NH2]", 0), participant("spe_a", "NH2", "[NH2]", 1)]}
                    products={[participant("spe_b", "N2H4", "NN", 0)]}
                />
            </MemoryRouter>,
        )
        expect(screen.getByRole("group", { name: "2 [NH2] reacts to form NN" })).toBeInTheDocument()
        expect(document.querySelector(".reaction-scheme-arrow")?.textContent).toBe("→")
        expect(document.querySelector(".reaction-scheme sub")).toBeNull()
    })

    it("says reacts reversibly with for a reversible rate, naming each molecule once by its SMILES", () => {
        render(
            <MemoryRouter>
                <ReactionScheme reactants={[participant("spe_a", null, "[OH]", 0)]} products={[participant("spe_b", "H2O", "O", 0)]} arrow="reversible" />
            </MemoryRouter>,
        )
        const scheme = screen.getByRole("group", { name: "[OH] reacts reversibly with O" })
        expect(Array.from(scheme.querySelectorAll("a")).map((link) => link.textContent)).toEqual(["[OH]", "O"])
        expect(within(scheme).getAllByRole("link")).toHaveLength(2)
        expect(within(scheme).getByRole("link", { name: /\[OH\]/ })).toHaveAttribute("href", "/species-entries/spe_a")
    })
})

describe("ReactionScheme: names", () => {
    it("names a reaction whose participants share no formula by SMILES as well", () => {
        render(
            <MemoryRouter>
                <ReactionScheme
                    reactants={[participant("spe_a", "CH4", "C", 0), participant("spe_b", "HO", "[OH]", 1)]}
                    products={[participant("spe_c", "CH3", "[CH3]", 0), participant("spe_d", "H2O", "O", 1)]}
                />
            </MemoryRouter>,
        )
        const scheme = screen.getByRole("group", { name: "C plus [OH] reacts to form [CH3] plus O" })
        expect(scheme.querySelector("sub")).toBeNull()
        expect(scheme.textContent).not.toContain("CH4")
        expect(scheme.querySelector(".reaction-scheme-smiles")).toBeNull()
    })
})

describe("stageGeometryRef", () => {
    it("takes the first final geometry and never an input or a guess", () => {
        expect(stageGeometryRef({ geometries: [{ geometry_ref: "geom_in", role: "input" }, { geometry_ref: "geom_f1", role: "final" }, { geometry_ref: "geom_f2", role: "final" }] })).toBe("geom_f1")
        expect(stageGeometryRef({ geometries: [{ geometry_ref: "geom_in", role: "input" }] })).toBeNull()
        expect(stageGeometryRef({ geometries: null })).toBeNull()
    })
})
