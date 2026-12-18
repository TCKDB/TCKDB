import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { OptimizationCheckResult } from "./OptimizationCheckResult"
import { parseOptimizationCheck } from "../domain/machineReviewToolSteps"
import { expectNoAxeViolations } from "../test/axe"
import * as fx from "../test/machineReviewFixtures"

afterEach(cleanup)

function show(value: unknown) {
    const parsed = parseOptimizationCheck(value)
    if (parsed === null) throw new Error("fixture did not parse")
    return render(
        <MemoryRouter>
            <OptimizationCheckResult result={parsed} />
        </MemoryRouter>,
    )
}

function row(name: string): HTMLElement {
    return screen.getByText(name, { selector: "dt" }).closest("div") as HTMLElement
}

describe("OptimizationCheckResult", () => {
    it("states the verdict in words and the facts beside it", () => {
        show(fx.optimizationCheckOutput())
        expect(row("Verdict")).toHaveTextContent("started from an already optimised geometry")
        expect(row("Steps")).toHaveTextContent("1")
        expect(row("Converged")).toHaveTextContent("yes")
        expect(row("RMSD, input to output")).toHaveTextContent("0.000 Å (computed by TCKDB from the stored atoms)")
        expect(row("Large-change threshold")).toHaveTextContent("1 Å (TCKDB default)")
        expect(row("Input geometry")).toHaveTextContent("deposited")
    })

    it.each([
        ["not_converged", "did not converge"],
        ["large_change", "large change from the input geometry"],
        ["ok", "converged with an ordinary change"],
    ])("says %s in words", (verdict, words) => {
        show(fx.optimizationCheckOutput({ verdict }))
        expect(row("Verdict")).toHaveTextContent(words)
        expect(document.body.textContent).not.toContain(verdict)
    })

    it("reports a stored RMSD and threshold as stored", () => {
        show(
            fx.optimizationCheckOutput({
                verdict: "large_change",
                rmsd_angstrom: 0.7,
                rmsd_source: "geometry_validation",
                large_change_threshold_angstrom: 0.5,
                threshold_source: "geometry_validation",
                input_geometry_source: "extracted_from_artifact",
            }),
        )
        expect(row("RMSD, input to output")).toHaveTextContent("0.700 Å (stored geometry validation)")
        expect(row("Large-change threshold")).toHaveTextContent("0.5 Å (stored geometry validation)")
        expect(row("Input geometry")).toHaveTextContent("extracted from the log")
    })

    it("links the source calculation by its public ref, with its level, and never shows an internal id", () => {
        const { container } = show(fx.optimizationCheckOutput())
        const link = within(row("Input from")).getByRole("link", { name: new RegExp(fx.CALCULATION_REF_SOURCE) })
        expect(link).toHaveAttribute("href", `/calculations/${fx.CALCULATION_REF_SOURCE}`)
        expect(link).toHaveAttribute("target", "_blank")
        expect(row("Input from")).toHaveTextContent("opt at wb97xd/def2tzvp, same level")
        expect(container.textContent).not.toContain(fx.CALCULATION_ID_INTERNAL)
    })

    it("says a different level plainly and 'not linked' when no source is named", () => {
        show(
            fx.optimizationCheckOutput({
                input_from: { public_ref: fx.CALCULATION_REF_SOURCE, type: "opt", level: "b3lyp/6-31g", same_level: false, link: "output_geometry" },
            }),
        )
        expect(row("Input from")).toHaveTextContent("b3lyp/6-31g, different level")
        cleanup()
        show(fx.optimizationCheckOutput({ input_from: null }))
        expect(row("Input from")).toHaveTextContent("not linked")
    })

    it("says the input was a placeholder and no RMSD was computed", () => {
        show(
            fx.optimizationCheckOutput({
                verdict: "unknown",
                unknown_because: ["input_is_output"],
                rmsd_angstrom: null,
                rmsd_source: null,
                input_is_output: true,
            }),
        )
        expect(row("RMSD, input to output")).toHaveTextContent("not computed (the stored input geometry is the output itself)")
        expect(row("Input geometry")).toHaveTextContent("same row as the output, a placeholder")
        expect(row("Verdict")).toHaveTextContent("input is output")
    })

    it("lists what is missing for an unknown verdict and says 'not recorded' for each missing value", () => {
        show(
            fx.optimizationCheckOutput({
                verdict: "unknown",
                unknown_because: ["n_steps_not_recorded", "convergence_not_recorded", "no_input_geometry"],
                n_steps: null,
                converged: null,
                rmsd_angstrom: null,
                rmsd_source: null,
                input_geometry_source: null,
                input_from: null,
            }),
        )
        expect(row("Verdict")).toHaveTextContent("cannot be told from the stored data")
        expect(row("Verdict")).toHaveTextContent("n steps not recorded; convergence not recorded; no input geometry")
        expect(row("Steps")).toHaveTextContent("not recorded")
        expect(row("Converged")).toHaveTextContent("not recorded")
        expect(row("RMSD, input to output")).toHaveTextContent("not available")
        expect(row("Input geometry")).toHaveTextContent("none stored")
    })

    it("says so when a result was cut", () => {
        show({ verdict: "ok", n_steps: 12, converged: true, truncated: true })
        expect(screen.getByText(/left out to keep it short/)).toBeInTheDocument()
    })

    it("explains the error shapes in a sentence", () => {
        show({ error: "not_available", reason: "not_an_optimization" })
        expect(screen.getByText(/no result for this calculation: not an optimization/)).toBeInTheDocument()
        cleanup()
        show({ error: "refused" })
        expect(screen.getByText(/was refused/)).toBeInTheDocument()
    })

    it("has no accessibility violations", async () => {
        const { container } = show(fx.optimizationCheckOutput())
        await expectNoAxeViolations(container)
    })
})
