import { cleanup, render, screen, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import type { ReactionKineticsRecord } from "../api/reactionEntryApi"
import { HomeExampleKinetics } from "./HomeExampleKinetics"

afterEach(cleanup)

const record = (ref: string, patch: Record<string, unknown> = {}) => ({
    kinetics_ref: ref,
    scientific_origin: "computed",
    model_kind: "modified_arrhenius",
    review: { status: "not_reviewed" },
    parameters: { A: 1e13, A_units: "cm3_mol_s", n: 0, Ea_kj_mol: 0 },
    uncertainty: {},
    evidence_completeness: { score: 0, max: 0, checklist: {} },
    provenance: { primary_software: null, literature: null },
    ...patch,
}) as unknown as ReactionKineticsRecord

describe("the home example's kinetics table", () => {
    it("marks a barrierless rate in its row header and no other", () => {
        const barrierless = { method: "variational_tst_scan", path_points: [] }
        render(
            <MemoryRouter>
                <HomeExampleKinetics kinetics={[record("kin_a"), record("kin_b", { barrierless })]} path="/reaction-entries/rxe_one" />
            </MemoryRouter>,
        )
        const rows = screen.getAllByRole("row").slice(1)
        expect(within(rows[0]).queryByText("Barrierless")).toBeNull()
        expect(within(rows[1]).getByText("Barrierless")).toBeInTheDocument()
    })

    it("draws its records with the shared record table", () => {
        render(
            <MemoryRouter>
                <HomeExampleKinetics kinetics={[record("kin_a")]} path="/reaction-entries/rxe_one" />
            </MemoryRouter>,
        )
        const table = screen.getByRole("table", { name: "Numbers for this entry, one row per record" })
        expect(table).toHaveClass("record-table")
        expect(within(table).getByRole("link", { name: "Record 1" })).toHaveAttribute("href", "/reaction-entries/rxe_one#kinetics-kin_a")
        expect(screen.queryByRole("button", { name: /^Kind|^Status|^Level/ })).toBeNull()
    })
})
