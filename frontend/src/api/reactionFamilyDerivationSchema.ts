import { z } from "zod"

/** One family the server derived for a reaction entry, with how it was found. */
const derivedFamilySchema = z.object({
    family: z.string(),
    route: z.enum(["atom_map", "product_match"]),
    direction: z.enum(["as_written", "reverse"]),
    transition_state_entry_ref: z.string().nullable().optional(),
    evidence: z.string().nullable().optional(),
}).passthrough()

/** The server's reading of which reaction families an entry fits, beside the family the depositor declared. */
export const reactionFamilyDerivationSchema = z.object({
    status: z.enum(["derived", "structures_missing", "structures_unreadable"]),
    reason: z.string().nullable().optional(),
    method_version: z.string(),
    matches: z.array(derivedFamilySchema).default([]),
    checked_families: z.array(z.string()).default([]),
    inconclusive_families: z.array(z.object({ family: z.string(), reason: z.string() }).passthrough()).default([]),
    declared_family_check: z.enum([
        "fits", "not_derived", "not_checked", "inconclusive", "no_declared_family", "declared_outside_vocabulary", "structures_unavailable",
    ]),
    warnings: z.array(z.object({ code: z.string(), message: z.string() }).passthrough()).default([]),
}).passthrough()

export type ReactionFamilyDerivation = z.infer<typeof reactionFamilyDerivationSchema>
