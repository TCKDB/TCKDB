import { Link } from "react-router-dom"
import type { ReactionBrowseRecord } from "../api/browseApi"
import { BrowseEnergyLevels } from "./BrowseEnergyLevels"
import { equationText, WRITTEN_OPPOSITE_NOTE, type EquationParticipantInput } from "../domain/reactionEquation"
import { ReactionEquation } from "./ReactionEquation"
import { ReactionFamilyDisplay } from "./ReactionFamilyDisplay"
import { ReferenceChip } from "./ReferenceTier"

function token(value: string) {
    return value.replaceAll("_", " ")
}

function toEquationParticipants(participants: ReactionBrowseRecord["reactants"]): EquationParticipantInput[] {
    return participants.map((participant) => ({
        species_entry_ref: participant.species_entry_ref,
        species_entry_label: participant.species_entry_label,
        species_entry_kind: participant.species_entry_kind,
        electronic_state_kind: participant.electronic_state_kind,
        stereo_label: participant.stereo_label,
        stereo_descriptor: participant.stereo_descriptor,
        stereo_resolution: participant.stereo_resolution,
        isotope_key: participant.isotope_key,
        electronic_state_label: participant.electronic_state_label,
        term_symbol: participant.term_symbol,
        smiles: participant.smiles,
        stoichiometry: participant.stoichiometry,
        participant_index: participant.participant_index,
    }))
}

/**
 * The "reaction" browse kind: leads with the equation (via the
 * shared `ReactionEquation` component -- imported, not
 * forked), then family, review, and the
 * two availability flags.
 *
 * Link target is `/reactions/:reaction_ref` (the CHOOSER), not
 * `/reaction-entries/:reaction_entry_ref` (one deposit): selecting a
 * reaction in the browse goes to the reaction, and there the reader selects
 * the relevant entry, as with species. `SpeciesBrowseRow.tsx` does exactly this
 * (title -> `/species/:species_ref`, the identity/chooser; each entry ->
 * its own `/species-entries/:ref` as a SEPARATE, secondary link) -- this
 * row mirrors that same identity/entry relationship instead of
 * skipping straight to the one deposit. `ReactionOverviewPage.tsx`
 * (`/reactions/:reactionRef`) is that chooser: it lists every entry under
 * this reaction identity and lets the reader pick, the same job
 * `SpeciesOverviewPage`-adjacent chooser semantics already serve for
 * species. A `reaction_ref` handed a `rxe_...` value there redirects by
 * prefix check, so `record.reaction_ref` (never `record.reaction_entry_ref`)
 * is always the right target here.
 *
 * The one entry this row itself represents is still reachable -- as a
 * SECOND, explicit link in the footer (`browse-row-entry-link`,
 * `/reaction-entries/:reaction_entry_ref`), not folded into the title.
 * This is `SpeciesBrowseRow`'s own solution to reaching an individual
 * deposit without nesting anchors, carried over: a link to the entry that
 * is a SIBLING of the title link, never nested inside it. The footer
 * already had to solve exactly this "must stay clickable/selectable
 * despite the full-row stretched overlay" problem for the ref text (see
 * the CSS mechanic below) -- putting the new entry link there costs no
 * new elevation rule, since `.reaction-browse-row .browse-row-footer`
 * already paints above the overlay.
 *
 * The row renders `ReactionEquation` with `linkParticipants={false}` (the
 * opt-out `ReactionEquation.tsx` provides for this caller), turning the
 * equation into plain text, and wraps that plain text in ONE real
 * `<Link>` to the reaction identity, so the whole card is one click target:
 * nested anchors break, and per-participant links would leave the row
 * nearly unclickable. A reader who wants a specific participant reaches it
 * from the reaction entry page, where `ReactionEquation` renders the links.
 * This is `TransitionStateBrowseRow`'s own `.browse-row-title
 * ::after` mechanic (shared class, shared selector shape, scoped by
 * `.reaction-browse-row` in `browse.css` instead of `.ts-browse-row`):
 * the `<Link>` wraps the visible title content, and an
 * absolutely-positioned empty `::after` pseudo-element stretches it
 * (`inset: 0`) to the row's full box against `.reaction-browse-row`'s own
 * `position: relative` -- a click anywhere in the card lands on that one
 * anchor. The footer (so the ref AND the new entry link stay reachable,
 * the same non-goal `TransitionStateBrowseRow`'s own doc comment names)
 * is given its own `position: relative` there so it paints above the
 * overlay per DOM order, the identical mechanic that component's own
 * comment documents in more depth. The pills row (`.browse-row-entries`)
 * is deliberately NOT elevated, matching that component's own choice --
 * neither review nor the two availability pills carry a value a reader
 * needs to select or click through, so leaving them inside the click
 * target does not cost anything.
 *
 * `entry_orientation`: a reactant/product SMILES search matches each field against the side it names unless the
 * reader ticks "Also match entries written the other way round" (`OrientationField`, `BrowseFilterForm.tsx`). A row
 * whose entry is written the other way round from the query says so in a plain note; `as_queried`, `symmetric` and
 * an absent value say nothing.
 */
export function ReactionBrowseRow({ record, reference = false }: { record: ReactionBrowseRecord; reference?: boolean }) {
    const target = `/reactions/${record.reaction_ref}`
    const entryTarget = `/reaction-entries/${record.reaction_entry_ref}`
    const reviewStatusText = token(record.review.status)
    const writtenOpposite = record.entry_orientation === "opposite"
    const kineticsCount = record.availability.kinetics_count

    return (
        <li className="browse-row card reaction-browse-row">
            <div className="browse-row-headline">
                <p className="reaction-browse-row-title">
                    {/* Deliberately NO `aria-label` here: the equation is the
                        Link's own visible content (the sign's "reacts to form"
                        aria-label included), so the browser's own
                        accname computation already reads as an English
                        sentence -- e.g. "[NH2] + [NH2] reacts to form NN". A served
                        `record.equation` string is NOT a substitute: it
                        need not share the rendered words, a WCAG 2.5.3
                        "Label in Name" failure.
                        `TransitionStateBrowseRow` builds its aria-label from the
                        same rendered-equation string its Link displays;
                        there is no equivalent here, so there is no
                        aria-label override. */}
                    {/* A reference-only reaction has no scientific overview, so its equation is not a link: the entry link below is. */}
                    {reference ? (
                        <span className="browse-row-title">
                            <ReactionEquation
                                linkParticipants={false}
                                products={toEquationParticipants(record.products)}
                                reactants={toEquationParticipants(record.reactants)}
                            />
                        </span>
                    ) : (
                        <Link className="browse-row-title" to={target}>
                            <ReactionEquation
                                linkParticipants={false}
                                products={toEquationParticipants(record.products)}
                                reactants={toEquationParticipants(record.reactants)}
                            />
                        </Link>
                    )}
                </p>
                <span className="browse-row-meta">
                    <ReactionFamilyDisplay
                        display={record.family_display}
                        family={record.family}
                        familyDisplayName={record.family_display_name}
                        depositorSupplied={record.depositor_supplied}
                        prefix="Family"
                        absent="family not recorded"
                    />
                </span>
            </div>
            <ul className="browse-row-entries">
                <li className="browse-entry-chip">
                    {reference
                        ? <ReferenceChip />
                        : <span className="value-pill value-pill--muted browse-entry-review">{reviewStatusText}</span>}
                </li>
                {/* The availability facts count scientific records only, so on a reference row "no kinetics deposited" would be false. */}
                {!reference && <li className="browse-entry-chip">
                    {/* Two per-record availability facts, one pill each -- never
                        "none exist", since these describe THIS entry's own
                        deposited evidence, not the archive as a whole. A muted
                        pill states the absence plainly rather than omitting the
                        fact ("no kinetics deposited", not silence). */}
                    <span className={record.availability.has_kinetics ? "value-pill" : "value-pill value-pill--muted"}>
                        {record.availability.has_kinetics ? (kineticsCount ? `${kineticsCount} kinetics` : "has kinetics") : "no kinetics deposited"}
                    </span>
                    <span className={record.availability.has_transition_state ? "value-pill" : "value-pill value-pill--muted"}>
                        {record.availability.has_transition_state ? "has transition state" : "no transition state deposited"}
                    </span>
                    {!reference && <BrowseEnergyLevels levels={record.availability.energy_levels} more={record.availability.energy_levels_more} />}
                </li>}
            </ul>
            <p className="browse-row-footer">
                {writtenOpposite && (
                    <span className="browse-row-evidence">{WRITTEN_OPPOSITE_NOTE}</span>
                )}
                {/* The one deposit THIS row itself represents -- a second,
                    SIBLING link (never nested inside the title's own
                    `<Link>`), reachable even though the title now points at
                    the reaction identity/chooser instead. Sits inside
                    `.browse-row-footer`, which is already elevated above
                    the full-row stretched overlay (see this component's own
                    doc comment and the CSS rule below) for exactly this
                    reason -- no new elevation rule needed on top of the one
                    the ref text already required. */}
                <Link className="browse-row-entry-link" to={entryTarget} aria-label={`View this deposit, ${equationText(toEquationParticipants(record.reactants), toEquationParticipants(record.products))}`}>View this deposit</Link>
            </p>
        </li>
    )
}
