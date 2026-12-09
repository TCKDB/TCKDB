import { z } from "zod"

// ---------------------------------------------------------------------------
// The parts of a scientific list response every paged list shares: the
// `pagination` window and the two statements the `request` echo makes about
// the list (`sort`, the display order it was served in, and
// `hidden_by_default`, how many records the default visibility left out).
// Both echo fields are optional here on purpose: an older response, or a
// route that makes no statement, parses as "no statement", never as a default
// that would read as a claim.
// ---------------------------------------------------------------------------

export const paginationSchema = z.object({
    offset: z.number(),
    limit: z.number(),
    returned: z.number(),
    total: z.number(),
}).passthrough()

const orderKeySchema = z.object({
    key: z.string(),
    direction: z.string(),
    meaning: z.string(),
}).passthrough()

/** `OrderEcho` (`backend/app/schemas/reads/scientific_common.py`): the display order a list was served in. */
export const orderEchoSchema = z.object({
    keys: z.array(orderKeySchema),
    statement: z.string().nullish(),
    requested_by: z.string().nullish(),
}).passthrough()

/** `HiddenByDefault`: how many records the default visibility hid, per excluded status. */
export const hiddenByDefaultSchema = z.object({
    counts: z.record(z.string(), z.number()),
    include_with: z.record(z.string(), z.string()).nullish(),
    counted: z.string().nullish(),
}).passthrough()

/** `ReferenceTierEcho`: how many matched records (or, on a species or reaction list, entries) the reference-tier wall left out. */
export const referenceTierEchoSchema = z.object({
    not_shown: z.number(),
    include_with: z.string().nullish(),
    counted: z.enum(["records", "entries"]).default("records"),
}).passthrough()

/** `WithoutDataEcho`: how many species entries holding no data the default browse left out. */
export const withoutDataEchoSchema = z.object({
    not_shown: z.number(),
    include_with: z.string().nullish(),
    counted: z.literal("entries").default("entries"),
}).passthrough()

export const listRequestEchoSchema = z.object({
    sort: orderEchoSchema.nullish(),
    hidden_by_default: hiddenByDefaultSchema.nullish(),
    reference_tier: referenceTierEchoSchema.nullish(),
    without_data: withoutDataEchoSchema.nullish(),
}).passthrough()

export type Pagination = z.infer<typeof paginationSchema>
export type OrderEcho = z.infer<typeof orderEchoSchema>
export type HiddenByDefault = z.infer<typeof hiddenByDefaultSchema>
export type ListRequestEcho = z.infer<typeof listRequestEchoSchema>
export type ReferenceTierEcho = z.infer<typeof referenceTierEchoSchema>
export type WithoutDataEcho = z.infer<typeof withoutDataEchoSchema>

/** What a paged list carries beyond its records, in the shape `ListPager` reads. */
export type ListMeta = {
    pagination: Pagination
    sort: OrderEcho | null
    hiddenByDefault: HiddenByDefault | null
}

export function listMetaOf(response: { pagination: Pagination; request?: ListRequestEcho | null }): ListMeta {
    return {
        pagination: response.pagination,
        sort: response.request?.sort ?? null,
        hiddenByDefault: response.request?.hidden_by_default ?? null,
    }
}

// ---------------------------------------------------------------------------
// The reference tier: records whose evidence basis is not calculations with
// output files. They are never in `records`; with `include_reference=true` a
// list adds them under `reference_records` (or `reference_entries`), paged on
// their own `reference_pagination`. The keys are absent unless asked for.
// ---------------------------------------------------------------------------

export const referencePaginationSchema = paginationSchema.extend({
    mode: z.string().optional(),
    next_cursor: z.string().nullish(),
})

/** What each reference item carries beside the route's own record fields. The tokens are strings so a new one does not fail the section. */
const referenceItemFacts = {
    tier: z.literal("reference"),
    reported_as: z.string(),
    evidence_basis: z.string(),
}

export type ReferenceFacts = { tier: "reference"; reported_as: string; evidence_basis: string }

/** `listSchema` plus `reference_records` (each item `itemSchema` plus the facts) and `reference_pagination`. */
export function withReferenceList<S extends z.ZodRawShape, I extends z.ZodRawShape, C extends z.core.$ZodObjectConfig, D extends z.core.$ZodObjectConfig>(
    listSchema: z.ZodObject<S, C>, itemSchema: z.ZodObject<I, D>,
) {
    return listSchema.extend({
        reference_records: z.array(itemSchema.extend(referenceItemFacts)).optional(),
        reference_pagination: referencePaginationSchema.optional(),
    })
}

/** `listSchema` plus `reference_entries` (species or reaction rows marked `tier: "reference"`) and `reference_pagination`. */
export function withReferenceEntries<S extends z.ZodRawShape, I extends z.ZodRawShape, C extends z.core.$ZodObjectConfig, D extends z.core.$ZodObjectConfig>(
    listSchema: z.ZodObject<S, C>, itemSchema: z.ZodObject<I, D>,
) {
    return listSchema.extend({
        reference_entries: z.array(itemSchema.extend({ tier: z.literal("reference") })).optional(),
        reference_pagination: referencePaginationSchema.optional(),
    })
}

/** The reference-tier count a response echoes, or `null` when it makes no statement (absent or null, never a default). */
export function referenceTierOf(response: { request?: ListRequestEcho | null }): ReferenceTierEcho | null {
    return response.request?.reference_tier ?? null
}

/** The count of entries with no data a species browse left out, or `null` when it makes no statement. */
export function withoutDataOf(response: { request?: ListRequestEcho | null }): WithoutDataEcho | null {
    return response.request?.without_data ?? null
}

/** Whether the read left out any reference-tier records: an empty scientific list then does not mean nothing was deposited. */
export function hasReferenceNotShown(response: { request?: ListRequestEcho | null }): boolean {
    return (referenceTierOf(response)?.not_shown ?? 0) > 0
}

/** The window of the reference list, in the shape `ListPager` reads, or `null` when the response carries none. */
export function referenceListMetaOf(response: { reference_pagination?: Pagination | null }): ListMeta | null {
    if (!response.reference_pagination) return null
    return { pagination: response.reference_pagination, sort: null, hiddenByDefault: null }
}

/** Fixed wording for what a reference item was reported as; an unknown token is shown as its own words, never as depositor text. */
export const REPORTED_AS_LABELS: Record<string, string> = {
    computed: "computed",
    experimental: "experimental",
    estimated: "estimated",
    reported: "transcribed from a publication",
}

/** Fixed wording for how far calculations back a reference item. */
export const EVIDENCE_BASIS_LABELS: Record<string, string> = {
    none: "no calculations cited",
    partial_calculations: "some calculations cited",
    calculations: "calculations cited, output files missing",
    calculations_with_outputs: "calculations with output files",
}

const words = (token: string) => token.replaceAll("_", " ")

export const reportedAsLabel = (token: string): string => REPORTED_AS_LABELS[token] ?? words(token)
export const evidenceBasisLabel = (token: string): string => EVIDENCE_BASIS_LABELS[token] ?? words(token)
