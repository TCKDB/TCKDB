import { useCallback, useEffect, useRef, useState } from "react"
import "../admin.css"
import { AuthApiError } from "../api/authApi"
import { CuratorTaskResponseError } from "../api/curatorTasksApi"
import { listRecordSourceTasks, resolveRecordSourceTask } from "../api/recordSourceTasksApi"
import { SourceRef } from "./SourceRef"
import { refusalSentence } from "../domain/curationWording"
import { adminDate } from "../domain/machineReviewWords"
import { sourceStatusWords } from "../domain/restsOnWording"
import {
    OUTCOME_MEANING,
    type RecordSourceTask,
    type RecordSourceTaskOutcome,
    type RecordSourceTaskPage,
} from "../types/recordSourceTask"

const PAGE_LIMIT = 50
const OUTCOMES: readonly RecordSourceTaskOutcome[] = ["stands", "affected"]

type Load =
    | { status: "loading" }
    | { status: "error" }
    | { status: "ready"; page: RecordSourceTaskPage }

type Draft = { taskRef: string; outcome: RecordSourceTaskOutcome | null; note: string }

const HEADING_ID = "source-tasks-heading"
const buttonId = (taskRef: string) => `source-task-resolve-${taskRef}`
const formId = (taskRef: string) => `source-task-form-${taskRef}`
const recordId = (taskRef: string) => `source-task-record-${taskRef}`

/** The sentence for a refused or unreadable resolve; never the server's own text. */
function failureSentence(caught: unknown): string {
    if (caught instanceof CuratorTaskResponseError) return caught.message
    if (caught instanceof AuthApiError) {
        if (caught.status === 404) return "That task could not be found. Reload the page to see the current list."
        return refusalSentence(caught)
    }
    return "That did not go through. Nothing was changed."
}

/**
 * Approved records whose required source was rejected or deprecated, each with the source and a way to settle it:
 * the record stands (back in curated reads), or it is affected (stays withdrawn). Settling a task changes no review status.
 */
export function SourceWithdrawnTasks() {
    const [load, setLoad] = useState<Load>({ status: "loading" })
    const [offset, setOffset] = useState(0)
    const [draft, setDraft] = useState<Draft | null>(null)
    const [busy, setBusy] = useState<string | null>(null)
    const [errors, setErrors] = useState<ReadonlyMap<string, string>>(new Map())
    const [announcement, setAnnouncement] = useState("")
    // Where focus goes once the next render has the element: a row's Resolve button, else the section heading.
    const [focusTask, setFocusTask] = useState<string | null>(null)
    const headingRef = useRef<HTMLHeadingElement>(null)
    const seq = useRef(0)
    const offsetRef = useRef(offset)
    useEffect(() => {
        offsetRef.current = offset
    }, [offset])

    const refresh = useCallback(async () => {
        const mine = (seq.current += 1)
        try {
            const page = await listRecordSourceTasks({ state: "open", offset: offsetRef.current, limit: PAGE_LIMIT })
            if (mine !== seq.current) return
            // The last task of a later page was settled: step back to the page that still has tasks.
            if (page.items.length === 0 && page.total > 0 && offsetRef.current > 0) {
                setOffset(Math.max(0, offsetRef.current - PAGE_LIMIT))
                return
            }
            setLoad({ status: "ready", page })
        } catch {
            if (mine !== seq.current) return
            setLoad({ status: "error" })
        }
    }, [])

    useEffect(() => {
        void refresh()
    }, [refresh, offset])

    useEffect(() => {
        if (focusTask === null) return
        const target = document.getElementById(buttonId(focusTask)) ?? headingRef.current
        target?.focus()
        setFocusTask(null)
    }, [focusTask, load])

    async function resolve(task: RecordSourceTask, current: Draft) {
        if (current.outcome === null) return
        setBusy(task.task_ref)
        setAnnouncement("")
        setErrors((before) => {
            const next = new Map(before)
            next.delete(task.task_ref)
            return next
        })
        try {
            await resolveRecordSourceTask(task.task_ref, current.outcome, current.note)
            setDraft(null)
            setAnnouncement("Task resolved.")
        } catch (caught) {
            const sentence = failureSentence(caught)
            setErrors((before) => new Map(before).set(task.task_ref, sentence))
            if (caught instanceof CuratorTaskResponseError) {
                setDraft(null)
                setAnnouncement(sentence)
            }
        } finally {
            setBusy(null)
            await refresh()
            setFocusTask(task.task_ref)
        }
    }

    const page = load.status === "ready" ? load.page : null
    const summary =
        load.status === "loading"
            ? "Loading tasks…"
            : page && page.total > 0
              ? `${page.total} ${page.total === 1 ? "task" : "tasks"} open`
              : ""

    return (
        <section className="source-tasks" aria-labelledby={HEADING_ID}>
            <h2 id={HEADING_ID} ref={headingRef} tabIndex={-1}>
                Records resting on a withdrawn source
            </h2>
            <p className="admin-lede">
                An approved record rests, directly or through other sources, on a record that was rejected or deprecated. Settling a task says whether the record
                still stands. It changes no review status.
            </p>
            {summary !== "" && <p className="admin-count">{summary}</p>}
            <p role="status" className={announcement ? "admin-hint" : "admin-visually-hidden"}>
                {announcement}
            </p>

            {load.status === "error" && (
                <p className="auth-error" role="alert">
                    The tasks could not be loaded. Reload the page to try again.
                </p>
            )}
            {page && page.unreadable > 0 && (
                <p className="admin-hint">
                    {page.unreadable} {page.unreadable === 1 ? "task" : "tasks"} could not be read and{" "}
                    {page.unreadable === 1 ? "is" : "are"} not shown.
                </p>
            )}
            {page && page.items.length === 0 && page.unreadable === 0 && (
                <p>No record rests on a withdrawn source.</p>
            )}

            {page && page.items.length > 0 && (
                <ul className="source-task-list">
                    {page.items.map((task) => {
                        const open = draft?.taskRef === task.task_ref
                        const rowBusy = busy === task.task_ref
                        const failure = errors.get(task.task_ref)
                        const viaChain =
                            task.root_source_type !== task.source_type || task.root_source_ref !== task.source_ref
                        const rootStillRejected = task.source_status_now === "rejected"
                        return (
                            <li key={task.task_ref} className="source-task">
                                <div id={recordId(task.task_ref)}>
                                    <SourceRef type={task.record_type} refValue={task.record_ref} />
                                </div>
                                <div className="admin-hint">
                                    Rests on <SourceRef type={task.source_type} refValue={task.source_ref} />
                                </div>
                                <div className="admin-hint">
                                    {viaChain && (
                                        <>
                                            {rootStillRejected ? "Withdrawn further down the chain: " : "Further down the chain: "}
                                            <SourceRef type={task.root_source_type} refValue={task.root_source_ref} />
                                            {" · "}
                                        </>
                                    )}
                                    {sourceStatusWords(task.source_status_at_open)}
                                    {task.source_status_now !== task.source_status_at_open && (
                                        <>{" · now "}{sourceStatusWords(task.source_status_now)}</>
                                    )}
                                    {viaChain && !rootStillRejected && ", which no longer withdraws this record"}
                                    {" · opened "}
                                    {adminDate(task.opened_at)}
                                </div>
                                {failure && (
                                    <p className="auth-error admin-row-error" role="alert">
                                        {failure}
                                    </p>
                                )}
                                <button
                                    type="button"
                                    id={buttonId(task.task_ref)}
                                    aria-expanded={open}
                                    aria-controls={formId(task.task_ref)}
                                    aria-describedby={recordId(task.task_ref)}
                                    onClick={() =>
                                        setDraft(open ? null : { taskRef: task.task_ref, outcome: null, note: "" })
                                    }
                                >
                                    Resolve…
                                </button>
                                {open && draft && (
                                    <form
                                        id={formId(task.task_ref)}
                                        className="admin-resolve source-task-form"
                                        onSubmit={(event) => {
                                            event.preventDefault()
                                            void resolve(task, draft)
                                        }}
                                    >
                                        <fieldset className="source-task-outcomes" disabled={rowBusy}>
                                            <legend>How should this be settled?</legend>
                                            {OUTCOMES.map((outcome) => (
                                                <label key={outcome} className="source-task-outcome">
                                                    <input
                                                        type="radio"
                                                        name={`outcome-${task.task_ref}`}
                                                        checked={draft.outcome === outcome}
                                                        onChange={() => setDraft({ ...draft, outcome })}
                                                    />{" "}
                                                    <span>{OUTCOME_MEANING[outcome].label}</span>
                                                    <span className="admin-hint">{OUTCOME_MEANING[outcome].meaning}</span>
                                                </label>
                                            ))}
                                        </fieldset>
                                        <label htmlFor={`note-${task.task_ref}`}>Note (optional)</label>
                                        <textarea
                                            id={`note-${task.task_ref}`}
                                            rows={2}
                                            value={draft.note}
                                            disabled={rowBusy}
                                            onChange={(event) => setDraft({ ...draft, note: event.target.value })}
                                        />
                                        <div>
                                            <button type="submit" disabled={draft.outcome === null || rowBusy}>
                                                Resolve task
                                            </button>{" "}
                                            <button
                                                type="button"
                                                disabled={rowBusy}
                                                onClick={() => {
                                                    setDraft(null)
                                                    setFocusTask(task.task_ref)
                                                }}
                                            >
                                                Cancel
                                            </button>
                                        </div>
                                    </form>
                                )}
                            </li>
                        )
                    })}
                </ul>
            )}

            {page && (page.total > PAGE_LIMIT || offset > 0) && (
                <div className="admin-paging">
                    <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_LIMIT))}>
                        Previous tasks
                    </button>{" "}
                    <button type="button" disabled={offset + PAGE_LIMIT >= page.total} onClick={() => setOffset(offset + PAGE_LIMIT)}>
                        Next tasks
                    </button>
                </div>
            )}
        </section>
    )
}
