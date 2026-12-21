import { z } from "zod"
import { recordReviewSchema, entryFacetFields, reactionEntryDepositorSuppliedSchema } from "./scientificSchemas"
import { listRequestEchoSchema, paginationSchema } from "./listEnvelope"
import { pageQuery, parsePagedRef } from "../domain/paging"
import { readWithHiddenFallback, type HiddenStatus } from "./hiddenByDefaultFallback"
import { parseScientificResponse, requestScientificJson } from "./scientificTransport"
import { reactionFamilyDerivationSchema, reactionFamilyDisplaySchema } from "./reactionFamilyDerivationSchema"

/**
 * `GET /scientific/reactions/search?reaction_ref=...` --
 * `backend/app/api/routes/scientific/reactions.py`, schema
 * `backend/app/schemas/reads/scientific_reactions.py`. This is the
 * `/reactions/:reactionRef` CHOOSER page's one request: every
 * `reaction_entry` deposited under one `rxn_...` reaction identity; the
 * site never merges or silently picks between them.
 *
 * `formula`/`stoichiometry` on each participant are the SAME §3A-additive
 * fields `reactionEntryApi.ts` marks optional, for the same reason (a
 * pre-deployment API omits them). `reactions/search` serves no
 * `created_at`/deposited-date field for a reaction-entry row -- this schema does not invent one; the chooser's own table
 * omits a "Deposited" column rather than show a fabricated value.
 */

const participantSchema = z.object({
    species_entry_ref: z.string(),
    /** The species the entry belongs to; two entries of one species share it. */
    species_ref: z.string().nullable().optional(),
    species_entry_label: z.string().nullable().optional(),
    ...entryFacetFields,
    smiles: z.string(),
    formula: z.string().nullable().optional(),
    stoichiometry: z.number().optional().default(1),
    participant_index: z.number(),
}).passthrough()

const availabilitySchema = z.object({
    has_kinetics: z.boolean(),
    has_transition_state: z.boolean(),
    kinetics_count: z.number(),
}).passthrough()

const reactionRecordSchema = z.object({
    reaction_ref: z.string(),
    reaction_entry_ref: z.string(),
    deposit_position: z.number().int(),
    equation: z.string(),
    family: z.string().nullable().optional(),
    /** The name TCKDB shows for `family`. */
    family_display_name: z.string().nullable().optional(),
    /** A family the depositor stated that is not one of TCKDB's; `family` is null then. */
    depositor_supplied: reactionEntryDepositorSuppliedSchema.nullable().optional(),
    /** The family to show: the declared one, or the ones TCKDB derived from the stored structures. */
    family_display: reactionFamilyDisplaySchema.nullable().optional(),
    review: recordReviewSchema,
    reactants: z.array(participantSchema),
    products: z.array(participantSchema),
    availability: availabilitySchema,
    family_derivation: reactionFamilyDerivationSchema.nullable().optional(),
}).passthrough()

const reviewStatusSummarySchema = z.object({
    approved: z.number().default(0),
    under_review: z.number().default(0),
    not_reviewed: z.number().default(0),
    deprecated: z.number().default(0),
    rejected: z.number().default(0),
    total: z.number().default(0),
}).passthrough()

const searchResponseSchema = z.object({
    review_summary: reviewStatusSummarySchema,
    records: z.array(reactionRecordSchema),
    pagination: paginationSchema,
    request: listRequestEchoSchema.optional(),
}).passthrough()

export type ReactionOverviewRecord = z.infer<typeof reactionRecordSchema>
export type ReactionOverviewParticipant = z.infer<typeof participantSchema>
export type ReactionOverview = z.infer<typeof searchResponseSchema> & {
    /** The statuses the default read left every entry out for, so the reaction was read back with them lifted. */
    revealed: HiddenStatus[]
}

export async function loadReactionOverview(
    reactionRef: string,
    signal?: AbortSignal,
    onRateLimited?: (retryAfterSeconds: number) => void,
): Promise<ReactionOverview> {
    // `reactionRef` may be a paged ref (`ref#offset:limit`, see `domain/paging.ts`); a plain ref is the first page.
    const { ref, request } = parsePagedRef(reactionRef)
    const answers: z.infer<typeof searchResponseSchema>[] = []
    const result = await readWithHiddenFallback(async (lift) => {
        const query = request ? pageQuery(request) : new URLSearchParams()
        query.set("reaction_ref", ref)
        for (const [name, value] of lift) query.set(name, value)
        const payload = await requestScientificJson(`/api/v1/scientific/reactions/search?${query}`, signal, onRateLimited)
        const response = parseScientificResponse(searchResponseSchema, payload, "reaction")
        answers.push(response)
        return { found: response.records.length > 0 ? response : null, hidden: response.request?.hidden_by_default }
    })
    // An empty answer is still an answer: the page shows its own not-found state for it.
    return result ? { ...result.found, revealed: result.revealed } : { ...answers[0], revealed: [] }
}
