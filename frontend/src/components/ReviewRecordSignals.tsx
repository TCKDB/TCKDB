import "../admin.css"
import { adminDate } from "../domain/machineReviewWords"
import { checkNameWords, checkOutcomeWords, signalCounts } from "../domain/reviewSignalWords"
import type { ReviewQueueRecord, ScientificCheck } from "../types/recordReview"
import { Disclosure } from "./Disclosure"

/**
 * What the server found about one queue record: its deposit warnings, scientific check results and named evidence
 * gaps, in TCKDB's own sentences. The comparison figures of an outlier check (the difference, the tolerance and the
 * correction schemes of the values compared) are inside the server's sentence for it and are shown as served; nothing
 * here reads them back out of the text.
 */

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** Findings first, then what passed or was not judged. Checks that did not run are folded into one line elsewhere. */
function ranOrdered(checks: ScientificCheck[]): ScientificCheck[] {
    const rank = (c: ScientificCheck) => (c.outcome === "finding" ? 0 : c.outcome === "passed" ? 1 : 2)
    return checks.filter((c) => c.outcome !== "not_run").sort((a, b) => rank(a) - rank(b))
}

export function ReviewRecordSignals({ record }: { record: ReviewQueueRecord }) {
    const counts = signalCounts(record)
    const ran = ranOrdered([...record.scientific_checks])
    const notRun = record.scientific_checks.filter((c) => c.outcome === "not_run").length
    const anything = record.deposit_warnings.length > 0 || record.evidence_gaps.length > 0 || record.scientific_checks.length > 0
    if (!record.flagged && !anything) return null

    return (
        <div className="review-signals">
            <p className="review-signals-line">
                {record.flagged && <span className="flag-marker">Flagged</span>}
                {counts.length > 0 && <span className="review-signals-counts">{counts.join(" · ")}</span>}
            </p>
            {anything && (
                <Disclosure summary="Warnings and checks…">
                    {record.deposit_warnings.length > 0 && (
                        <>
                            <h4 className="review-signals-head">Deposit warnings</h4>
                            <ul className="review-signals-list">
                                {record.deposit_warnings.map((warning, index) => (
                                    <li key={`${warning.code}:${warning.field}:${index}`}>
                                        <p className="review-signals-message">{warning.message}</p>
                                        <p className="admin-hint">
                                            Where in the deposit: <span className="data">{warning.field}</span>
                                            {warning.register_entry !== null && <> · Register entry {warning.register_entry}</>}
                                        </p>
                                    </li>
                                ))}
                            </ul>
                        </>
                    )}
                    {record.evidence_gaps.length > 0 && (
                        <>
                            <h4 className="review-signals-head">Evidence gaps</h4>
                            <ul className="review-signals-list">
                                {record.evidence_gaps.map((gap) => (
                                    <li key={gap.code}>
                                        <p className="review-signals-message">{gap.message}</p>
                                        <p className="admin-hint">
                                            Field to fill: <span className="data">{gap.field}</span>
                                        </p>
                                    </li>
                                ))}
                            </ul>
                        </>
                    )}
                    {(ran.length > 0 || notRun > 0) && (
                        <>
                            <h4 className="review-signals-head">Scientific checks</h4>
                            <ul className="review-signals-list">
                                {ran.map((check) => (
                                    <li key={check.check}>
                                        <p className="review-signals-check">
                                            <strong>{checkNameWords(check.check)}</strong>
                                            <span className={check.outcome === "finding" ? "severity-warning" : "admin-hint"}>
                                                {" "}
                                                {checkOutcomeWords(check.outcome)}
                                            </span>
                                            {check.checked_at !== null && (
                                                <span className="admin-hint"> · checked {adminDate(check.checked_at)}</span>
                                            )}
                                        </p>
                                        <p className="review-signals-message">{check.message}</p>
                                    </li>
                                ))}
                                {notRun > 0 && (
                                    <li className="admin-hint">{plural(notRun, "check", "checks")} not run yet</li>
                                )}
                            </ul>
                        </>
                    )}
                </Disclosure>
            )}
        </div>
    )
}
