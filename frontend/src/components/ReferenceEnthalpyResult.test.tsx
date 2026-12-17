import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { ReferenceEnthalpyResult } from "./ReferenceEnthalpyResult"
import { parseReferenceEnthalpy } from "../domain/machineReviewToolSteps"
import { expectNoAxeViolations } from "../test/axe"
import * as fx from "../test/machineReviewFixtures"

afterEach(cleanup)

const LOCATIONS = {
    [fx.THERMO_REF_REVIEWED]: { container_type: "species_entry", container_ref: "spe_x" },
    [fx.THERMO_REF_SIBLING]: { container_type: "species_entry", container_ref: "spe_x" },
}

function show(value: unknown, locations: Record<string, { container_type: string; container_ref: string }> = LOCATIONS) {
    const parsed = parseReferenceEnthalpy(value)
    if (parsed === null) throw new Error("fixture did not parse")
    return render(
        <MemoryRouter>
            <ReferenceEnthalpyResult result={parsed} locations={locations} />
        </MemoryRouter>,
    )
}

describe("ReferenceEnthalpyResult", () => {
    it("states the reference value, its uncertainty with its kind, and the source", () => {
        show(fx.referenceEnthalpyOutput())
        const summary = screen.getByText(/Reference value/).closest("p") as HTMLElement
        expect(summary).toHaveTextContent("10.50 kJ/mol")
        expect(summary).toHaveTextContent("± 2.00 kJ/mol (95% confidence limits)")
        expect(summary).toHaveTextContent("298.15 K")
        expect(screen.getByText(/Source:/).closest("p")).toHaveTextContent("Source: TEST-TABLE ver. 0.0")
    })

    it("says an exact reference has no stated uncertainty", () => {
        show(
            fx.referenceEnthalpyOutput({
                reference: { dfh_298k_kj_mol: 0, uncertainty_kj_mol: null, uncertainty_exact: true, temperature_k: 298.15, phase: "gas" },
            }),
        )
        expect(screen.getByText(/Reference value/).closest("p")).toHaveTextContent("exact")
        expect(screen.queryByText(/±/)).toBeNull()
    })

    it("lists each record with its linked ref, H298 and both differences", () => {
        show(fx.referenceEnthalpyOutput())
        const table = screen.getByRole("table", { name: /reference enthalpy comparison/i })
        const rows = within(table).getAllByRole("row")
        expect(rows).toHaveLength(4) // header + three records
        const link = within(rows[1]).getByRole("link", { name: new RegExp(fx.THERMO_REF_REVIEWED) })
        expect(link).toHaveAttribute("href", `/species-entries/spe_x/thermo#thermo-heading-${fx.THERMO_REF_REVIEWED}`)
        expect(rows[1]).toHaveTextContent("12.50")
        expect(rows[1]).toHaveTextContent("+2.00")
        expect(rows[2]).toHaveTextContent("9.25")
        expect(rows[2]).toHaveTextContent("-1.25")
        expect(rows[2]).toHaveTextContent("-0.63")
        expect(within(rows[1]).getAllByRole("cell").map((c) => c.textContent)).toEqual([
            expect.stringContaining(fx.THERMO_REF_REVIEWED),
            "12.50",
            "+2.00",
            "+1.00",
        ])
    })

    it("marks the record under review in words, and only that one", () => {
        show(fx.referenceEnthalpyOutput())
        const rows = within(screen.getByRole("table")).getAllByRole("row")
        expect(rows[1]).toHaveTextContent("record under review")
        expect(rows[2]).not.toHaveTextContent("under review")
    })

    it("shows why a record was not compared, never an internal id, and plain text for a ref with no location", () => {
        const { container } = show(fx.referenceEnthalpyOutput())
        const rows = within(screen.getByRole("table")).getAllByRole("row")
        expect(rows[3]).toHaveTextContent("not compared: enthalpy reference not stated")
        expect(within(rows[3]).queryByRole("link")).toBeNull()
        expect(within(rows[3]).getByText(fx.THERMO_REF_SKIPPED)).toBeInTheDocument()
        expect(container.textContent).not.toContain(fx.THERMO_ID_INTERNAL)
    })

    it("says how many records a truncated result left out", () => {
        show(fx.referenceEnthalpyOutput({ truncated: true, records_omitted: 4 }))
        expect(screen.getByText(/4 more records were left out/)).toBeInTheDocument()
    })

    it("gives the reason, in one sentence, when the tool had no value", () => {
        show({ error: "not_available", reason: "no_reference_row" })
        expect(screen.getByText("The reference enthalpy tool had no value for this record: no reference row.")).toBeInTheDocument()
        expect(screen.queryByRole("table")).toBeNull()
    })

    it("words each error code as what happened, not as a refusal", () => {
        show({ error: "unknown_tool" })
        expect(screen.getByText("The reference enthalpy tool was not recognised.")).toBeInTheDocument()
        cleanup()
        show({ error: "refused" })
        expect(screen.getByText(/was refused \(the record was not offered to the reviewer\)\./)).toBeInTheDocument()
        cleanup()
        show({ error: "invalid_arguments" })
        expect(screen.getByText("The arguments of the reference enthalpy call were not understood.")).toBeInTheDocument()
        cleanup()
        show({ error: "something_new" })
        expect(screen.getByText("The reference enthalpy call returned an error (something new).")).toBeInTheDocument()
    })

    it("says no records fit when a cut left none, and gives a plain reason for a missing u", () => {
        show({ source: "T", reference: { dfh_298k_kj_mol: 1 }, truncated: true, records_omitted: 3 })
        expect(screen.getByText("no records fit")).toBeInTheDocument()
        expect(screen.getByText(/3 more records were left out/)).toBeInTheDocument()
        cleanup()
        show({ source: "T", reference: { dfh_298k_kj_mol: 1 }, records: [] })
        expect(screen.getByText("no thermo records to compare")).toBeInTheDocument()
        expect(screen.queryByText("no records fit")).not.toBeInTheDocument()
        cleanup()
        show(
            fx.referenceEnthalpyOutput({
                records: [{ public_ref: fx.THERMO_REF_SIBLING, comparable: true, h298_kj_mol: 1, difference_kj_mol: 1, difference_in_u: null, u_reason: "reference_uncertainty_exact" }],
            }),
        )
        expect(screen.getByText("n/a (reference exact)")).toBeInTheDocument()
    })

    it("has no accessibility violations", async () => {
        const { container } = show(fx.referenceEnthalpyOutput())
        await expectNoAxeViolations(container)
    })
})
