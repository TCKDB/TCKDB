import type { EquationArrow, EquationParticipantInput } from "./reactionEquation"

/** What a rate consumes and produces, as the kinetics record's `rate_orientation` states it. */
export interface RateOrientation {
    consumes?: readonly RateOrientationSpecies[] | null
    produces?: readonly RateOrientationSpecies[] | null
    basis: string
    reaction_entry_ref?: string | null
}

export interface RateOrientationSpecies {
    species_entry_ref: string
    stoichiometry: number
}

/** A kinetics record's own statement of its rate: the sides, and whether the reverse follows from equilibrium. */
export interface RateStatement {
    direction?: string | null
    reversible?: boolean | null
    rate_orientation?: RateOrientation | null
}

const BASIS_WORDS: Readonly<Record<string, string>> = {
    entry_as_written: "Forward, as this entry is written",
    entry_reversed: "Reverse, opposite to how this entry is written",
    symmetric: "Both sides of this entry are the same species",
    not_recorded: "Not stated",
}

/** TCKDB's wording for what the rate's sides rest on; a basis with no wording returns null and is shown as code. */
export const orientationBasisWord = (basis: string): string | null => (Object.hasOwn(BASIS_WORDS, basis) ? BASIS_WORDS[basis] : null)

/** `reversible` in words: true, false, or not stated. Null is never read as "no". */
export function reversibleWord(reversible: boolean | null | undefined): string {
    if (reversible === true) return "Yes"
    if (reversible === false) return "No"
    return "Not stated"
}

/**
 * The arrow of a rate, always one way: the left side is what the rate coefficient consumes. Whether the record says
 * the rate is reversible is stated by `reversibleWord`, never by the arrow.
 */
export const RATE_ARROW: EquationArrow = "one_way"

/** True when the record states the two sides of its rate. */
export function hasRateSides(orientation: RateOrientation | null | undefined): orientation is RateOrientation & {
    consumes: readonly RateOrientationSpecies[]
    produces: readonly RateOrientationSpecies[]
} {
    return !!orientation && Array.isArray(orientation.consumes) && Array.isArray(orientation.produces)
        && orientation.consumes.length > 0 && orientation.produces.length > 0
}

/**
 * The rate's two sides as equation participants, each species taken from the entry's own participants by ref.
 * Null when the record states no sides or names a species the participants do not hold.
 */
export function rateEquationSides<P extends EquationParticipantInput>(
    orientation: RateOrientation | null | undefined,
    participants: readonly P[],
): { consumes: P[]; produces: P[] } | null {
    if (!hasRateSides(orientation)) return null
    const byRef = new Map(participants.map((participant) => [participant.species_entry_ref, participant] as const))
    const side = (rows: readonly RateOrientationSpecies[]): P[] | null => {
        const built: P[] = []
        for (const [index, row] of rows.entries()) {
            const participant = byRef.get(row.species_entry_ref)
            if (!participant) return null
            built.push({ ...participant, stoichiometry: row.stoichiometry, participant_index: index + 1 })
        }
        return built
    }
    const consumes = side(orientation.consumes)
    const produces = side(orientation.produces)
    return consumes && produces ? { consumes, produces } : null
}

function sideKey(rows: readonly RateOrientationSpecies[], idOf: (speciesEntryRef: string) => string): string {
    const counts = new Map<string, number>()
    for (const row of rows) counts.set(idOf(row.species_entry_ref), (counts.get(idOf(row.species_entry_ref)) ?? 0) + row.stoichiometry)
    return [...counts].map(([id, count]) => `${count} ${id}`).sort().join("+")
}

/**
 * Identifies what a rate consumes and produces, whichever way its entry is written; null when not stated. Species
 * entries are compared by ref unless `idOf` maps each to something coarser, such as its species.
 */
export function rateOrientationKey(
    orientation: RateOrientation | null | undefined,
    idOf: (speciesEntryRef: string) => string = (ref) => ref,
): string | null {
    return hasRateSides(orientation) ? `${sideKey(orientation.consumes, idOf)}>${sideKey(orientation.produces, idOf)}` : null
}

/** The rate as plain text, "CH4 + OH → CH3 + H2O", consumed side first, each species named through `label`; null when not stated. */
export function rateOrientationText(statement: RateStatement, label: (speciesEntryRef: string) => string): string | null {
    const orientation = statement.rate_orientation
    if (!hasRateSides(orientation)) return null
    const side = (rows: readonly RateOrientationSpecies[]) => rows
        .map((row) => `${row.stoichiometry > 1 ? `${row.stoichiometry} ` : ""}${label(row.species_entry_ref)}`)
        .join(" + ")
    return `${side(orientation.consumes)} → ${side(orientation.produces)}`
}
