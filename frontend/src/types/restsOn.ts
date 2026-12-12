import { z } from "zod"

/**
 * What a product record rests on: `RestsOn` in `backend/app/schemas/reads/scientific_common.py`.
 *
 * Counts only, by review status. A `rejected` or `deprecated` count is null under the curated profile, so
 * `withheld` is then the only count of them. `withdrawn_roots` names the sources that withdraw the record; it is
 * empty when nothing is withdrawn and when the server does not name them, and absent on a server that predates it.
 * `kind` and `status` stay plain strings so an unfamiliar one is shown as words, not dropped.
 */
const countsSchema = z.object({
    approved: z.number().int().default(0),
    under_review: z.number().int().default(0),
    not_reviewed: z.number().int().default(0),
    rejected: z.number().int().nullable().default(0),
    deprecated: z.number().int().nullable().default(0),
    withheld: z.number().int().default(0),
})

export const withdrawnRootSchema = z.object({
    ref: z.string(),
    kind: z.string(),
    status: z.string(),
    /** True when the root is the record's own source; false when it is further down the chain; absent when not said. */
    direct: z.boolean().optional(),
})
export type WithdrawnRoot = z.infer<typeof withdrawnRootSchema>

export const restsOnSchema = z.object({
    required: countsSchema,
    identities: countsSchema,
    not_approved_required: z.number().int(),
    sources_withdrawn: z.boolean(),
    withdrawn_roots: z.array(withdrawnRootSchema).default([]),
})
export type RestsOn = z.infer<typeof restsOnSchema>
