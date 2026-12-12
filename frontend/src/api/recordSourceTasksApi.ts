import { throwForFailedResponse } from "./authApi"
import { CuratorTaskResponseError } from "./curatorTasksApi"
import {
    RecordSourceTaskEnvelopeSchema,
    RecordSourceTaskSchema,
    type RecordSourceTask,
    type RecordSourceTaskOutcome,
    type RecordSourceTaskPage,
} from "../types/recordSourceTask"

/**
 * Client for `/api/v1/record-source-tasks` (`backend/app/api/routes/record_source_tasks.py`): the tasks opened when a
 * source an approved record rests on is withdrawn. Curator or admin; session cookie on every call.
 */

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "")
const BASE = `${API_BASE}/api/v1/record-source-tasks`

export type RecordSourceTaskListOptions = {
    state?: "open" | "resolved" | "all"
    offset?: number
    limit?: number
}

/** A page of tasks, oldest first; a row this build cannot read is counted, not fatal. */
export async function listRecordSourceTasks(options: RecordSourceTaskListOptions = {}): Promise<RecordSourceTaskPage> {
    const params = new URLSearchParams({ state: options.state ?? "open" })
    if (options.offset !== undefined) params.set("offset", String(options.offset))
    if (options.limit !== undefined) params.set("limit", String(options.limit))
    const response = await fetch(`${BASE}?${params.toString()}`, {
        method: "GET",
        credentials: "include",
        headers: { Accept: "application/json" },
    })
    if (!response.ok) return throwForFailedResponse(response)
    const envelope = RecordSourceTaskEnvelopeSchema.parse(await response.json())
    const items: RecordSourceTask[] = []
    let unreadable = 0
    for (const row of envelope.items) {
        const parsed = RecordSourceTaskSchema.safeParse(row)
        if (parsed.success) items.push(parsed.data)
        else unreadable += 1
    }
    return { items, total: envelope.total, skip: envelope.skip, limit: envelope.limit, unreadable }
}

/**
 * Close a task: the record stands, or it is affected. The note is sent only when it has text.
 * A 2xx reply this build cannot read throws `CuratorTaskResponseError`: the change was saved.
 */
export async function resolveRecordSourceTask(
    taskRef: string,
    outcome: RecordSourceTaskOutcome,
    note?: string,
): Promise<RecordSourceTask> {
    const trimmed = note?.trim()
    const response = await fetch(`${BASE}/${encodeURIComponent(taskRef)}/resolve`, {
        method: "POST",
        credentials: "include",
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify(trimmed ? { outcome, note: trimmed } : { outcome }),
    })
    if (!response.ok) return throwForFailedResponse(response)
    const parsed = RecordSourceTaskSchema.safeParse(await response.json())
    if (!parsed.success) throw new CuratorTaskResponseError("resolve")
    return parsed.data
}
