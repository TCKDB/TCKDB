import { equationNeedsStructure, type EquationParticipantInput } from "../domain/reactionEquation"
import { orientationBasisWord, RATE_ARROW, rateEquationSides, reversibleWord, type RateStatement } from "../domain/rateOrientation"
import { ReactionEquation } from "./ReactionEquation"

/**
 * The rows that say what a rate is the rate of: the species it consumes and produces (always written one way, consumed
 * side first), how that relates to the entry as written, and whether the record says the rate is reversible. Rendered inside a `<dl className="kv-list">`.
 */
export function RateOrientationFacts({ statement, participants }: {
    statement: RateStatement
    /** The reaction entry's own participants, both sides. */
    participants: readonly EquationParticipantInput[]
}) {
    const orientation = statement.rate_orientation ?? null
    const sides = rateEquationSides(orientation, participants)
    const basis = orientation ? orientation.basis : "not_recorded"
    const basisWord = orientationBasisWord(basis)
    return (
        <>
            <div className="rate-orientation-fact">
                <dt>Rate of</dt>
                <dd>
                    {sides
                        ? (
                            <ReactionEquation
                                reactants={sides.consumes}
                                products={sides.produces}
                                arrow={RATE_ARROW}
                                formulaOnly={!equationNeedsStructure(sides.consumes, sides.produces)}
                            />
                        )
                        : <span className="absent">Direction not stated</span>}
                </dd>
            </div>
            <div>
                <dt>Direction</dt>
                <dd>{basisWord ?? <code className="t-preserve-case">{basis}</code>}</dd>
            </div>
            <div>
                <dt>Reversible</dt>
                <dd>{reversibleWord(statement.reversible)}</dd>
            </div>
        </>
    )
}
