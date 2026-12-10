import { z } from "zod"
import { publicStateLabel } from "../domain/participantFacets"
import { recordReviewSchema, entryFacetFields } from "./scientificSchemas"
import { loadEntryThermoPresence } from "./thermoApi"
import { depositWarningsEnvelopeShape, emptyDepositWarnings, mergeDepositWarnings, pickDepositWarnings, type DepositWarnings } from "./depositWarningsSchema"
import { parseScientificResponse, requestScientificJson } from "./scientificTransport"
import { listRequestEchoSchema, paginationSchema, referenceTierOf, withReferenceList, type ReferenceTierEcho } from "./listEnvelope"
import { licenseNoticesShape, mergeLicenseNotices, pickLicenseNotices, recordLicenseSchema, type LicenseNotices, type RecordLicense } from "./licenseSchema"
import { firstPageRequest, parsePagedRef, referencePageQuery } from "../domain/paging"

/**
 * `GET /scientific/networks/{ref}?include=states,channels,solves` --
 * `backend/app/api/routes/scientific/networks.py`, schema
 * `backend/app/schemas/reads/scientific_network.py`. This module covers
 * identity, evidence incl. the energy-coverage fact, reactions and review.
 *
 * `states`/`channels`/`solves` are the three include tokens this page
 * actually needs:
 * - `states` -- each state's `composition.participants[]` is how the
 *   energy-coverage fact below finds the network's unique participant
 *   species entries (there is no lighter "just the species list" include).
 * - `channels` -- `channels[].microreactions[]` is how the Reactions
 *   section is built (`reactions/search?network_ref=...` is NOT a legal
 *   filter on that endpoint).
 * - `solves` -- `solves[0].network_solve_ref`/`me_method`/
 *   `interpolation_model` feed the identity header and the follow-up
 *   `network-solves/{ref}` fetch for the solve's own state-energy/
 *   channel-barrier figures.
 *
 * This one endpoint cannot answer "how much species-level thermo coverage
 * does this network have" or "what does channel_N's microreaction actually
 * say as an equation" on its own -- those need per-species-entry
 * (`/species-entries/{ref}/thermo`) and per-reaction-entry
 * (`/reaction-entries/{ref}/full`) follow-up requests, composed here in
 * `loadNetworkEntry`.
 */

// ---------------------------------------------------------------------------
// Shared small shapes
// ---------------------------------------------------------------------------

const softwareReleaseSummarySchema = z.object({
    software_release_ref: z.string().optional(),
    software: z.string(),
    version: z.string().nullable().optional(),
}).passthrough()

const workflowToolReleaseSummarySchema = z.object({
    workflow_tool_release_ref: z.string().optional(),
    workflow_tool: z.string(),
    version: z.string().nullable().optional(),
}).passthrough()

const literatureSummarySchema = z.object({
    literature_ref: z.string().optional(),
    title: z.string().nullable().optional(),
    title_source: z.string().nullable().optional(),
    doi: z.string().nullable().optional(),
    isbn: z.string().nullable().optional(),
}).passthrough()

// ---------------------------------------------------------------------------
// network core + evidence
// ---------------------------------------------------------------------------

const networkCoreSchema = z.object({
    network_ref: z.string(),
    name: z.string().nullable().optional(),
    description: z.string().nullable().optional(),
    solve_temperature_min_k: z.number().nullable().optional(),
    solve_temperature_max_k: z.number().nullable().optional(),
    solve_pressure_min_bar: z.number().nullable().optional(),
    solve_pressure_max_bar: z.number().nullable().optional(),
    review: recordReviewSchema,
}).passthrough()

const evidenceSummarySchema = z.object({
    species_count: z.number(),
    reaction_count: z.number(),
    state_count: z.number(),
    channel_count: z.number(),
    solve_count: z.number(),
    kinetics_count: z.number(),
    source_calculation_count: z.number(),
    has_chebyshev: z.boolean(),
    has_plog: z.boolean(),
    has_point_kinetics: z.boolean(),
}).passthrough()

// ---------------------------------------------------------------------------
// states (include=states)
// ---------------------------------------------------------------------------

const stateParticipantSchema = z.object({
    species_entry_ref: z.string(),
    species_ref: z.string(),
    canonical_smiles: z.string(),
    species_entry_label: z.string().nullable().optional(),
    ...entryFacetFields,
    stoichiometry: z.number(),
}).passthrough()

const stateCompositionSchema = z.object({
    participants: z.array(stateParticipantSchema).default([]),
    participant_count_total: z.number().default(0),
    participants_truncated: z.boolean().default(false),
    // Rebuilt below from the participants. Never `network_state.label` (depositor free text).
    state_label: z.string().default(""),
}).passthrough().transform((composition) => ({
    ...composition,
    // The served `state_label` embeds each participant's `species_entry_label` (which joins in typed
    // parts), so it is always rebuilt from the participants' SMILES and stoichiometry.
    state_label: publicStateLabel(composition),
}))

const stateSchema = z.object({
    composition_hash: z.string(),
    kind: z.string(),
    label: z.string().nullable().optional(),
    participant_count: z.number(),
    composition: stateCompositionSchema,
}).passthrough()

// ---------------------------------------------------------------------------
// channels (include=channels)
// ---------------------------------------------------------------------------

const microreactionSchema = z.object({
    reaction_entry_ref: z.string(),
    transition_state_entry_ref: z.string().nullable().optional(),
    path_kind: z.string(),
}).passthrough()

const channelSchema = z.object({
    channel_key: z.string().nullable().optional(),
    kind: z.string(),
    mechanism: z.string(),
    source_state_composition_hash: z.string(),
    sink_state_composition_hash: z.string(),
    has_kinetics: z.boolean(),
    microreactions: z.array(microreactionSchema).default([]),
}).passthrough()

// ---------------------------------------------------------------------------
// solves (include=solves)
// ---------------------------------------------------------------------------

const solveSummarySchema = z.object({
    network_solve_ref: z.string(),
    kind: z.string(),
    me_method: z.string().nullable().optional(),
    interpolation_model: z.string().nullable().optional(),
    tmin_k: z.number().nullable().optional(),
    tmax_k: z.number().nullable().optional(),
    pmin_bar: z.number().nullable().optional(),
    pmax_bar: z.number().nullable().optional(),
    review: recordReviewSchema,
}).passthrough()

// ---------------------------------------------------------------------------
// network detail envelope
// ---------------------------------------------------------------------------

const reviewStatusSummarySchema = z.object({
    approved: z.number().default(0),
    under_review: z.number().default(0),
    not_reviewed: z.number().default(0),
    deprecated: z.number().default(0),
    rejected: z.number().default(0),
    total: z.number().default(0),
}).passthrough()

const networkDetailResponseSchema = z.object({
    ...depositWarningsEnvelopeShape,
    ...licenseNoticesShape,
    request: listRequestEchoSchema.optional(),
    review_summary: reviewStatusSummarySchema,
    record: z.object({
        network: networkCoreSchema,
        software_release: softwareReleaseSummarySchema.nullable().optional(),
        workflow_tool_release: workflowToolReleaseSummarySchema.nullable().optional(),
        literature: literatureSummarySchema.nullable().optional(),
        evidence_summary: evidenceSummarySchema,
        states: z.array(stateSchema).nullable().optional(),
        channels: z.array(channelSchema).nullable().optional(),
        solves: z.array(solveSummarySchema).nullable().optional(),
    }).passthrough(),
}).passthrough()

// ---------------------------------------------------------------------------
// network-solve detail envelope (state_energies / channel_barriers)
// ---------------------------------------------------------------------------

const stateEnergySchema = z.object({
    state_composition_hash: z.string(),
    energy_kj_mol: z.number(),
    energy_zero_convention: z.string(),
    correction_convention: z.string(),
    convention_note: z.string().nullable().optional(),
    source_calculation_ref: z.string().nullable().optional(),
}).passthrough()

const channelBarrierSchema = z.object({
    channel_key: z.string(),
    reaction_entry_ref: z.string(),
    transition_state_entry_ref: z.string(),
    forward_barrier_kj_mol: z.number(),
    reverse_barrier_kj_mol: z.number(),
    energy_zero_convention: z.string(),
    correction_convention: z.string(),
    convention_note: z.string().nullable().optional(),
    source_calculation_ref: z.string().nullable().optional(),
}).passthrough()

const solveDetailResponseSchema = z.object({
    ...depositWarningsEnvelopeShape,
    ...licenseNoticesShape,
    record: z.object({
        network_solve: z.object({ network_solve_ref: z.string(), license: recordLicenseSchema.nullish() }).passthrough(),
        state_energies: z.array(stateEnergySchema).nullable().optional(),
        channel_barriers: z.array(channelBarrierSchema).nullable().optional(),
    }).passthrough(),
}).passthrough()

// ---------------------------------------------------------------------------
// reaction-entry equation lookup (no include tokens -- see module docstring)
// ---------------------------------------------------------------------------

const reactionEntryLiteSchema = z.object({
    record: z.unknown().optional(),
    reaction_entry: z.object({
        reaction_entry_ref: z.string(),
        equation: z.string(),
        review: recordReviewSchema,
    }).passthrough(),
}).passthrough()

export type ReactionEntryLite = { reaction_entry_ref: string; equation: string; review: { status: string } }

async function fetchReactionEntryLite(ref: string, signal?: AbortSignal): Promise<ReactionEntryLite> {
    const endpoint = `/api/v1/scientific/reaction-entries/${encodeURIComponent(ref)}/full`
    const payload = await requestScientificJson(endpoint, signal)
    const parsed = parseScientificResponse(reactionEntryLiteSchema, payload, "reaction entry")
    return parsed.reaction_entry
}

// ---------------------------------------------------------------------------
// Public types
// ---------------------------------------------------------------------------

export type NetworkState = z.infer<typeof stateSchema>
export type NetworkChannel = z.infer<typeof channelSchema>
export type NetworkSolveSummary = z.infer<typeof solveSummarySchema>
export type NetworkStateEnergy = z.infer<typeof stateEnergySchema>
export type NetworkChannelBarrier = z.infer<typeof channelBarrierSchema>

export type NetworkFullRecord = {
    /** How many reference-tier solves the read left out, or `null` when it made no statement. */
    referenceTier: ReferenceTierEcho | null
    /** The network read's deposit warnings merged with the solve read's; empty when the solve is absent or unavailable. */
    depositWarnings: DepositWarnings
    network: z.infer<typeof networkCoreSchema>
    review_summary: z.infer<typeof reviewStatusSummarySchema>
    software_release: z.infer<typeof softwareReleaseSummarySchema> | null
    workflow_tool_release: z.infer<typeof workflowToolReleaseSummarySchema> | null
    literature: z.infer<typeof literatureSummarySchema> | null
    evidence_summary: z.infer<typeof evidenceSummarySchema>
    states: NetworkState[]
    channels: NetworkChannel[]
    solves: NetworkSolveSummary[]
    /** Every unique participant species entry ref across all states. */
    speciesEntryRefs: string[]
    /** `species_entry_ref` -> whether at least one thermo record was found for it. */
    speciesThermoPresence: Record<string, boolean>
    /** `reaction_entry_ref` -> the equation/review this network's channels reference. */
    reactionEntries: Record<string, ReactionEntryLite>
    /** `null` when this network has no deposited solve to fetch. */
    stateEnergies: NetworkStateEnergy[] | null
    channelBarriers: NetworkChannelBarrier[] | null
    /**
     * True when a solve exists but its energies could not be read. Distinct
     * from `stateEnergies === null`, which means no solve was deposited at
     * all. The page must not let the two collapse: rendering an unreadable
     * solve as an empty one silently understates the archive.
     */
    solveEnergiesUnavailable: boolean
    /** The licence block of the solve the energies came from; `null` when there is no solve, it is unreadable or it states none. */
    solveLicense: RecordLicense | null
    /** Notice text by key, from the network read and the solve read. */
    licenseNotices: LicenseNotices
}

type SolveFetch =
    | { status: "absent" }
    | { status: "unavailable" }
    | { status: "ok"; detail: z.infer<typeof solveDetailResponseSchema> }

const NETWORK_INCLUDE = ["states", "channels", "solves"]

/**
 * Composes everything `NetworkEntryPage`'s sections need into one
 * `useScientificRecord`-shaped load: the network detail itself, the first
 * solve's own state-energy/channel-barrier figures (if a solve exists), a
 * thermo-presence check for every unique participant species entry (the
 * energy-coverage fact's species half), and the equation/review for every
 * unique reaction entry a channel's microreaction names (the Reactions
 * section). A failure in the network detail, the thermo presence checks, or
 * the reaction-entry lookups fails the whole load -- there is no backend
 * surface that joins them, and each one feeds a *counted* claim ("2 of 9
 * participants carry thermo", "6 of 21 channels carry a reaction"), so a
 * partial success would render a number that is quietly wrong. One honest
 * "unavailable" state beats a false count (`RecordStatus`'s own contract).
 *
 * The solve detail is the deliberate exception. It is supplementary: it
 * feeds one optional disclosure, and the page already renders correctly
 * without it (a network with no deposited solve). Letting it fail the whole
 * load meant a single malformed barrier row blanked the identity header,
 * the reactions table and the review section -- all of which came from a
 * different, well-formed request. So it degrades instead, and reports
 * `solveEnergiesUnavailable` so the page can say the energies were
 * unreadable rather than render as though none exist.
 */
export async function loadNetworkEntry(
    ref: string,
    signal?: AbortSignal,
    onRateLimited?: (retryAfterSeconds: number) => void,
): Promise<NetworkFullRecord> {
    const query = new URLSearchParams()
    for (const token of NETWORK_INCLUDE) query.append("include", token)
    const detailPayload = await requestScientificJson(
        `/api/v1/scientific/networks/${encodeURIComponent(ref)}?${query}`,
        signal,
        onRateLimited,
    )
    const detail = parseScientificResponse(networkDetailResponseSchema, detailPayload, "network")
    const { record } = detail

    const states = record.states ?? []
    const channels = record.channels ?? []
    const solves = record.solves ?? []

    const speciesEntryRefs = Array.from(new Set(
        states.flatMap((state) => state.composition.participants.map((p) => p.species_entry_ref)),
    ))
    const reactionEntryRefs = Array.from(new Set(
        channels.flatMap((channel) => channel.microreactions.map((m) => m.reaction_entry_ref)),
    ))

    const [thermoResults, reactionResults, solveDetail] = await Promise.all([
        Promise.all(speciesEntryRefs.map(async (entryRef) => {
            const thermo = await loadEntryThermoPresence(entryRef, signal)
            return [entryRef, thermo.records.length > 0] as const
        })),
        Promise.all(reactionEntryRefs.map(async (entryRef) => {
            const entry = await fetchReactionEntryLite(entryRef, signal)
            return [entryRef, entry] as const
        })),
        solves[0]
            ? (async (): Promise<SolveFetch> => {
                const solveQuery = new URLSearchParams()
                solveQuery.append("include", "state_energies")
                solveQuery.append("include", "channel_barriers")
                try {
                    const payload = await requestScientificJson(
                        `/api/v1/scientific/network-solves/${encodeURIComponent(solves[0].network_solve_ref)}?${solveQuery}`,
                        signal,
                    )
                    return { status: "ok", detail: parseScientificResponse(solveDetailResponseSchema, payload, "network solve") }
                } catch (error) {
                    // An abort means the component unmounted or the ref
                    // changed. That is not an archive failure and must
                    // propagate, or a cancelled request would render as
                    // unreadable data.
                    if (signal?.aborted) throw error
                    if (error instanceof DOMException && error.name === "AbortError") throw error
                    return { status: "unavailable" }
                }
            })()
            : Promise.resolve<SolveFetch>({ status: "absent" }),
    ])

    return {
        referenceTier: referenceTierOf(detail),
        depositWarnings: mergeDepositWarnings(
            pickDepositWarnings(detail),
            solveDetail.status === "ok" ? pickDepositWarnings(solveDetail.detail) : emptyDepositWarnings(),
        ),
        network: record.network,
        review_summary: detail.review_summary,
        software_release: record.software_release ?? null,
        workflow_tool_release: record.workflow_tool_release ?? null,
        literature: record.literature ?? null,
        evidence_summary: record.evidence_summary,
        states,
        channels,
        solves,
        speciesEntryRefs,
        speciesThermoPresence: Object.fromEntries(thermoResults),
        reactionEntries: Object.fromEntries(reactionResults),
        stateEnergies: solveDetail.status === "ok" ? (solveDetail.detail.record.state_energies ?? null) : null,
        channelBarriers: solveDetail.status === "ok" ? (solveDetail.detail.record.channel_barriers ?? null) : null,
        solveEnergiesUnavailable: solveDetail.status === "unavailable",
        solveLicense: solveDetail.status === "ok" ? (solveDetail.detail.record.network_solve.license ?? null) : null,
        licenseNotices: mergeLicenseNotices(pickLicenseNotices(detail), solveDetail.status === "ok" ? pickLicenseNotices(solveDetail.detail) : null),
    }
}

export type NetworkTopology = { states: NetworkState[]; channels: NetworkChannel[] }

/** States and channels only, for a small map beside another record; none of the follow-up reads `loadNetworkEntry` makes. */
export async function loadNetworkTopology(ref: string, signal?: AbortSignal): Promise<NetworkTopology> {
    const query = new URLSearchParams()
    query.append("include", "states")
    query.append("include", "channels")
    const payload = await requestScientificJson(`/api/v1/scientific/networks/${encodeURIComponent(ref)}?${query}`, signal)
    const { record } = parseScientificResponse(networkDetailResponseSchema, payload, "network")
    return { states: record.states ?? [], channels: record.channels ?? [] }
}

// ---------------------------------------------------------------------------
// Reference-tier solves and fits: the composed read above counts reference solves only, so the two lists are read from
// the search routes. A reference fit takes its tier from its solve.
// ---------------------------------------------------------------------------

const searchBaseSchema = z.object({
    ...licenseNoticesShape,
    pagination: paginationSchema,
    request: listRequestEchoSchema.optional(),
}).passthrough()

const referenceSolveSchema = z.object({
    network_solve: z.object({
        network_solve_ref: z.string(),
        license: recordLicenseSchema.nullish(),
        kind: z.string(),
        me_method: z.string().nullish(),
        interpolation_model: z.string().nullish(),
        tmin_k: z.number().nullish(),
        tmax_k: z.number().nullish(),
        pmin_bar: z.number().nullish(),
        pmax_bar: z.number().nullish(),
    }).passthrough(),
    evidence_summary: z.object({ kinetics_count: z.number().optional() }).passthrough().optional(),
}).passthrough()

const referenceFitSchema = z.object({
    network_kinetics: z.object({
        network_kinetics_ref: z.string(),
        license: recordLicenseSchema.nullish(),
        model_kind: z.string(),
        tmin_k: z.number().nullish(),
        tmax_k: z.number().nullish(),
        pmin_bar: z.number().nullish(),
        pmax_bar: z.number().nullish(),
        chebyshev_shape: z.string().nullish(),
    }).passthrough(),
    network_solve: z.object({ network_solve_ref: z.string() }).passthrough(),
}).passthrough()

const referenceSolvesSchema = withReferenceList(searchBaseSchema, referenceSolveSchema)
const referenceFitsSchema = withReferenceList(searchBaseSchema, referenceFitSchema)

export type NetworkReferenceSolvesResponse = z.infer<typeof referenceSolvesSchema>
export type NetworkReferenceSolve = NonNullable<NetworkReferenceSolvesResponse["reference_records"]>[number]
export type NetworkReferenceFitsResponse = z.infer<typeof referenceFitsSchema>
export type NetworkReferenceFit = NonNullable<NetworkReferenceFitsResponse["reference_records"]>[number]

const searchPath = (route: string, networkRef: string, query: URLSearchParams) => {
    query.set("network_ref", networkRef)
    return `/api/v1/scientific/${route}/search?${query}`
}

/** One window of the network's reference-tier solves. `ref` may be a paged ref naming the reference window. */
export async function loadNetworkSolvesReference(
    ref: string, signal?: AbortSignal, onRateLimited?: (retryAfterSeconds: number) => void,
): Promise<NetworkReferenceSolvesResponse> {
    const { ref: networkRef, request } = parsePagedRef(ref)
    const payload = await requestScientificJson(searchPath("network-solves", networkRef, referencePageQuery(request ?? firstPageRequest())), signal, onRateLimited)
    return parseScientificResponse(referenceSolvesSchema, payload, "network solves")
}

/** One window of the network's reference-tier fits. `ref` may be a paged ref naming the reference window. */
export async function loadNetworkFitsReference(
    ref: string, signal?: AbortSignal, onRateLimited?: (retryAfterSeconds: number) => void,
): Promise<NetworkReferenceFitsResponse> {
    const { ref: networkRef, request } = parsePagedRef(ref)
    const payload = await requestScientificJson(searchPath("network-kinetics", networkRef, referencePageQuery(request ?? firstPageRequest())), signal, onRateLimited)
    return parseScientificResponse(referenceFitsSchema, payload, "network fits")
}

/** How many reference-tier fits the network has, from the smallest fits read; `null` when the read makes no statement. */
export async function loadNetworkFitsReferenceCount(
    networkRef: string, signal?: AbortSignal, onRateLimited?: (retryAfterSeconds: number) => void,
): Promise<ReferenceTierEcho | null> {
    const payload = await requestScientificJson(searchPath("network-kinetics", networkRef, new URLSearchParams({ limit: "1" })), signal, onRateLimited)
    return referenceTierOf(parseScientificResponse(searchBaseSchema, payload, "network fits"))
}
