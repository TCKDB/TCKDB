import { z } from "zod"
import { entryFacetFields } from "./scientificSchemas"
import { parseScientificResponse, requestScientificJson } from "./scientificTransport"
import type { EquationParticipantInput } from "../domain/reactionEquation"
import { BARE_NOTICE_REACTIONS } from "../domain/bareEntry"

const participantSchema = z.object({
    species_entry_ref: z.string(),
    species_entry_label: z.string().nullable().optional(),
    ...entryFacetFields,
    smiles: z.string(),
    stoichiometry: z.number().optional().default(1),
    participant_index: z.number(),
}).passthrough()

const responseSchema = z.object({
    records: z.array(z.object({
        reaction_entry_ref: z.string(),
        deposit_position: z.number().int().nullish(),
        reactants: z.array(participantSchema),
        products: z.array(participantSchema),
    }).passthrough()),
    pagination: z.object({ total: z.number() }).passthrough().nullish(),
}).passthrough()

export type EntryReaction = { reactionEntryRef: string; depositPosition: number | null; reactants: EquationParticipantInput[]; products: EquationParticipantInput[] }

/** The reaction entries that name one species entry, as the entry's own page lists them: the first few and the total. */
export type EntryReactions = { total: number; reactions: EntryReaction[] }

/** `key` is the species entry ref. */
export async function loadEntryReactions(key: string, signal?: AbortSignal, onRateLimited?: (retryAfterSeconds: number) => void): Promise<EntryReactions> {
    const query = new URLSearchParams({ reactant_entry_refs: key, orientation: "any", limit: String(BARE_NOTICE_REACTIONS) })
    const payload = await requestScientificJson(`/api/v1/scientific/reactions/search?${query}`, signal, onRateLimited)
    const response = parseScientificResponse(responseSchema, payload, "reactions naming an entry")
    return {
        total: response.pagination?.total ?? response.records.length,
        reactions: response.records.map((record) => ({ reactionEntryRef: record.reaction_entry_ref, depositPosition: record.deposit_position ?? null, reactants: record.reactants, products: record.products })),
    }
}
