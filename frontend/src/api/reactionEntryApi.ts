import { z } from "zod"
import { levelOfTheorySchema, productLevelsSchema, recordReviewSchema, entryFacetFields, reactionEntryDepositorSuppliedSchema } from "./scientificSchemas"
import { parseScientificResponse, requestScientificJson, ScientificApiError } from "./scientificTransport"
import { assessmentsSchema, trustFragmentSchema } from "./trustSchema"
import { reactionFamilyDerivationSchema, reactionFamilyDisplaySchema } from "./reactionFamilyDerivationSchema"
import { licenseNoticesShape, recordLicenseSchema } from "./licenseSchema"

/**
 * `GET /scientific/reaction-entries/{ref}/full` --
 * `backend/app/api/routes/scientific/provenance.py`, schema
 * `backend/app/schemas/reads/scientific_provenance.py`. The schema tolerates
 * additive fields being absent.
 *
 * Requests `include=species,kinetics,transition_states,calculations,networks`
 * in ONE round trip -- every section this page renders, matching
 * `transitionStateEntryApi.ts`'s own eager-fetch precedent. `networks` is an
 * additive include token: an API that predates it either 422s on the unknown
 * token or simply omits the key from its
 * response depending on how strictly it validates `include` -- either way
 * `networks` comes back `undefined` here, and `loadReactionEntryNetworks`
 * below is the documented one-request fallback
 * (`networks/search?reaction_entry_ref=...&include=reactions`) the page
 * falls back to when that happens. `formula`/`stoichiometry` on each
 * participant and `levels` on each kinetics record are likewise additive
 * fields, marked optional here so an API that predates them
 * still parses -- see `domain/reactionEquation.ts` and
 * `domain/productLevels.ts`'s `resolveProductLevels` for the client-side
 * fallbacks each absence triggers.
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

// `ScientificLevelsSummary` -- geometry/frequency/energy levels of theory
// plus `energy_source`, and `notation`, the `*_source`
// fields, `composite_energy_verification` and `legacy_composite_shape`:
// the SAME shape `productLevelsSchema` (`scientificSchemas.ts`) models for
// statmech/thermo records, so this reuses that schema rather than a
// duplicate that would drift from it.
const levelsSummarySchema = productLevelsSchema

// ---------------------------------------------------------------------------
// reaction_entry header
// ---------------------------------------------------------------------------

const atomMapBadgeSchema = z.object({
    transition_state_entry_ref: z.string(),
    source: z.string(),
    equivalent_map_count: z.number().nullable().optional(),
    reactant_atoms_mapped: z.number(),
    product_atoms_mapped: z.number(),
    note: z.string().nullable().optional(),
}).passthrough()

const reactionEntrySummarySchema = z.object({
    reaction_entry_ref: z.string(),
    deposit_position: z.number().int(),
    reaction_ref: z.string(),
    equation: z.string(),
    family: z.string().nullable().optional(),
    /** The name TCKDB shows for `family`. */
    family_display_name: z.string().nullable().optional(),
    /** A family the depositor stated that is not one of TCKDB's; `family` is null then. */
    depositor_supplied: reactionEntryDepositorSuppliedSchema.nullable().optional(),
    /** The family to show: the declared one, or the ones TCKDB derived from the stored structures. */
    family_display: reactionFamilyDisplaySchema.nullable().optional(),
    review: recordReviewSchema,
    atom_maps: z.array(atomMapBadgeSchema).default([]),
    /** The families the server derives from the structures, beside the declared `family`. */
    family_derivation: reactionFamilyDerivationSchema.nullable().optional(),
}).passthrough()

// ---------------------------------------------------------------------------
// species
// ---------------------------------------------------------------------------

// `formula`/`stoichiometry` -- §3A, additive. `stoichiometry` defaults to
// `1` when the wire omits it entirely (a pre-deployment API): one displayed
// occurrence is the honest reading of "this deposit does not yet say a
// coefficient", never a fabricated guess at a real one.
const speciesParticipantSchema = z.object({
    species_entry_ref: z.string(),
    species_entry_label: z.string().nullable().optional(),
    ...entryFacetFields,
    smiles: z.string(),
    formula: z.string().nullable().optional(),
    stoichiometry: z.number().optional().default(1),
    participant_index: z.number(),
    review: recordReviewSchema,
}).passthrough()

const speciesSectionSchema = z.object({
    reactants: z.array(speciesParticipantSchema),
    products: z.array(speciesParticipantSchema),
}).passthrough()

// ---------------------------------------------------------------------------
// kinetics
// ---------------------------------------------------------------------------

const arrheniusParametersSchema = z.object({
    A: z.number().nullable().optional(),
    A_units: z.string().nullable().optional(),
    n: z.number().nullable().optional(),
    Ea_kj_mol: z.number().nullable().optional(),
    // Reference temperature: k = A (T/T0)^n exp(-Ea/RT). Absent on a server
    // that predates the field, which means 1 K (the plain A T^n form).
    T0_k: z.number().optional(),
}).passthrough()

const multiArrheniusTermSchema = z.object({
    entry_index: z.number(),
    A: z.number(),
    A_units: z.string().nullable().optional(),
    n: z.number().nullable().optional(),
    Ea_kj_mol: z.number().nullable().optional(),
}).passthrough()

const kineticsUncertaintySchema = z.object({
    A_uncertainty: z.number().nullable().optional(),
    A_uncertainty_kind: z.string().nullable().optional(),
    n_uncertainty: z.number().nullable().optional(),
    Ea_uncertainty_kj_mol: z.number().nullable().optional(),
}).passthrough()

const temperatureCoverageSchema = z.object({
    record_min_k: z.number().nullable().optional(),
    record_max_k: z.number().nullable().optional(),
}).passthrough()

const evidenceCompletenessSchema = z.object({
    score: z.number(),
    max: z.number(),
    checklist: z.record(z.string(), z.boolean()),
}).passthrough()

const kineticsProvenanceSchema = z.object({
    transition_state_entry_ref: z.string().nullable().optional(),
    ts_opt_calculation_ref: z.string().nullable().optional(),
    ts_freq_calculation_ref: z.string().nullable().optional(),
    ts_sp_calculation_ref: z.string().nullable().optional(),
    primary_level_of_theory: levelOfTheorySchema.nullable().optional(),
    primary_software: softwareReleaseSummarySchema.nullable().optional(),
    literature: literatureSummarySchema.nullable().optional(),
    software_release: softwareReleaseSummarySchema.nullable().optional(),
    workflow_tool_release: workflowToolReleaseSummarySchema.nullable().optional(),
    network_kinetics_ref: z.string().nullable().optional(),
}).passthrough()

const rateOrientationSpeciesSchema = z.object({
    species_entry_ref: z.string(),
    stoichiometry: z.number(),
}).passthrough()

// What the rate consumes and produces. Both sides are null when the record states no direction.
const rateOrientationSchema = z.object({
    consumes: z.array(rateOrientationSpeciesSchema).nullable().optional(),
    produces: z.array(rateOrientationSpeciesSchema).nullable().optional(),
    basis: z.string(),
    reaction_entry_ref: z.string().nullable().optional(),
}).passthrough()

// How a rate with no saddle point was obtained (`barrierless` of the kinetics read). Every code stays a plain string so a
// code this client has not met still parses; `domain/kineticsWords.ts` words the ones it knows.
const barrierlessPathPointSchema = z.object({
    ordinal: z.number(),
    coordinate_angstrom: z.number(),
    // Absent on a response from before the read named each point's calculation.
    calculation_ref: z.string().nullable().optional(),
}).passthrough()

export const barrierlessSchema = z.object({
    method: z.string(),
    potential_basis: z.string().optional(),
    sampling_level_of_theory: levelOfTheorySchema.nullable().optional(),
    correction_level_of_theory: levelOfTheorySchema.nullable().optional(),
    correction_none: z.boolean().nullable().optional(),
    dynamical_correction_factor: z.number().nullable().optional(),
    fragment_symmetry_numbers: z.array(z.number()).nullable().optional(),
    facets_sampled: z.number().nullable().optional(),
    facets_total: z.number().nullable().optional(),
    potential_prefactor_au: z.number().nullable().optional(),
    potential_exponent: z.number().nullable().optional(),
    tst_level: z.string().nullable().optional(),
    prefactor_source: z.string().nullable().optional(),
    path_coordinate_atom_indices: z.array(z.number()).nullable().optional(),
    path_points: z.array(barrierlessPathPointSchema).optional().default([]),
    capture_model: z.string().nullable().optional(),
    polarizability_angstrom3: z.number().nullable().optional(),
    dipole_debye: z.number().nullable().optional(),
    high_pressure_kinetics_ref: z.string().nullable().optional(),
    files: z.array(z.unknown()).optional().default([]),
}).passthrough()

export type BarrierlessTreatment = z.infer<typeof barrierlessSchema>

export const kineticsRecordSchema = z.object({
    kinetics_ref: z.string(),
    license: recordLicenseSchema.nullish(),
    scientific_origin: z.string(),
    model_kind: z.string(),
    // Relative to the reaction entry as written; `rate_orientation` names the species.
    direction: z.string().nullable().optional(),
    rate_orientation: rateOrientationSchema.nullable().optional(),
    // true: the reverse rate follows from equilibrium; false: one way; null: not stated.
    reversible: z.boolean().nullable().optional(),
    review: recordReviewSchema,
    parameters: arrheniusParametersSchema,
    multi_arrhenius: z.array(multiArrheniusTermSchema).nullable().optional(),
    // Present only for a rate with no saddle point; null for a rate through a transition state.
    barrierless: barrierlessSchema.nullable().optional(),
    tunneling_model: z.string().nullable().optional(),
    pressure_context: z.string().nullable().optional(),
    pressure_bar: z.number().nullable().optional(),
    reaction_path_degeneracy: z.object({
        value: z.number(),
        convention: z.string(),
        reported_rate_coefficient_includes_degeneracy: z.boolean().nullable().optional(),
        apply_to_rate_coefficient: z.boolean().nullable().optional(),
    }).passthrough().nullable().optional(),
    is_third_body: z.boolean().optional().default(false),
    plog_entries: z.array(z.unknown()).nullable().optional(),
    chebyshev: z.unknown().nullable().optional(),
    falloff: z.unknown().nullable().optional(),
    uncertainty: kineticsUncertaintySchema,
    temperature_coverage: temperatureCoverageSchema.nullable().optional(),
    evidence_completeness: evidenceCompletenessSchema,
    // Additive (§3B) -- absent on a pre-deployment response. See
    // `domain/productLevels.ts`'s `resolveProductLevels`, which this page
    // feeds a TS-chain-derived fallback when this key is missing.
    levels: levelsSummarySchema.nullable().optional(),
    provenance: kineticsProvenanceSchema,
    // `include=trust` and `include=assessments`; the /full read can carry trust, the kinetics list both.
    trust: trustFragmentSchema.nullable().optional(),
    assessments: assessmentsSchema.nullable().optional(),
}).passthrough()

// ---------------------------------------------------------------------------
// transition_states
// ---------------------------------------------------------------------------

const tsEvidenceSummarySchema = z.object({
    calculation_count: z.number(),
    has_opt: z.boolean(),
    has_freq: z.boolean(),
    has_sp: z.boolean(),
    has_irc: z.boolean(),
    has_path_search: z.boolean(),
    has_geometry_validation: z.boolean(),
    has_scf_stability: z.boolean(),
    levels_of_theory: z.record(z.string(), z.array(levelOfTheorySchema)).optional().default({}),
}).passthrough()

const tsCalculationSlotSchema = z.object({
    calculation_ref: z.string(),
    type: z.string(),
    method: z.string().nullable().optional(),
}).passthrough()

const tsDependencySchema = z.object({
    parent_calculation_ref: z.string(),
    child_calculation_ref: z.string(),
    role: z.string(),
}).passthrough()

const transitionStateInFullSchema = z.object({
    // null under `profile=curated` when the owning transition state is rejected or deprecated: the entry is shown, its owner is not named.
    transition_state_ref: z.string().nullable(),
    transition_state_entry_ref: z.string(),
    status: z.string().nullable().optional(),
    review: recordReviewSchema,
    evidence_summary: tsEvidenceSummarySchema,
    calculations: z.record(z.string(), tsCalculationSlotSchema).optional().default({}),
    dependencies: z.array(tsDependencySchema).optional().default([]),
}).passthrough()

// ---------------------------------------------------------------------------
// calculations (top-level evidence summaries -- used to resolve levels for
// a kinetics record whose `levels` was not served: a kinetics record's own `ts_*_calculation_ref` provenance
// can name a calculation this section does not carry, in which case that
// role's level falls back to `provenance.primary_level_of_theory` -- see
// `deriveKineticsLevelsFallback` in `domain/reactionKineticsLevels.ts`.)
// ---------------------------------------------------------------------------

const calculationEvidenceSummarySchema = z.object({
    calculation_ref: z.string().nullable().optional(),
    calculation_type: z.string(),
    level_of_theory: levelOfTheorySchema.nullable().optional(),
    // Also feeds `ReactionTransitionStatesSection`'s "Calculations by
    // stage" table (Software / workflow column), cross-referenced by
    // `calculation_ref` against each TS entry's own `calculations` slot
    // map -- `TransitionStateInFull.calculations[stage]` carries only
    // `{calculation_ref, type, method}`, no software of its own.
    software: softwareReleaseSummarySchema.nullable().optional(),
}).passthrough()

// ---------------------------------------------------------------------------
// networks (§3C, additive)
// ---------------------------------------------------------------------------

const networkMembershipSchema = z.object({
    network_ref: z.string(),
    name: z.string().nullable().optional(),
    solve_temperature_min_k: z.number().nullable().optional(),
    solve_temperature_max_k: z.number().nullable().optional(),
    solve_pressure_min_bar: z.number().nullable().optional(),
    solve_pressure_max_bar: z.number().nullable().optional(),
    channel_count: z.number(),
    review: recordReviewSchema,
}).passthrough()

export type NetworkMembership = z.infer<typeof networkMembershipSchema>

// ---------------------------------------------------------------------------
// review_summary
// ---------------------------------------------------------------------------

const reviewStatusSummarySchema = z.object({
    approved: z.number().default(0),
    under_review: z.number().default(0),
    not_reviewed: z.number().default(0),
    deprecated: z.number().default(0),
    rejected: z.number().default(0),
    total: z.number().default(0),
}).passthrough()

// ---------------------------------------------------------------------------
// Envelope
// ---------------------------------------------------------------------------

const reactionFullResponseSchema = z.object({
    ...licenseNoticesShape,
    reaction_entry: reactionEntrySummarySchema,
    review_summary: reviewStatusSummarySchema,
    species: speciesSectionSchema.nullable().optional(),
    kinetics: z.array(kineticsRecordSchema).nullable().optional(),
    transition_states: z.array(transitionStateInFullSchema).nullable().optional(),
    calculations: z.array(calculationEvidenceSummarySchema).nullable().optional(),
    // §3C -- undefined on a pre-deployment API (see module docstring above).
    networks: z.array(networkMembershipSchema).nullable().optional(),
}).passthrough()

export type ReactionFullRecord = z.infer<typeof reactionFullResponseSchema>
export type ReactionEntrySpeciesParticipant = z.infer<typeof speciesParticipantSchema>
export type ReactionKineticsRecord = z.infer<typeof kineticsRecordSchema>
export type ReactionTransitionStateInFull = z.infer<typeof transitionStateInFullSchema>
export type ReactionFullCalculationEvidence = z.infer<typeof calculationEvidenceSummarySchema>

const FULL_INCLUDE = ["species", "kinetics", "transition_states", "calculations", "networks"]

function fetchFull(ref: string, include: string[], signal?: AbortSignal, onRateLimited?: (retryAfterSeconds: number) => void): Promise<unknown> {
    const query = new URLSearchParams()
    for (const token of include) query.append("include", token)
    const endpoint = `/api/v1/scientific/reaction-entries/${encodeURIComponent(ref)}/full?${query}`
    return requestScientificJson(endpoint, signal, onRateLimited)
}

/**
 * Module-level, session-lifetime cache of whether THIS deployment accepts
 * `networks` as an `/full` include token -- `null` (unknown, try eagerly)
 * until the first request settles the question one way or the other, then
 * `true`/`false` for every subsequent call. See `loadReactionEntry`'s own
 * docstring for why this exists at all: without it, every navigation on a
 * pre-deployment archive would burn a wasted request finding out the same
 * fact again.
 */
let networksIncludeSupported: boolean | null = null

/**
 * `networks` is not a legal `include` token on every archive: an archive
 * that does not know it does not silently omit the section; the endpoint
 * rejects the WHOLE request with HTTP 422 `unknown_include_token`. Always
 * asking for five tokens would therefore break the entire page, not just
 * the Networks section.
 *
 * So the eager fetch tries all five tokens first (the zero-extra-request
 * path, and the path every call after the first uses once
 * `networksIncludeSupported` is known `true`). Only the FIRST call
 * against an archive that rejects the token pays for finding that out:
 * on that specific rejection, this retries once, immediately, with
 * `networks` dropped -- the four tokens every archive
 * accepts -- and remembers the answer in `networksIncludeSupported` for
 * every later navigation in this session. Any OTHER error (a genuine 404,
 * a rate limit, an unrelated 422) is not retried and propagates as-is;
 * retrying blindly on every failure would double the request cost of a
 * rate limit for no benefit.
 */
export async function loadReactionEntry(
    ref: string,
    signal?: AbortSignal,
    onRateLimited?: (retryAfterSeconds: number) => void,
): Promise<ReactionFullRecord> {
    const include = networksIncludeSupported === false ? FULL_INCLUDE.filter((token) => token !== "networks") : FULL_INCLUDE
    let payload: unknown
    try {
        payload = await fetchFull(ref, include, signal, onRateLimited)
        if (include === FULL_INCLUDE) networksIncludeSupported = true
    } catch (error) {
        // `error.message.includes("networks")` -- not just `error.code ===
        // "unknown_include_token"` alone -- so a FUTURE unrelated token
        // this endpoint stops accepting (something other than `networks`)
        // can never latch `networksIncludeSupported = false` for a token
        // that was never the problem. The archive's own error detail names
        // the rejected token(s) by value (`"token(s) ['networks'] not
        // legal for ..."`), which is the one signal specific enough to
        // trust for this latch.
        if (
            include === FULL_INCLUDE
            && error instanceof ScientificApiError
            && error.code === "unknown_include_token"
            && error.message.includes("networks")
        ) {
            networksIncludeSupported = false
            payload = await fetchFull(ref, FULL_INCLUDE.filter((token) => token !== "networks"), signal, onRateLimited)
        } else {
            throw error
        }
    }
    return parseScientificResponse(reactionFullResponseSchema, payload, "reaction entry")
}

/** The entry with its participants and kinetics records (`include=species,kinetics`), for the home page's example. */
export async function loadReactionEntryExample(
    ref: string,
    signal?: AbortSignal,
    onRateLimited?: (retryAfterSeconds: number) => void,
): Promise<Pick<ReactionFullRecord, "reaction_entry" | "species" | "kinetics">> {
    const payload = await fetchFull(ref, ["species", "kinetics"], signal, onRateLimited)
    return parseScientificResponse(reactionFullResponseSchema.pick({ reaction_entry: true, species: true, kinetics: true }), payload, "reaction entry")
}

/** The entry and its participating species only (`include=species`), for naming a reaction from a page that is not its own. */
export async function loadReactionEntryParticipants(
    ref: string,
    signal?: AbortSignal,
    onRateLimited?: (retryAfterSeconds: number) => void,
): Promise<Pick<ReactionFullRecord, "reaction_entry" | "species">> {
    const payload = await fetchFull(ref, ["species"], signal, onRateLimited)
    return parseScientificResponse(reactionFullResponseSchema.pick({ reaction_entry: true, species: true }), payload, "reaction entry")
}

/** The entry, its participating species and its kinetics records in the order the entry's own page lists them. */
export async function loadReactionEntryKinetics(
    ref: string,
    signal?: AbortSignal,
    onRateLimited?: (retryAfterSeconds: number) => void,
): Promise<Pick<ReactionFullRecord, "reaction_entry" | "species" | "kinetics">> {
    const payload = await fetchFull(ref, ["species", "kinetics"], signal, onRateLimited)
    return parseScientificResponse(reactionFullResponseSchema.pick({ reaction_entry: true, species: true, kinetics: true }), payload, "reaction entry")
}

// ---------------------------------------------------------------------------
// §3C fallback -- `networks/search?reaction_entry_ref=...&include=reactions`
// against an API that does not yet serve `include=networks` on `/full`.
// One request, only made when the eager `/full` fetch above came back with
// `networks === undefined` -- see `ReactionEntryPage.tsx`'s call site.
// ---------------------------------------------------------------------------

const networkSearchRecordSchema = z.object({
    network: z.object({
        network_ref: z.string(),
        name: z.string().nullable().optional(),
        solve_temperature_min_k: z.number().nullable().optional(),
        solve_temperature_max_k: z.number().nullable().optional(),
        solve_pressure_min_bar: z.number().nullable().optional(),
        solve_pressure_max_bar: z.number().nullable().optional(),
        review: recordReviewSchema,
    }).passthrough(),
    evidence_summary: z.object({
        channel_count: z.number(),
    }).passthrough(),
}).passthrough()

const networkSearchResponseSchema = z.object({
    records: z.array(networkSearchRecordSchema),
}).passthrough()

export async function loadReactionEntryNetworksFallback(
    reactionEntryRef: string,
    signal?: AbortSignal,
): Promise<NetworkMembership[]> {
    const query = new URLSearchParams()
    query.set("reaction_entry_ref", reactionEntryRef)
    query.append("include", "reactions")
    const endpoint = `/api/v1/scientific/networks/search?${query}`
    const payload = await requestScientificJson(endpoint, signal)
    const parsed = parseScientificResponse(networkSearchResponseSchema, payload, "network membership")
    return parsed.records.map((record) => ({
        network_ref: record.network.network_ref,
        name: record.network.name ?? null,
        solve_temperature_min_k: record.network.solve_temperature_min_k ?? null,
        solve_temperature_max_k: record.network.solve_temperature_max_k ?? null,
        solve_pressure_min_bar: record.network.solve_pressure_min_bar ?? null,
        solve_pressure_max_bar: record.network.solve_pressure_max_bar ?? null,
        channel_count: record.evidence_summary.channel_count,
        review: record.network.review,
    }))
}
