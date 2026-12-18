import { Link } from "react-router-dom"
import { NewTabNote } from "./RecordLocationCell"
import { recordRoute } from "../domain/recordRoute"
import { tokenWords, type OptimizationCheck, type ParsedOptimizationCheck } from "../domain/machineReviewToolSteps"

const VERDICT_WORDS: Record<string, string> = {
    not_converged: "did not converge",
    large_change: "large change from the input geometry",
    already_optimized_start: "started from an already optimised geometry",
    ok: "converged with an ordinary change",
    unknown: "cannot be told from the stored data",
}

const SOURCE_WORDS: Record<string, string> = {
    geometry_validation: "stored geometry validation",
    computed: "computed by TCKDB from the stored atoms",
    default: "TCKDB default",
}

const INPUT_SOURCE_WORDS: Record<string, string> = {
    deposited: "deposited",
    extracted_from_artifact: "extracted from the log",
}

const ERROR_SENTENCES: Record<string, string> = {
    refused: "The optimisation check was refused (the calculation was not offered to the reviewer).",
    invalid_arguments: "The arguments of the optimisation check were not understood.",
    unknown_tool: "The optimisation check tool was not recognised.",
    not_available: "The optimisation check had no result.",
}

function words(table: Record<string, string>, token: string | null): string {
    return token === null ? "not recorded" : (table[token] ?? tokenWords(token))
}

function convergedWords(converged: boolean | null): string {
    return converged === null ? "not recorded" : converged ? "yes" : "no"
}

function rmsdWords(check: OptimizationCheck): string {
    if (check.input_is_output) return "not computed (the stored input geometry is the output itself)"
    if (check.rmsd_angstrom === null) return "not available"
    return `${check.rmsd_angstrom.toFixed(3)} Å (${words(SOURCE_WORDS, check.rmsd_source)})`
}

function thresholdWords(check: OptimizationCheck): string {
    if (check.large_change_threshold_angstrom === null) return "not recorded"
    return `${check.large_change_threshold_angstrom} Å (${words(SOURCE_WORDS, check.threshold_source)})`
}

function InputFrom({ from }: { from: NonNullable<OptimizationCheck["input_from"]> }) {
    const href = recordRoute("calculation", from.public_ref)
    const level = from.level === null ? "level not recorded" : from.level
    const sameLevel = from.same_level === null ? "" : from.same_level ? ", same level" : ", different level"
    return (
        <>
            {href === null ? (
                <span className="data">{from.public_ref}</span>
            ) : (
                <Link to={href} className="data" target="_blank" rel="noopener noreferrer">
                    {from.public_ref}
                    <NewTabNote />
                </Link>
            )}{" "}
            ({from.type === null ? "type not recorded" : tokenWords(from.type)} at <span className="t-preserve-case">{level}</span>
            {sameLevel})
        </>
    )
}

/**
 * What the optimization_check tool returned for one calculation: how the optimisation ended, how far it moved the
 * geometry, what it started from, and the verdict TCKDB computed. Every value is TCKDB's; the model reads it.
 */
export function OptimizationCheckResult({ result }: { result: ParsedOptimizationCheck }) {
    if (result.kind === "not_available") {
        return <p>The optimisation check had no result for this calculation: {tokenWords(result.reason)}.</p>
    }
    if (result.kind === "error") {
        return <p>{ERROR_SENTENCES[result.code] ?? `The optimisation check returned an error (${tokenWords(result.code)}).`}</p>
    }
    const { check } = result
    return (
        <div className="optimization-check-result">
            <dl className="kv-list">
                <div>
                    <dt>Verdict</dt>
                    <dd>
                        <strong>{words(VERDICT_WORDS, check.verdict)}</strong>
                        {check.verdict === "unknown" && check.unknown_because.length > 0 && (
                            <> ({check.unknown_because.map(tokenWords).join("; ")})</>
                        )}
                    </dd>
                </div>
                <div>
                    <dt>Steps</dt>
                    <dd>{check.n_steps === null ? "not recorded" : check.n_steps}</dd>
                </div>
                <div>
                    <dt>Converged</dt>
                    <dd>{convergedWords(check.converged)}</dd>
                </div>
                <div>
                    <dt>RMSD, input to output</dt>
                    <dd>{rmsdWords(check)}</dd>
                </div>
                <div>
                    <dt>Large-change threshold</dt>
                    <dd>{thresholdWords(check)}</dd>
                </div>
                <div>
                    <dt>Input geometry</dt>
                    <dd>
                        {check.input_geometry_source === null ? "none stored" : words(INPUT_SOURCE_WORDS, check.input_geometry_source)}
                        {check.input_is_output && " (same row as the output, a placeholder)"}
                    </dd>
                </div>
                <div>
                    <dt>Input from</dt>
                    <dd>{check.input_from === null ? "not linked" : <InputFrom from={check.input_from} />}</dd>
                </div>
            </dl>
            {check.truncated && <p className="admin-hint">Part of this result was left out to keep it short.</p>}
        </div>
    )
}
