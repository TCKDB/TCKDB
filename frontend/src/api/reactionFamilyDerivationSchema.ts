import { z } from "zod"

/** Who defines a family: the RMG database, or TCKDB. */
export const familyOriginSchema = z.enum(["rmg", "tckdb"]).nullable().optional()

/** One family the server derived for a reaction entry, with how it was found. */
const derivedFamilySchema = z.object({
    family: z.string(),
    /** The name TCKDB shows for `family`. */
    display_name: z.string(),
    origin: familyOriginSchema,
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
    inconclusive_families: z.array(z.object({ family: z.string(), display_name: z.string(), reason: z.string() }).passthrough()).default([]),
    declared_family_check: z.enum([
        "fits", "not_derived", "not_checked", "inconclusive", "no_declared_family", "declared_outside_vocabulary", "structures_unavailable",
    ]),
    warnings: z.array(z.object({ code: z.string(), message: z.string() }).passthrough()).default([]),
}).passthrough()

export type ReactionFamilyDerivation = z.infer<typeof reactionFamilyDerivationSchema>

const familyNameSchema = z.object({ family: z.string(), display_name: z.string(), origin: familyOriginSchema }).passthrough()

/**
 * Which family a row shows, and where it comes from: the depositor's (`declared`), the ones the server derived when the
 * depositor stated none (`derived`, all of them when several fit), or none (`none`, with `reason`).
 */
export const reactionFamilyDisplaySchema = z.object({
    source: z.enum(["declared", "derived", "none"]),
    families: z.array(familyNameSchema).default([]),
    reason: z.enum(["no_family_fits", "structures_missing", "structures_unreadable", "not_derived_yet"]).nullable().optional(),
    /** How many families the derivation applied; set with `no_family_fits`. */
    checked_family_count: z.number().nullable().optional(),
    /** Families whose check could not be completed and found nothing: not ruled out. Beside a derived TCKDB family, the RMG ones. */
    inconclusive_families: z.array(familyNameSchema).default([]),
    stored_copy: z.enum(["current", "missing", "stale"]).nullable().optional(),
}).passthrough()

export type ReactionFamilyDisplayData = z.infer<typeof reactionFamilyDisplaySchema>

/** What a `family` filter searched, and how many entries it could not consider. */
export const familyFilterReportSchema = z.object({
    family: z.string(),
    display_name: z.string(),
    origin: familyOriginSchema,
    matched_declared: z.number(),
    matched_derived: z.number(),
    not_considered_missing: z.number(),
    not_considered_stale: z.number(),
}).passthrough()

export type FamilyFilterReport = z.infer<typeof familyFilterReportSchema>

/** How a row came to match a `family` filter. */
export const familyMatchSchema = z.enum(["declared", "derived"])
