import { JsonDisclosure } from "./JsonDisclosure"
import { ReferenceEnthalpyResult } from "./ReferenceEnthalpyResult"
import { stepDuration, stepWords } from "../domain/machineReviewJob"
import { parseReferenceEnthalpy, parseToolJson, type ToolStep } from "../domain/machineReviewToolSteps"
import type { RecordLocationRead } from "../types/machineReviewJob"

/** The result of a step: a table for the reference enthalpy tool, formatted JSON for every other. */
function StepResult({ step, locations }: { step: ToolStep; locations: Record<string, RecordLocationRead> }) {
    const parsed = parseToolJson(step.result?.detail?.output)
    if (parsed === null) return null
    if (step.name === "reference_enthalpy" && parsed.ok) {
        const reference = parseReferenceEnthalpy(parsed.value)
        if (reference !== null) {
            return (
                <div>
                    <h4>Result</h4>
                    <ReferenceEnthalpyResult result={reference} locations={locations} />
                </div>
            )
        }
    }
    return <JsonDisclosure summary="Result" parsed={parsed} />
}

/**
 * One tool call of a review: what the model asked and what came back. Each half shows only when it was stored.
 */
export function MachineReviewToolStep({ step, locations }: { step: ToolStep; locations: Record<string, RecordLocationRead> }) {
    const first = step.call ?? step.result
    if (first === null) return null
    const args = parseToolJson(step.call?.detail?.arguments)
    const duration = step.result === null ? null : stepDuration(step.result)
    return (
        <li className="card machine-review-tool-step">
            <h3>Step {first.seq}: {stepWords(first)}</h3>
            <p className="admin-hint">
                {step.result === null
                    ? "No result was recorded for this call."
                    : step.result === first
                      ? `Status ${step.result.status_code ?? "none recorded"}`
                      : `Step ${step.result.seq}: ${stepWords(step.result)} · status ${step.result.status_code ?? "none recorded"}`}
                {duration !== null && <> · {duration}</>}
            </p>
            {args !== null && <JsonDisclosure summary="Arguments" parsed={args} />}
            <StepResult step={step} locations={locations} />
        </li>
    )
}
