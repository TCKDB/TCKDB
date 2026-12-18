import { JsonDisclosure } from "./JsonDisclosure"
import { OptimizationCheckResult } from "./OptimizationCheckResult"
import { ReferenceEnthalpyResult } from "./ReferenceEnthalpyResult"
import { stepDuration, stepWords } from "../domain/machineReviewJob"
import { parseOptimizationCheck, parseReferenceEnthalpy, parseToolJson, type ToolStep } from "../domain/machineReviewToolSteps"
import { wordLabel, wordsFor } from "../domain/machineReviewWords"
import type { RecordLocationRead } from "../types/machineReviewJob"

function statusWords(code: string | null): string {
    if (code === null) return "none recorded"
    return wordsFor("toolStatus", code).known ? wordLabel("toolStatus", code) : code.replace(/_/g, " ")
}

/** The result of a step: a table for the reference enthalpy tool, facts for the optimisation check, formatted JSON for every other. */
function StepResult({ step, locations }: { step: ToolStep; locations: Record<string, RecordLocationRead> }) {
    const parsed = parseToolJson(step.result?.detail?.output)
    if (parsed === null) return null
    if (step.name === "reference_enthalpy" && parsed.ok) {
        const reference = parseReferenceEnthalpy(parsed.value)
        if (reference !== null) {
            return (
                <div>
                    <h3>Result</h3>
                    <ReferenceEnthalpyResult result={reference} locations={locations} />
                </div>
            )
        }
    }
    if (step.name === "optimization_check" && parsed.ok) {
        const check = parseOptimizationCheck(parsed.value)
        if (check !== null) {
            return (
                <div>
                    <h3>Result</h3>
                    <OptimizationCheckResult result={check} />
                </div>
            )
        }
    }
    return <JsonDisclosure summary="Result" label={`Result of step ${step.result?.seq ?? ""}`} parsed={parsed} />
}

/**
 * One tool call of a review: what the model asked and what came back. Each half shows only when it was stored.
 */
export function MachineReviewToolStep({
    step,
    locations,
    open = false,
}: {
    step: ToolStep
    locations: Record<string, RecordLocationRead>
    /** The job is still going, so a call without a result may only be waiting for it. */
    open?: boolean
}) {
    const first = step.call ?? step.result
    if (first === null) return null
    const args = parseToolJson(step.call?.detail?.arguments)
    const duration = step.result === null ? null : stepDuration(step.result)
    return (
        <li className="card machine-review-tool-step">
            <h2>Step {first.seq}: {stepWords(first)}</h2>
            <p className="admin-hint">
                {step.result === null
                    ? open
                        ? "Waiting for the result…"
                        : "No result was recorded for this call."
                    : step.result === first
                      ? `Status: ${statusWords(step.result.status_code)}`
                      : `Step ${step.result.seq}: ${stepWords(step.result)} · status: ${statusWords(step.result.status_code)}`}
                {duration !== null && <> · {duration}</>}
            </p>
            {args !== null && <JsonDisclosure summary="Arguments" label={`Arguments of step ${first.seq}`} parsed={args} />}
            <StepResult step={step} locations={locations} />
        </li>
    )
}
