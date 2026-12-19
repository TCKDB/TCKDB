import { Link } from "react-router-dom"
import type { SpeciesBrowseRecord } from "../api/browseApi"
import { energyLevelsText, recordCountsText } from "../domain/browseRecordSummary"
import { chargeDisplay, spinDisplay } from "../domain/chemistryFormat"
import { SpeciesFace } from "./Formula"
import { ReferenceChip } from "./ReferenceTier"

function token(value: string) {
    return value.replaceAll("_", " ")
}

/**
 * A species row is titled by its SMILES (`SpeciesFace`), unlike the transition-state row, which leads with the
 * reaction it connects. It never falls back to the public ref.
 */
export function SpeciesBrowseRow({ record, reference = false }: { record: SpeciesBrowseRecord; reference?: boolean }) {
    return (
        <li className="browse-row card species-browse-row">
            <div className="browse-row-headline">
                {/* A reference-only species has no scientific overview, so its title is not a link: each entry below is. */}
                {reference
                    ? <span className="browse-row-title"><SpeciesFace smiles={record.canonical_smiles} /></span>
                    : (
                        <Link className="browse-row-title" to={`/species/${record.species_ref}`}>
                            <SpeciesFace smiles={record.canonical_smiles} />
                        </Link>
                    )}
                <span className="browse-row-meta">
                    charge {chargeDisplay(record.charge)} · spin {spinDisplay(record.multiplicity)}
                </span>
            </div>
            <ul className="browse-row-entries">
                {record.entries.map((entry) => {
                    // What the entry holds, from its own availability: scientific records only, so a reference row
                    // (whose records are not counted there) says nothing, and a count of zero is left out.
                    const counts = reference ? null : recordCountsText([["thermo", entry.availability?.thermo_count], ["statmech", entry.availability?.statmech_count]])
                    const levels = reference ? null : energyLevelsText(entry.availability?.energy_levels, entry.availability?.energy_levels_more)
                    return (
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
                            {counts && <span className="browse-entry-records">{counts}</span>}
                            {levels && <span className="browse-entry-levels">energy {levels}</span>}
                        </li>
                    )
                })}
            </ul>
        </li>
    )
}
