import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it } from "vitest"
import { ReviewRecordSignals } from "./ReviewRecordSignals"
import { signalCounts } from "../domain/reviewSignalWords"
import * as fx from "../test/machineReviewFixtures"
import { ReviewQueueRecordSchema } from "../types/recordReview"

afterEach(cleanup)

const THERMO_OUTLIER =
    "This record's computed formation enthalpy is -74.9 kJ/mol, +13.2 kJ/mol from the median of the other values " +
    "(-88.1 kJ/mol, 3 calculation-backed value(s) of its species entry). The tolerance for these method groups is " +
    "8 kJ/mol, so the difference is above it. This record: DFT without bond corrections; atom corrections none; " +
    "bond corrections none. Compared with: thm_peer_one (-88.0 kJ/mol, composite method without a validated correction scheme; atom corrections cs_aec_one; bond corrections none)."

function record(over: Record<string, unknown> = {}) {
    return ReviewQueueRecordSchema.parse(fx.reviewQueueRecord(over))
}

async function open() {
    await userEvent.setup().click(screen.getByText(/Warnings and checks/))
}

describe("the one-line summary", () => {
    it("says nothing for a record with no signal", () => {
        const { container } = render(<ReviewRecordSignals record={record()} />)
        expect(container).toBeEmptyDOMElement()
    })

    it("shows a Flagged label and counts in words", () => {
        render(
            <ReviewRecordSignals
                record={record({
                    flagged: true,
                    deposit_warnings: [fx.depositWarning(), fx.depositWarning({ code: "other", field: "kinetics[1]" })],
                    scientific_checks: [fx.scientificCheck()],
                    evidence_gaps: [fx.evidenceGap()],
                })}
            />,
        )
        expect(screen.getByText("Flagged")).toBeInTheDocument()
        expect(screen.getByText(/2 deposit warnings · 1 check found a disagreement · 1 evidence gap/)).toBeInTheDocument()
    })

    it("counts in the singular", () => {
        expect(
            signalCounts(record({ deposit_warnings: [fx.depositWarning()], scientific_checks: [fx.scientificCheck({ outcome: "passed" })] })),
        ).toEqual(["1 deposit warning"])
    })
})

describe("the warnings and checks disclosure", () => {
    it("shows each warning as TCKDB's sentence with where in the deposit it applies", async () => {
        render(<ReviewRecordSignals record={record({ flagged: true, deposit_warnings: [fx.depositWarning()] })} />)
        await open()
        expect(screen.getByText("The reaction has a transition state but was deposited without an atom map.")).toBeInTheDocument()
        expect(screen.getByText(/Where in the deposit:/)).toHaveTextContent("kinetics[0]")
        expect(screen.getByText(/Register entry 32/)).toBeInTheDocument()
    })

    it("shows each named evidence gap with its message and the field that fills it", async () => {
        render(<ReviewRecordSignals record={record({ flagged: true, evidence_gaps: [fx.evidenceGap()] })} />)
        await open()
        expect(screen.getByText("This thermo record does not state what its values are of.")).toBeInTheDocument()
        expect(screen.getByText(/Field to fill:/)).toHaveTextContent("thermo.thermodynamic_target_kind")
    })

    it("shows a thermo outlier comparison with its readable name, outcome and the full sentence", async () => {
        render(
            <ReviewRecordSignals
                record={record({
                    flagged: true,
                    scientific_checks: [
                        fx.scientificCheck({ check: "thermo_outlier_comparison", code: "h298_differs_from_other_calculations", message: THERMO_OUTLIER }),
                    ],
                })}
            />,
        )
        await open()
        expect(screen.getByText("Formation enthalpy against the entry's other values")).toBeInTheDocument()
        const item = screen.getByText("Formation enthalpy against the entry's other values").closest("li")!
        expect(within(item).getByText(/found a disagreement/)).toBeInTheDocument()
        // The difference, the tolerance and the correction schemes ride in the server's sentence, shown whole.
        expect(screen.getByText(THERMO_OUTLIER)).toBeInTheDocument()
        expect(screen.getByText(THERMO_OUTLIER).textContent).toContain("+13.2 kJ/mol")
        expect(screen.getByText(THERMO_OUTLIER).textContent).toContain("cs_aec_one")
    })

    it("reads an unknown check as words, never as a bare token", async () => {
        render(<ReviewRecordSignals record={record({ scientific_checks: [fx.scientificCheck({ check: "future_check_runner", outcome: "finding" })] })} />)
        await open()
        expect(screen.getByText("Scientific check: future check runner")).toBeInTheDocument()
        expect(document.body.textContent).not.toContain("future_check_runner")
    })

    it("lists findings first, then passed and not judged, and folds not-run checks into one line", async () => {
        render(
            <ReviewRecordSignals
                record={record({
                    scientific_checks: [
                        fx.scientificCheck({ check: "gibbs_self_consistency", outcome: "passed", message: "PASSED_SENTENCE" }),
                        fx.scientificCheck({ check: "isotope_identity_consistency", outcome: "not_run", code: "never_run", message: "NR1", checked_at: null }),
                        fx.scientificCheck({ check: "wide_basin_consistency", outcome: "not_run", code: "never_run", message: "NR2", checked_at: null }),
                        fx.scientificCheck({ check: "thermo_outlier_comparison", outcome: "finding", message: "FINDING_SENTENCE" }),
                        fx.scientificCheck({ check: "formation_0k_298k_consistency", outcome: "not_judged", message: "NOT_JUDGED_SENTENCE" }),
                    ],
                })}
            />,
        )
        await open()
        const items = screen.getAllByRole("listitem").map((item) => item.textContent ?? "")
        const order = ["FINDING_SENTENCE", "PASSED_SENTENCE", "NOT_JUDGED_SENTENCE", "2 checks not run yet"]
        const positions = order.map((text) => items.findIndex((item) => item.includes(text)))
        expect(positions.every((p) => p >= 0)).toBe(true)
        expect([...positions].sort((a, b) => a - b)).toEqual(positions)
        expect(screen.queryByText("NR1")).toBeNull()
    })

    it("dates a check that ran", async () => {
        render(<ReviewRecordSignals record={record({ scientific_checks: [fx.scientificCheck({ checked_at: "2026-12-06T10:00:00" })] })} />)
        await open()
        const item = screen.getByText("Gibbs energy identity").closest("li")!
        expect(within(item).getByText(/2026-12-06/)).toBeInTheDocument()
    })
})
