import { Disclosure } from "./Disclosure"
import { RecordLink } from "./RecordLink"
import { rateTreatmentText } from "../domain/rateTreatment"
import type { RateTreatmentSource } from "../domain/rateTreatment"
import "../rate-treatment.css"

/**
 * The "Rate treatment" row of a kinetics record: how a rate with no saddle point was obtained, in words, the facts the
 * record states for its method, and the path points of a variational rate in a closed details element. A rate through
 * a transition state has no such row.
 */
export function RateTreatmentFact({ record }: { record: RateTreatmentSource }) {
    const text = rateTreatmentText(record)
    if (!text) return null
    return (
        <div className="rate-treatment">
            <dt>Rate treatment</dt>
            <dd>
                <p className="rate-treatment-summary">{text.summary}</p>
                {text.details.length > 0 && (
                    <ul className="rate-treatment-details">
                        {text.details.map((detail) => (
                            <li key={detail.label}>{detail.label}: {detail.code ? <code className="data">{detail.value}</code> : <span className="t-preserve-case">{detail.value}</span>}</li>
                        ))}
                    </ul>
                )}
                {text.pathPoints.length > 0 && (
                    <Disclosure summary={`Path points (${text.pathPoints.length})`}>
                        <table className="data-table rate-treatment-points">
                            <thead>
                                <tr>
                                    <th scope="col">Point</th>
                                    <th scope="col">Distance (Å)</th>
                                    <th scope="col">Calculation</th>
                                </tr>
                            </thead>
                            <tbody>
                                {text.pathPoints.map((point) => (
                                    <tr key={point.ordinal}>
                                        <th scope="row">{point.ordinal}</th>
                                        <td><code className="data">{point.distance}</code></td>
                                        <td>
                                            {point.calculationRef
                                                ? <RecordLink kind="calculation" to={`/calculations/${point.calculationRef}`} label={`Calculation of point ${point.ordinal}`}>Calculation</RecordLink>
                                                : <span className="record-identity-absent-inline">not shown</span>}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </Disclosure>
                )}
            </dd>
        </div>
    )
}
