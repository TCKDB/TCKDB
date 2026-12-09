import { Link } from "react-router-dom"
import { ParticipantChips } from "./ParticipantChips"
import { SpeciesFace } from "./Formula"
import { participantChips, type ParticipantFacets } from "../domain/participantFacets"

/**
 * The "Species entry" link every record page that owns a species points at
 * `/species-entries/:ref`. The link text is `SpeciesFace` (the SMILES), or the words "Species entry" when none is served.
 *
 * It never prints anything from `species_entry_label`. That string is the
 * server's joined discriminator (stereo, state kind, state label, term symbol,
 * isotope key), and the state label and term symbol in it are depositor-typed;
 * a joined string cannot be taken apart on the client without guessing which
 * part is which. Pages that have the structured
 * fields (`stereo_label`, `electronic_state_kind`, `isotope_key`) show them
 * through `facetChips`.
 */
export function SpeciesEntryLink({ speciesEntryRef, smiles, facets }: {
    speciesEntryRef: string
    smiles?: string | null
    /** The computed identity facets the API serves beside the species context (never the joined label). */
    facets?: ParticipantFacets | null
}) {
    const chips = participantChips(facets)
    const base = smiles ? <SpeciesFace smiles={smiles} /> : <span>Species entry</span>
    return (
        <Link to={`/species-entries/${speciesEntryRef}`}>
            {base}
            <ParticipantChips chips={chips} />
        </Link>
    )
}
