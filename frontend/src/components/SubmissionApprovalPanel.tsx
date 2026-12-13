import { useCallback, useEffect, useRef, useState } from "react"
import { Link } from "react-router-dom"
import "../admin.css"
import { AuthApiError } from "../api/authApi"
import { RecordReviewResponseError, markRecordChecked } from "../api/recordReviewsApi"
import { approveSubmission, fetchApprovalSample } from "../api/submissionsApi"
import { adminDate } from "../domain/machineReviewWords"
import { recordTypeGroupLabel, recordTypeWords, resolveRecordLocation } from "../domain/recordRoute"
import { requiredSourcesRefusal } from "../domain/restsOnWording"
import {
    SELF_CHECK_WORDS,
    approvalRuleSentence,
    sampleReasonWords,
    sampleRuleWords,
    skippedReasonWords,
} from "../domain/reviewSignalWords"
import type { ApprovalSample, ApprovalSampleRecord, SubmissionApprove } from "../types/submission"
import { Disclosure } from "./Disclosure"
import { WaitingOnMarker } from "./RequiredSourcesRefusal"

/**
 * The whole-submission approval, as the server holds it to a rule: every flagged record checked, and below a
 * threshold every record, otherwise a fixed sample of the rest. The panel only reports what
 * `GET /submissions/{id}/approval-sample` says. After every check it reads the sample again instead of marking a record
 * checked itself, because a check older than the record's newest flag does not count and only the server knows that.
 */

type Props = {
    submissionId: number
    /** Bumped by the page when something it did may change the sample; the panel reads again. */
    tick: number
    signedInUserId: number | null
    /** Called after a check or an approval, so the page can refresh what it shows. */
    onChanged: () => void
}

type Load =
    | { status: "loading" }
    | { status: "error"; message: string }
    | { status: "ready"; sample: ApprovalSample }

type Refusal = { lines: string[]; unchecked?: Array<{ type: string; ref: string | null; reason: string }> }

const RECORD_CHECK_ERRORS: Record<string, string> = {
    record_self_check: SELF_CHECK_WORDS,
}

const APPROVE_ERRORS: Record<string, string> = {
    submission_self_approval: "You uploaded this submission, so another curator or admin must approve it.",
    submission_has_no_approvable_record:
        "Nothing this submission links can be approved yet: its records are not backed by calculations with output files, leave a field unstated, or rest on records that are not approved.",
    submission_approval_blocked:
        "Approving this submission would move records whose review status does not allow it. Change the review status of each blocking record, then approve again.",
}

function NewTabNote() {
    return <span className="admin-visually-hidden"> (opens in a new tab)</span>
}

function checkedBy(record: ApprovalSampleRecord, signedInUserId: number | null): string {
    if (!record.checked) return "not checked"
    const who = record.checked_by === null ? "" : record.checked_by === signedInUserId ? " by you" : " by another curator"
    const when = record.checked_at === null ? "" : ` ${adminDate(record.checked_at)}`
    return `checked${when}${who}`
}

function ApprovalRecordLink({ record }: { record: ApprovalSampleRecord }) {
    const where = resolveRecordLocation(record.record_type, record.record_ref, record.container_type, record.container_ref)
    if (where.kind === "record") {
        return (
            <Link to={where.href} className="data" target="_blank" rel="noopener noreferrer">
                {where.ref}
                <NewTabNote />
            </Link>
        )
    }
    if (where.kind === "container") {
        return (
            <>
                <span className="data">{record.record_ref ?? "unnamed record"}</span>{" "}
                <Link to={where.href} target="_blank" rel="noopener noreferrer">
                    shown on {recordTypeWords(where.containerType)} {where.containerRef}
                    <NewTabNote />
                </Link>
            </>
        )
    }
    return <span className="data">{record.record_ref ?? "unnamed record"}</span>
}

export function SubmissionApprovalPanel({ submissionId, tick, signedInUserId, onChanged }: Props) {
    const [load, setLoad] = useState<Load>({ status: "loading" })
    const [busy, setBusy] = useState<ReadonlySet<number>>(new Set())
    const [rowErrors, setRowErrors] = useState<ReadonlyMap<number, string>>(new Map())
    const [confirming, setConfirming] = useState(false)
    const [summary, setSummary] = useState("")
    const [approving, setApproving] = useState(false)
    const [refusal, setRefusal] = useState<Refusal | null>(null)
    const [approved, setApproved] = useState<SubmissionApprove | null>(null)
    const seq = useRef(0)

    const read = useCallback(async () => {
        const mine = (seq.current += 1)
        try {
            const sample = await fetchApprovalSample(submissionId)
            if (mine === seq.current) setLoad({ status: "ready", sample })
        } catch (caught) {
            if (mine !== seq.current) return
            setLoad({
                status: "error",
                message: `The approval sample could not be read${caught instanceof AuthApiError ? `: ${caught.message}` : "."}`,
            })
        }
    }, [submissionId])

    useEffect(() => {
        setLoad({ status: "loading" })
        setApproved(null)
        setRefusal(null)
        setConfirming(false)
        setRowErrors(new Map())
    }, [submissionId])

    useEffect(() => {
        void read()
    }, [read, tick])

    async function check(record: ApprovalSampleRecord) {
        setBusy((current) => new Set(current).add(record.record_id))
        setRowErrors((current) => {
            const next = new Map(current)
            next.delete(record.record_id)
            return next
        })
        try {
            await markRecordChecked({ recordType: record.record_type, recordId: record.record_id })
        } catch (caught) {
            // A reply that could not be read still means the check was recorded; the re-read below shows the truth.
            if (!(caught instanceof RecordReviewResponseError)) {
                const message =
                    caught instanceof AuthApiError
                        ? (caught.code !== undefined ? RECORD_CHECK_ERRORS[caught.code] : undefined) ?? caught.message
                        : "That did not go through. Nothing was changed."
                setRowErrors((current) => new Map(current).set(record.record_id, message))
            }
        } finally {
            setBusy((current) => {
                const next = new Set(current)
                next.delete(record.record_id)
                return next
            })
        }
        await read()
        onChanged()
    }

    async function approve() {
        setApproving(true)
        setRefusal(null)
        try {
            const result = await approveSubmission(submissionId, summary.trim() || undefined)
            setApproved(result)
            setConfirming(false)
        } catch (caught) {
            if (caught instanceof AuthApiError && caught.code === "submission_review_incomplete") {
                const raw = caught.context?.unchecked_records
                const unchecked = Array.isArray(raw)
                    ? raw.flatMap((entry) => {
                          if (!entry || typeof entry !== "object") return []
                          const e = entry as Record<string, unknown>
                          return [
                              {
                                  type: typeof e.record_type === "string" ? e.record_type : "record",
                                  ref: typeof e.record_ref === "string" ? e.record_ref : null,
                                  reason: typeof e.reason === "string" ? e.reason : "",
                              },
                          ]
                      })
                    : []
                const count = typeof caught.context?.unchecked_count === "number" ? caught.context.unchecked_count : unchecked.length
                setRefusal({
                    lines: [`${count} required record${count === 1 ? " is" : "s are"} still not checked, so the submission cannot be approved yet.`],
                    unchecked,
                })
            } else if (caught instanceof AuthApiError) {
                setRefusal({ lines: [(caught.code !== undefined ? APPROVE_ERRORS[caught.code] : undefined) ?? caught.message] })
            } else {
                setRefusal({
                    lines: ["The approval may have gone through, but this page could not read the reply. Reload to see the submission's state."],
                })
            }
        } finally {
            setApproving(false)
        }
        await read()
        onChanged()
    }

    if (load.status === "loading") return <p role="status">Loading the approval sample…</p>
    if (load.status === "error") {
        return (
            <p className="auth-error" role="alert">
                {load.message}
            </p>
        )
    }

    const { sample } = load
    const stored = sample.recorded
    const unchecked = sample.required_records.filter((r) => !r.checked)
    const checked = sample.required_records.filter((r) => r.checked)
    const blocked = sample.unchecked_count > 0
    const blockedId = `approve-blocked-${submissionId}`

    function renderRow(record: ApprovalSampleRecord, controls: boolean) {
        const error = rowErrors.get(record.record_id)
        return (
            <li key={`${record.record_type}:${record.record_id}`} className="approval-record">
                <div className="approval-record-line">
                    <span className="review-record-type">{recordTypeGroupLabel(record.record_type, 1)}</span>
                    <ApprovalRecordLink record={record} />
                    <span className="admin-hint">{sampleReasonWords(record.reason)}</span>
                    <span className={record.checked ? "admin-hint" : "severity-warning"}>{checkedBy(record, signedInUserId)}</span>
                    {controls && !record.checked && (
                        <button
                            type="button"
                            disabled={busy.has(record.record_id)}
                            aria-label={`Mark checked: ${recordTypeGroupLabel(record.record_type, 1)} ${record.record_ref ?? ""}`.trim()}
                            onClick={() => void check(record)}
                        >
                            Mark checked
                        </button>
                    )}
                </div>
                {error !== undefined && (
                    <div className="auth-error admin-row-error" role="alert">
                        {error}
                    </div>
                )}
            </li>
        )
    }

    return (
        <section className="card approval-panel" aria-labelledby="approval-panel-title">
            <h2 id="approval-panel-title" className="approval-panel-title">
                {stored ? "Stored sample (recorded at approval)" : "Approve this submission"}
            </h2>
            <p className="admin-hint">
                Submission <span className="data">{sample.submission_ref}</span>
            </p>
            <p>
                <strong>{sampleRuleWords(sample.rule)}</strong>
            </p>
            <p>{approvalRuleSentence(sample)}</p>
            <p>
                {sample.required_count} record{sample.required_count === 1 ? "" : "s"} need{sample.required_count === 1 ? "s" : ""} checking
                {stored ? "." : `, ${sample.unchecked_count} not checked yet.`}
                {sample.unchecked_count === 0 && sample.required_count > 0 && !stored && " Every required record is checked."}
            </p>
            {!stored && (
                <p className="admin-hint">A check made before a record was last flagged does not count. Mark it checked again.</p>
            )}

            {stored ? (
                <ul className="approval-records">{sample.required_records.map((r) => renderRow(r, false))}</ul>
            ) : (
                <>
                    {unchecked.length > 0 && <ul className="approval-records">{unchecked.map((r) => renderRow(r, true))}</ul>}
                    {checked.length > 0 && (
                        <Disclosure summary="Records already checked" count={checked.length}>
                            <ul className="approval-records">{checked.map((r) => renderRow(r, true))}</ul>
                        </Disclosure>
                    )}
                    <div className="approval-actions">
                        <button
                            type="button"
                            aria-disabled={blocked ? "true" : undefined}
                            aria-describedby={blocked ? blockedId : undefined}
                            aria-expanded={confirming}
                            onClick={() => {
                                if (blocked) return
                                setConfirming((open) => !open)
                            }}
                        >
                            Approve submission…
                        </button>
                        {blocked && (
                            <span id={blockedId} className="admin-hint">
                                {sample.unchecked_count} required record{sample.unchecked_count === 1 ? " is" : "s are"} not checked yet. Check them first.
                            </span>
                        )}
                    </div>
                    {confirming && !blocked && (
                        <form
                            className="admin-resolve"
                            onSubmit={(e) => {
                                e.preventDefault()
                                void approve()
                            }}
                        >
                            <label htmlFor="approve-summary">Summary (optional)</label>
                            <textarea id="approve-summary" rows={2} value={summary} onChange={(e) => setSummary(e.target.value)} />
                            <button type="submit" disabled={approving}>
                                Approve
                            </button>
                        </form>
                    )}
                </>
            )}

            {refusal !== null && (
                <div className="auth-error admin-row-error" role="alert">
                    {refusal.lines.map((line) => (
                        <p key={line}>{line}</p>
                    ))}
                    {refusal.unchecked !== undefined && refusal.unchecked.length > 0 && (
                        <ul>
                            {refusal.unchecked.map((u, index) => (
                                <li key={`${u.type}:${u.ref ?? index}`}>
                                    {recordTypeGroupLabel(u.type, 1)} <span className="data">{u.ref ?? "unnamed record"}</span>
                                    {u.reason !== "" && <>: {sampleReasonWords(u.reason)}</>}
                                </li>
                            ))}
                        </ul>
                    )}
                </div>
            )}

            {approved !== null && (
                <div role="status" className="approval-result">
                    <p>
                        <strong>
                            {approved.approved_record_count} record{approved.approved_record_count === 1 ? "" : "s"} approved.
                        </strong>
                    </p>
                    {approved.skipped_records.length > 0 && (
                        <>
                            <p>
                                {approved.skipped_records.length} record{approved.skipped_records.length === 1 ? "" : "s"} left as it was:
                            </p>
                            <ul>
                                {approved.skipped_records.map((s, index) => {
                                    const waits = requiredSourcesRefusal({ required_sources: s.required_sources }).count
                                    return (
                                        <li key={`${s.record_type}:${s.record_ref ?? index}`}>
                                            {recordTypeGroupLabel(s.record_type, 1)} <span className="data">{s.record_ref ?? "unnamed record"}</span>:{" "}
                                            {skippedReasonWords(s.reason)}
                                            {waits > 0 && (
                                                <>
                                                    {" "}
                                                    <WaitingOnMarker count={waits} />
                                                </>
                                            )}
                                        </li>
                                    )
                                })}
                            </ul>
                        </>
                    )}
                    {approved.superseded_records_kept.length > 0 && (
                        <p>
                            {approved.superseded_records_kept.length} approved record
                            {approved.superseded_records_kept.length === 1 ? "" : "s"} of the submission this one supersedes stay approved until deprecated by hand:{" "}
                            {approved.superseded_records_kept.map((k) => k.record_ref ?? k.record_type).join(", ")}.
                        </p>
                    )}
                    {approved.calculations_left_in_place.length > 0 && (
                        <p>
                            {approved.calculations_left_in_place.length} calculation
                            {approved.calculations_left_in_place.length === 1 ? "" : "s"} of the superseded submission stay as they are:{" "}
                            {approved.calculations_left_in_place.map((c) => c.record_ref ?? c.record_type).join(", ")}.
                        </p>
                    )}
                </div>
            )}
        </section>
    )
}
