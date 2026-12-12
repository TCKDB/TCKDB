/** Wire-shaped `rests_on`, `required_sources_not_approved` and `record-source-tasks` payloads for tests. */

const counts = (over: Record<string, unknown> = {}) => ({
    approved: 0,
    under_review: 0,
    not_reviewed: 0,
    rejected: 0,
    deprecated: 0,
    withheld: 0,
    ...over,
})

/** A `rests_on` block with every required source approved. */
export function restsOn(over: Record<string, unknown> = {}) {
    return {
        required: counts({ approved: 2 }),
        identities: counts(),
        not_approved_required: 0,
        sources_withdrawn: false,
        withdrawn_roots: [],
        ...over,
    }
}

/** Two required sources not yet approved: one never reviewed, one reopened. */
export function restsOnNotApproved() {
    return restsOn({
        required: counts({ approved: 1, not_reviewed: 1, under_review: 1 }),
        not_approved_required: 2,
    })
}

export type Root = { ref: string; kind: string; status: string; direct?: boolean }

/** A `rests_on` block with a withdrawn source and the given roots. */
export function restsOnWithdrawn(roots: Root[], over: Record<string, unknown> = {}) {
    return restsOn({
        required: counts({ approved: 1, rejected: 1 }),
        not_approved_required: 1,
        sources_withdrawn: true,
        withdrawn_roots: roots,
        ...over,
    })
}

export const CALC_REF = "calc_7k2mq9x4ta8ndrwe5hvzcbj6y1"
export const STATMECH_REF = "stm_4mx8c2q7ra9ndwe5hvzbj6y1tk"
export const FAR_CALC_REF = "calc_2zq8w4n7ta9mdrxe5hvkcbj6y3"

/** The context of a `required_sources_not_approved` refusal: one entry per source AND role. */
export function refusalContext(over: Record<string, unknown> = {}) {
    return {
        record_type: "thermo",
        record_ref: "thm_9c2m7q4x8ta3ndrwe5hvzbj6y1",
        required_sources: [
            { record_type: "calculation", record_ref: CALC_REF, role: "opt", review_status: "not_reviewed" },
            { record_type: "calculation", record_ref: CALC_REF, role: "freq", review_status: "not_reviewed" },
            { record_type: "statmech", record_ref: STATMECH_REF, role: "composite", review_status: "under_review" },
        ],
        ...over,
    }
}

export function refusalBody(over: Record<string, unknown> = {}) {
    return {
        code: "required_sources_not_approved",
        detail: "required_sources_not_approved: DETAIL_SENTINEL_do_not_show",
        context: refusalContext(over),
    }
}

/** One `RecordSourceTaskRead`. */
export function sourceTask(over: Record<string, unknown> = {}) {
    return {
        task_ref: "rst_5q8m2c7x4ta9ndrwe3hvzbj6y1",
        record_type: "thermo",
        record_ref: "thm_9c2m7q4x8ta3ndrwe5hvzbj6y1",
        source_type: "calculation",
        source_ref: CALC_REF,
        root_source_type: "calculation",
        root_source_ref: CALC_REF,
        source_status_at_open: "rejected",
        source_status_now: "rejected",
        state: "open",
        outcome: null,
        opened_at: "2026-09-14T10:00:00Z",
        resolved_at: null,
        resolution_note: null,
        ...over,
    }
}

export function taskPage(items: Record<string, unknown>[], over: Record<string, unknown> = {}) {
    return { items, total: items.length, skip: 0, limit: 50, ...over }
}
