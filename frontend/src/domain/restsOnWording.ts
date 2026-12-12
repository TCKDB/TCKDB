import { recordTypeWords } from "./recordRoute"
import { tokenWords } from "./apiVocabulary"
import type { RestsOn, WithdrawnRoot } from "../types/restsOn"

/**
 * Words for what a record rests on, built from codes and values only.
 *
 * Nothing here repeats a server `detail` or any depositor-typed text: a refusal or a label is a sentence made
 * from a code, a status and a count. An unfamiliar role or status is spelled out from its token, never dropped.
 */

const STATUS: Readonly<Record<string, string>> = {
    approved: "approved",
    under_review: "under review",
    not_reviewed: "not reviewed",
    rejected: "rejected",
    deprecated: "deprecated",
}

export function sourceStatusWords(status: string): string {
    return Object.hasOwn(STATUS, status) ? STATUS[status] : tokenWords(status)
}

/** What a source is required for, by role or link name. */
const ROLE: Readonly<Record<string, string>> = {
    opt: "geometry optimisation",
    freq: "frequencies",
    sp: "single-point energy",
    composite: "composite energy",
    scan: "torsion scan",
    torsion_scan: "torsion scan",
    full_transport: "transport parameters",
    reactant_energy: "reactant energy",
    product_energy: "product energy",
    ts_energy: "transition-state energy",
    well_energy: "well energy",
    barrier_energy: "barrier energy",
    well_freq: "well frequencies",
    barrier_freq: "barrier frequencies",
    state_energy: "state energy",
    state_energy_source: "state energy source",
    channel_barrier: "channel barrier",
    statmech: "statistical mechanics",
    interpretation_statmech: "statistical mechanics",
    interpretation_transition_state: "transition state",
    determination_transition_state: "transition state",
    tunneling_transition_state: "transition state",
    ts_calculation_transition_state: "transition state",
    transition_state: "transition state",
    barrier_transition_state: "barrier transition state",
}

export function sourceRoleWords(role: string): string {
    return Object.hasOwn(ROLE, role) ? ROLE[role] : tokenWords(role)
}

/** A source's record type as words: `calculation`, `transition state entry`. */
export const sourceTypeWords = recordTypeWords

export function waitingOnWords(count: number): string {
    return `Waiting on ${count} ${count === 1 ? "source" : "sources"}`
}

/** "1 not reviewed, 1 under review": the sources not yet approved, by status. Empty when none are counted. */
export function notApprovedBreakdown(restsOn: RestsOn): string {
    const { not_reviewed, under_review } = restsOn.required
    const parts: string[] = []
    if (not_reviewed > 0) parts.push(`${not_reviewed} ${sourceStatusWords("not_reviewed")}`)
    if (under_review > 0) parts.push(`${under_review} ${sourceStatusWords("under_review")}`)
    return parts.join(", ")
}

/**
 * Whether a withdrawing root is further down the chain than the record's own source.
 *
 * A root says so with `direct: false`. A deprecated source withdraws one step only, so a deprecated root is never
 * further down; a root that does not say is not claimed to be.
 */
export function furtherDownChain(root: WithdrawnRoot): boolean {
    return root.status !== "deprecated" && root.direct === false
}

export type RefusalSource = {
    type: string
    ref: string
    /** The status the source is in now, as the server sent it. */
    status: string
    /** The roles the record needs it for, as words. */
    roles: string[]
}

/**
 * The sources a `required_sources_not_approved` refusal names, one per distinct source.
 *
 * The server sends one entry per source and role, so the same source can appear several times; it is counted
 * once, with each role it is needed for.
 */
export function requiredSourcesRefusal(context: Record<string, unknown> | undefined): { count: number; sources: RefusalSource[] } {
    const raw = context?.required_sources
    const found = new Map<string, RefusalSource>()
    if (Array.isArray(raw)) {
        for (const entry of raw) {
            if (!entry || typeof entry !== "object") continue
            const { record_type: type, record_ref: ref, role, review_status: status } = entry as Record<string, unknown>
            if (typeof type !== "string" || typeof ref !== "string") continue
            const key = `${type}:${ref}`
            const source = found.get(key) ?? { type, ref, status: typeof status === "string" ? status : "not_reviewed", roles: [] }
            if (typeof role === "string") {
                const words = sourceRoleWords(role)
                if (!source.roles.includes(words)) source.roles.push(words)
            }
            found.set(key, source)
        }
    }
    const sources = [...found.values()]
    return { count: sources.length, sources }
}
