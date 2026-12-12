import { z } from "zod"

/**
 * A curator task for an approved record resting on a source that was withdrawn: `RecordSourceTaskRead` in
 * `backend/app/schemas/entities/record_source_task.py`.
 *
 * Both records are named by public ref; a ref is null when the record no longer exists. There is no integer id.
 *
 * `source_*` is the direct source the record rests on; `root_source_*` is the withdrawn record the task was opened for
 * (the same record for a direct dependent). Both statuses are the root's.
 *
 * `state` stays a strict enum because the page branches on it. Statuses and types are plain strings, so an
 * unfamiliar one is shown as words and the row is kept. `outcome` is how a resolved task was settled; null while open.
 */
export const RecordSourceTaskStateSchema = z.enum(["open", "resolved"])

export const RecordSourceTaskOutcomeSchema = z.enum(["stands", "affected"])
export type RecordSourceTaskOutcome = z.infer<typeof RecordSourceTaskOutcomeSchema>

export const RecordSourceTaskSchema = z.object({
    task_ref: z.string(),
    record_type: z.string(),
    record_ref: z.string().nullable(),
    source_type: z.string(),
    source_ref: z.string().nullable(),
    root_source_type: z.string(),
    root_source_ref: z.string().nullable(),
    source_status_at_open: z.string(),
    source_status_now: z.string(),
    state: RecordSourceTaskStateSchema,
    outcome: RecordSourceTaskOutcomeSchema.nullable().default(null),
    opened_at: z.string(),
    resolved_at: z.string().nullable().default(null),
    resolution_note: z.string().nullable().default(null),
})
export type RecordSourceTask = z.infer<typeof RecordSourceTaskSchema>

/** The paginated envelope, with `items` left unparsed so one unreadable row costs that row and not the list. */
export const RecordSourceTaskEnvelopeSchema = z.object({
    items: z.array(z.unknown()),
    total: z.number().int(),
    skip: z.number().int(),
    limit: z.number().int(),
})

export type RecordSourceTaskPage = {
    items: RecordSourceTask[]
    total: number
    skip: number
    limit: number
    unreadable: number
}

/** What each outcome does, in one line. */
export const OUTCOME_MEANING: Readonly<Record<RecordSourceTaskOutcome, { label: string; meaning: string }>> = {
    stands: {
        label: "The record stands",
        meaning: "It is back in curated reads, and nothing above it is withdrawn through it.",
    },
    affected: {
        label: "The record is affected",
        meaning: "It stays out of curated reads. Its review status does not change.",
    },
}
