import { Link } from "react-router-dom"
import type { SpeciesBrowseRecord } from "../api/browseApi"
import { chargeDisplay, spinDisplay } from "../domain/chemistryFormat"
import { SpeciesFace } from "./Formula"
import { ReferenceChip } from "./ReferenceTier"

function token(value: string) {
    return value.replaceAll("_", " ")
}

/**
 * A species row leads with STRUCTURE AND FORMULA, unlike the transition-state row, which has no formula and
 * leads with the reaction it connects instead. `SpeciesFace` (SMILES
 * leads, formula follows in parentheses) renders SMILES
 * alone (never falling back to the public ref, matching
 * `IdentifierSearch`'s `MatchHeadline` rule) when the archive computed no
 * formula for this species. `SpeciesFace` already puts the SMILES
 * in the title, so there is no separate SMILES line.
 */
export function SpeciesBrowseRow({ record, reference = false }: { record: SpeciesBrowseRecord; reference?: boolean }) {
    return (
        <li className="browse-row card species-browse-row">
            <div className="browse-row-headline">
                {/* A reference-only species has no scientific overview, so its title is not a link: each entry below is. */}
                {reference
                    ? <span className="browse-row-title"><SpeciesFace smiles={record.canonical_smiles} formula={record.formula} /></span>
                    : (
                        <Link className="browse-row-title" to={`/species/${record.species_ref}`}>
                            <SpeciesFace smiles={record.canonical_smiles} formula={record.formula} />
                        </Link>
                    )}
                <span className="browse-row-meta">
                    charge {chargeDisplay(record.charge)} · spin {spinDisplay(record.multiplicity)}
                </span>
            </div>
            <ul className="browse-row-entries">
                {record.entries.map((entry) => (
                    // Two SEPARATE pills, not one shared box -- classification
                    // (kind · state) and review status are different axes (the
                    // former is what the entry IS, the latter is curation
                    // status), and putting both inside one bordered chip made
                    // them read as a single fact ("NOT REVIEWED is part of the
                    // same pill as minimum · ground which should not be so").
                    <li className="browse-entry-chip" key={entry.species_entry_ref}>
                        <span className="value-pill browse-entry-kind-pill">
                            <Link to={`/species-entries/${entry.species_entry_ref}`}>
                                {token(entry.species_entry_kind)} · {token(entry.electronic_state_kind)}
                            </Link>
                        </span>
                        {reference
                            ? <ReferenceChip />
                            : <span className="value-pill value-pill--muted browse-entry-review">{token(entry.review.status)}</span>}
                    </li>
                ))}
            </ul>
        </li>
    )
}
