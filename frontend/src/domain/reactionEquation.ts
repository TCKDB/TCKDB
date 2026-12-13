/**
 * Builds the reactant/product SIDES of a reaction equation from
 * `/full`'s `species.reactants[]`/`species.products[]` participants.
 *
 * A depositor can list the SAME species entry more than once on one side
 * (an equation written out atom by atom, e.g. `[NH2] + [NH2] <=> NN`
 * rather than a single row carrying `stoichiometry: 2`) -- this module
 * collapses repeated identical `species_entry_ref`s on one side into ONE
 * displayed participant with a summed coefficient, EXACT (the sum of each
 * grouped row's own `stoichiometry`, never a guess or a re-count of rows).
 * A single row already carrying `stoichiometry: 2` collapses to the same
 * shape trivially (one row, coefficient 2).
 *
 * `stoichiometry` is a §3A-additive field (not yet deployed as of this
 * PR): a participant row from a pre-deployment API has no `stoichiometry`
 * key at all, and the api layer (`api/reactionEntryApi.ts`) normalises
 * that absence to `1` before this module ever sees it -- one displayed
 * occurrence, the honest reading of "this API does not yet say how many".
 */

import { participantChips, type ParticipantFacets } from "./participantFacets"

export interface EquationParticipantInput extends ParticipantFacets {
    species_entry_ref: string
    species_entry_label?: string | null
    smiles: string
    formula?: string | null
    stoichiometry: number
    participant_index: number
}

export interface EquationParticipant {
    speciesEntryRef: string
    /** Chips from the structured facets ("Z isomer", "excited state"), never from the joined label. */
    chips: string[]
    smiles: string
    coefficient: number
}

export interface EquationSides {
    reactants: EquationParticipant[]
    products: EquationParticipant[]
}

function collapseSide(participants: EquationParticipantInput[]): EquationParticipant[] {
    const sorted = [...participants].sort((a, b) => a.participant_index - b.participant_index)
    const order: string[] = []
    const byRef = new Map<string, EquationParticipant>()
    for (const participant of sorted) {
        const existing = byRef.get(participant.species_entry_ref)
        if (existing) {
            existing.coefficient += participant.stoichiometry
            continue
        }
        byRef.set(participant.species_entry_ref, {
            speciesEntryRef: participant.species_entry_ref,
            chips: participantChips(participant),
            smiles: participant.smiles,
            coefficient: participant.stoichiometry,
        })
        order.push(participant.species_entry_ref)
    }
    return order.map((ref) => byRef.get(ref)!)
}

/**
 * What joins the two sides. `one_way`: a reaction entry as written, and a one-way rate, drawn from what it consumes
 * to what it produces. `reversible`: a rate that runs both ways.
 */
export type EquationArrow = "one_way" | "reversible"

const ARROW_GLYPHS: Readonly<Record<EquationArrow, string>> = { one_way: "→", reversible: "⇌" }
const ARROW_WORDS: Readonly<Record<EquationArrow, string>> = {
    one_way: "reacts to form",
    reversible: "reacts reversibly with",
}

export const arrowGlyph = (arrow: EquationArrow): string => ARROW_GLYPHS[arrow]
export const arrowWords = (arrow: EquationArrow): string => ARROW_WORDS[arrow]

/** Said on a search result whose entry writes the reaction the other way round from the query. */
export const WRITTEN_OPPOSITE_NOTE = "This entry is written the other way round from your search"

export function buildEquationSides(
    reactants: EquationParticipantInput[],
    products: EquationParticipantInput[],
): EquationSides {
    return { reactants: collapseSide(reactants), products: collapseSide(products) }
}

/**
 * The served `equation` string as the site writes it: its one ` = ` separator becomes an arrow. A SMILES has no
 * spaces, so a spaced ` = ` can only be the separator and a double bond ("N=N") is never touched. A string without
 * exactly one such separator comes back as it was.
 */
export function writtenEquation(served: string): string {
    const parts = served.split(" = ")
    return parts.length === 2 ? `${parts[0]} ${arrowGlyph("one_way")} ${parts[1]}` : served
}

/** The equation as plain text for a page title: "C + [OH] → [CH3] + O". */
export function equationText(
    reactants: EquationParticipantInput[],
    products: EquationParticipantInput[],
    arrow: EquationArrow = "one_way",
): string {
    const sides = buildEquationSides(reactants, products)
    const side = (participants: EquationParticipant[]) => participants
        .map((p) => `${p.coefficient > 1 ? `${p.coefficient} ` : ""}${p.smiles}`)
        .join(" + ")
    return `${side(sides.reactants)} ${arrowGlyph(arrow)} ${side(sides.products)}`
}

const spoken = (participant: EquationParticipant) =>
    `${participant.coefficient > 1 ? `${participant.coefficient} ` : ""}${participant.smiles}`

/** The equation read aloud: SMILES, "plus" between molecules and the sign between the sides in words. */
export function schemeAriaLabel(reactants: EquationParticipant[], products: EquationParticipant[], arrow: EquationArrow = "one_way"): string {
    const side = (participants: EquationParticipant[]) => participants.map(spoken).join(" plus ")
    return `${side(reactants)} ${arrowWords(arrow)} ${side(products)}`
}
