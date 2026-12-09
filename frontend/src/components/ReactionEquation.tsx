import type { ReactNode } from "react"
import { ParticipantChips } from "./ParticipantChips"
import { Link } from "react-router-dom"
import { SpeciesFace } from "./Formula"
import { arrowGlyph, arrowWords, buildEquationSides, type EquationArrow, type EquationParticipant, type EquationParticipantInput } from "../domain/reactionEquation"

const NBSP = " "

/**
 * The reaction equation as this app's shared h1 -- reused verbatim by
 * `ReactionEntryPage` (title = the equation) and `ReactionOverviewPage`
 * (chooser h1), and promoted here from `TransitionStateEntryPage.tsx`'s
 * page-local `renderEquationWithBreaks` so a TS entry's own h1 (built from
 * the SAME `reaction.equation` string on that page, item: "both records of
 * one reaction must read alike") can migrate onto this component too where
 * that migration is contained -- see that page's own call site comment.
 *
 * Each participant is named by its SMILES (`SpeciesFace`, `./Formula.tsx`), in `code.data`, and links to its
 * species entry. Deliberately NOT `SpeciesEntryLink` here (unlike every other formula
 * link in this app) -- that component renders its optional stereo-label
 * suffix (`species_entry_label`, e.g. "Z") as bare inherited-size text
 * with no wrapping element to scope. Composed
 * into this h1 at `--type-display-2` (36px display face), "· Z isomer" inherited
 * the full 36px and read as the single largest, most prominent text on
 * the chooser page -- a plain-English aside outweighing the chemistry
 * itself. This component builds its own link markup instead so the chip
 * is a real element (`.reaction-equation-chip`) `reaction-entry.css` can
 * cap to body-text size independent of the surrounding h1's own step.
 * `code.data`'s own fixed `font: var(--type-data-font)` (13px mono) has
 * the opposite problem -- too SMALL inside a 36px h1 -- fixed the same
 * way, `font-size: inherit`.
 *
 * A participant's coefficient (from `domain/reactionEquation.ts`'s exact
 * collapse of repeated identical refs) renders as a plain leading number
 * only when greater than 1 -- "2 NH2", never "1 NH2".
 *
 * Every `+` and the arrow itself break with `&nbsp;<symbol><wbr> ` -- an
 * `&nbsp;` before the symbol keeps it glued to the PRECEDING participant
 * (a line never starts with a bare `+`/`=`), and the `<wbr>` right after it
 * is the one legal break point, so a long SMILES either side wraps at the
 * operator rather than at an arbitrary character.
 *
 * `arrow` says what joins the sides (`EquationArrow`): `equals`, the default, for a reaction entry as written;
 * `one_way` or `reversible` for a rate, whose sides are what it consumes and produces. The sign carries an
 * `aria-label` so a screen reader can tell the glyphs apart.
 *
 * `linkParticipants` (default `true`, so every current caller --
 * `ReactionEntryPage`/`ReactionOverviewPage` -- is unaffected) opts a
 * caller OUT of the per-participant `/species-entries/:ref` links,
 * rendering the same SMILES/chip content as plain text instead. The one
 * caller that passes `false`: `ReactionBrowseRow`, which wraps the whole
 * equation in its OWN single `<Link>` to the reaction entry -- with
 * participant links left on, that outer link would nest `<a>` inside
 * `<a>` (browsers silently break the outer one past the first nested
 * link), which is the exact defect this prop exists to let a browse row
 * opt out of.
 */
export function ReactionEquation({
    reactants,
    products,
    arrow = "equals",
    linkParticipants = true,
}: {
    reactants: EquationParticipantInput[]
    products: EquationParticipantInput[]
    arrow?: EquationArrow
    linkParticipants?: boolean
}) {
    const { reactants: reactantSide, products: productSide } = buildEquationSides(reactants, products)
    return (
        <>
            {renderSide(reactantSide, "reactant", linkParticipants)}
            {NBSP}
            <span aria-label={arrowWords(arrow)}>
                {arrowGlyph(arrow)}
            </span>
            <wbr />
            {" "}
            {renderSide(productSide, "product", linkParticipants)}
        </>
    )
}

function renderSide(
    participants: EquationParticipant[],
    keyPrefix: string,
    linkParticipants: boolean,
): ReactNode[] {
    const nodes: ReactNode[] = []
    participants.forEach((participant, index) => {
        if (index > 0) {
            nodes.push(
                <span key={`${keyPrefix}-sep-${index}`}>
                    {NBSP}+<wbr />{" "}
                </span>,
            )
        }
        nodes.push(
            <EquationParticipantFace
                key={participant.speciesEntryRef}
                participant={participant}
                linked={linkParticipants}
            />,
        )
    })
    return nodes
}

function EquationParticipantFace({
    participant,
    linked,
}: {
    participant: EquationParticipant
    linked: boolean
}) {
    const face = <SpeciesFace smiles={participant.smiles} />
    // Chips come from the structured facets only (`participantChips`), never the joined species_entry_label.
    const chip = participant.chips.length > 0 && (
        <span className="reaction-equation-chip"><ParticipantChips chips={participant.chips} /></span>
    )
    return (
        <>
            {participant.coefficient > 1 && `${participant.coefficient} `}
            {linked
                ? (
                    <Link to={`/species-entries/${participant.speciesEntryRef}`}>
                        {face}
                        {chip}
                    </Link>
                )
                : (
                    <>
                        {face}
                        {chip}
                    </>
                )}
        </>
    )
}
