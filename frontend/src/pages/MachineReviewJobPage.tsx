import { useEffect, useRef, useState } from "react"
import { Link, Navigate, useParams } from "react-router-dom"
import { useQuery } from "@tanstack/react-query"
import "../auth.css"
import "../admin.css"
import { adminJobQueryKey, getAdminJob } from "../api/machineReviewJobsApi"
import { AuthApiError } from "../api/authApi"
import { MachineReviewToolStep } from "../components/MachineReviewToolStep"
import { elapsedSeconds, formatElapsed, stepDuration, stepWords } from "../domain/machineReviewJob"
import { timeline, type TimelineItem } from "../domain/machineReviewToolSteps"
import { wordLabel, wordsFor } from "../domain/machineReviewWords"
import { useAuth } from "../hooks/useAuth"
import { useDocumentTitle } from "../hooks/useDocumentTitle"
import { isOpenStatus, type AdminJobDetail, type AdminJobEvent, type RecordLocationRead } from "../types/machineReviewJob"

/**
 * What each step of one machine-review job asked and returned, for administrators.
 *
 * The server keeps a step's detail only when the instance stores full review context; when it does not, the page says
 * so in one sentence and lists the steps by their words. While the job is open it asks every two seconds for the steps
 * after the last one it has and merges them by number.
 */

const POLL_MS = 2000
const INSPECTION_PATH = "/admin/machine-review-inspection"
export const NOT_STORED_SENTENCE =
    "This instance does not keep review details (operators enable LLM_PRECHECK_STORE_FULL_CONTEXT)."

function parseJobParam(raw: string | undefined): number | null {
    if (raw === undefined || !/^[1-9][0-9]{0,17}$/.test(raw)) return null
    return Number(raw)
}

function Frame({ children }: { children: React.ReactNode }) {
    return (
        <section className="admin-page">
            <h1>Machine review steps</h1>
            {children}
        </section>
    )
}

/** What a screen reader is told as steps arrive and the job ends; it leaves out the elapsed time, which ticks. */
function announce(job: AdminJobDetail): string {
    const steps = job.events.length === 1 ? "1 step" : `${job.events.length} steps`
    return `${wordLabel("jobStatus", job.status)}. ${steps} so far.`
}

function JobSteps({ jobId }: { jobId: number }) {
    const seen = useRef(new Map<number, AdminJobEvent>())
    const locations = useRef<Record<string, RecordLocationRead>>({})
    const query = useQuery({
        queryKey: adminJobQueryKey(jobId),
        queryFn: async (): Promise<AdminJobDetail> => {
            const after = seen.current.size === 0 ? 0 : Math.max(...seen.current.keys())
            const detail = await getAdminJob(jobId, after)
            for (const event of detail.events) seen.current.set(event.seq, event)
            locations.current = { ...locations.current, ...detail.record_locations }
            return {
                ...detail,
                events: [...seen.current.values()].sort((a, b) => a.seq - b.seq),
                record_locations: locations.current,
            }
        },
        refetchInterval: (q) => {
            if (q.state.status === "error" && q.state.data === undefined) return false
            return q.state.data !== undefined && !isOpenStatus(q.state.data.status) ? false : POLL_MS
        },
        retry: (failures, error) => !(error instanceof AuthApiError && error.status === 404) && failures < 1,
        gcTime: 0,
    })
    const job = query.data
    const open = job !== undefined && isOpenStatus(job.status)
    const [now, setNow] = useState(() => new Date())
    useEffect(() => {
        if (!open) return
        const timer = window.setInterval(() => setNow(new Date()), 1000)
        return () => window.clearInterval(timer)
    }, [open])

    const announcement = job === undefined ? "" : announce(job)
    const region = (
        <p role="status" aria-live="polite" className="admin-visually-hidden">
            {announcement}
        </p>
    )

    if (query.isError && job === undefined) {
        const missing = query.error instanceof AuthApiError && query.error.status === 404
        return (
            <p className="auth-error" role="alert">
                {missing ? "No review job was found for this link." : "The steps of the review could not be read."}
            </p>
        )
    }
    if (job === undefined) {
        return (
            <>
                {region}
                <p>Reading the steps of the review…</p>
            </>
        )
    }

    const seconds = elapsedSeconds(job, now)
    const items = timeline(job.events)
    const toolSteps = items.filter((i) => i.kind === "tool").length
    const hasWork = job.events.some((e) => e.kind === "tool_call" || e.kind === "tool_result" || e.kind === "model_turn")

    return (
        <>
            {region}
            <p>
                <strong>{wordLabel("jobStatus", job.status)}</strong>
                {wordsFor("providerKey", job.provider_key).known && <> · {wordLabel("providerKey", job.provider_key)}</>}
                {seconds !== null && <> · {open ? "elapsed" : "took"} {formatElapsed(seconds)}</>}
                {job.failure_code !== null && <> · {wordLabel("jobFailure", job.failure_code)}</>}
            </p>
            <p className="admin-hint">
                <Link to={`${INSPECTION_PATH}?submission=${job.submission_id}`}>All reviews of this submission</Link>
            </p>
            {!job.details_stored && hasWork && <p>{NOT_STORED_SENTENCE}</p>}
            {job.details_stored && toolSteps === 0 && <p>The review called no tools.</p>}
            {job.events.length > 0 && (
                <ol className="machine-review-steps machine-review-steps-detail" aria-label="steps of the review">
                    {(job.details_stored ? items : job.events.map((event): TimelineItem => ({ kind: "event", event }))).map((item) => {
                        if (item.kind === "tool") {
                            return (
                                <MachineReviewToolStep
                                    key={`tool-${(item.step.call ?? item.step.result)?.seq}`}
                                    step={item.step}
                                    locations={job.record_locations}
                                    open={open}
                                />
                            )
                        }
                        const duration = stepDuration(item.event)
                        return (
                            <li key={`event-${item.event.seq}`}>
                                Step {item.event.seq}: {stepWords(item.event)}
                                {duration !== null && <> ({duration})</>}
                            </li>
                        )
                    })}
                </ol>
            )}
        </>
    )
}

function MachineReviewJobPage() {
    useDocumentTitle("Machine review steps")
    const { state } = useAuth()
    const { jobId: raw } = useParams()
    const jobId = parseJobParam(raw)

    if (state.status === "loading") {
        return (
            <Frame>
                <p role="status">Checking your account…</p>
            </Frame>
        )
    }
    if (state.status === "unreachable") {
        return (
            <Frame>
                <p className="auth-error" role="alert">
                    The archive could not be reached, so your account could not be checked. This is not a sign that you
                    are signed out.
                </p>
            </Frame>
        )
    }
    if (state.status === "signed-out") return <Navigate to="/login" replace />
    if (state.user.role !== "admin") {
        return (
            <Frame>
                <p className="auth-error" role="alert">This page is for administrators.</p>
            </Frame>
        )
    }
    return (
        <Frame>
            <p className="admin-lede">
                What the reviewer asked of each tool and what came back. Advisory diagnostics only: nothing here changes
                what a reader is told to trust.
            </p>
            {jobId === null ? (
                <p className="auth-error" role="alert">That link does not name a review job.</p>
            ) : (
                <JobSteps key={jobId} jobId={jobId} />
            )}
        </Frame>
    )
}

export default MachineReviewJobPage
