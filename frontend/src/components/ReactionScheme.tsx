import { Fragment } from "react"
import { Link } from "react-router-dom"
import "../reaction-scheme.css"
import { arrowGlyph, buildEquationSides, schemeAriaLabel, type EquationArrow, type EquationParticipant, type EquationParticipantInput } from "../domain/reactionEquation"
import { ParticipantChips } from "./ParticipantChips"

function Participant({ participant }: { participant: EquationParticipant }) {
    return (
        <Link className="reaction-scheme-molecule" to={`/species-entries/${participant.speciesEntryRef}`}>
            <span className="reaction-scheme-name">
                {participant.coefficient > 1 && <span className="t-preserve-case">{participant.coefficient} × </span>}
                <code className="t-preserve-case" title={participant.smiles}>{participant.smiles}</code>
                <ParticipantChips chips={participant.chips} />
            </span>
        </Link>
    )
}

/** The reaction as a row: one side, the sign between them, the other side. Each molecule links to its entry. */
export function ReactionScheme({ reactants, products, arrow = "one_way" }: {
    reactants: EquationParticipantInput[]
    products: EquationParticipantInput[]
    arrow?: EquationArrow
}) {
    const sides = buildEquationSides(reactants, products)
    const side = (participants: EquationParticipant[]) => participants.map((participant, index) => (
        <Fragment key={participant.speciesEntryRef}>
            {index > 0 && <span className="reaction-scheme-plus" aria-hidden="true">+</span>}
            <Participant participant={participant} />
        </Fragment>
    ))
    return (
        <div className="reaction-scheme" role="group" aria-label={schemeAriaLabel(sides.reactants, sides.products, arrow)}>
            <div className="reaction-scheme-side">{side(sides.reactants)}</div>
            <span className="reaction-scheme-arrow" aria-hidden="true">{arrowGlyph(arrow)}</span>
            <div className="reaction-scheme-side">{side(sides.products)}</div>
        </div>
    )
}
