import { useCallback, useEffect, useRef, useState } from "react"
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom"
import "../auth.css"
import "../admin.css"
import { AuthApiError } from "../api/authApi"
import { listProviders, requestMachineReview } from "../api/machineReviewJobsApi"
import { fetchApprovalRefusals, fetchSubmission, listSubmissionMachineReviewOverview } from "../api/submissionsApi"
import { RequiredSourcesRefusal, WaitingOnMarker } from "../components/RequiredSourcesRefusal"
import { requiredSourcesRefusal } from "../domain/restsOnWording"
import {
    RecordReviewResponseError,
    listRecordReviewEvents,
    listReviewQueue,
    markRecordChecked,
    setRecordReviewStatus,
} from "../api/recordReviewsApi"
import { ReviewRecordSignals } from "../components/ReviewRecordSignals"
import { SubmissionApprovalPanel } from "../components/SubmissionApprovalPanel"
import { SELF_CHECK_WORDS, eventKindWords } from "../domain/reviewSignalWords"
import { spinWord } from "../domain/chemistryFormat"
import { SpeciesFace } from "../components/Formula"
import { ReactionEquation } from "../components/ReactionEquation"
import { facetChips } from "../domain/recordFacets"
import { blockingAvailability, okProviders } from "../domain/machineReviewProviders"
import { adminDate, RECORD_TYPE_OPTIONS, wordLabel, wordsFor } from "../domain/machineReviewWords"
import type { Provider } from "../types/machineReviewJob"
import { MachineReviewStatusLabel } from "../components/MachineReviewStatusLabel"
import {
    recordRoute,
    recordTypeGroupLabel,
    recordTypeHasPage,
} from "../domain/recordRoute"
import { useAuth } from "../hooks/useAuth"
import { ReproducibilityDetailPanel } from "../components/ReproducibilityDetailPanel"
import {
    ALL_STATUSES,
    allowedTransitions,
    statusClass,
    statusLabel,
    statusMeaning,
    type RecordReview,
    type RecordReviewCheck,
    type RecordReviewEvent,
    type RecordReviewStatus,
    type ReviewQueueOrder,
    type ReviewQueueRecord,
    type ReviewQueueSubject,
} from "../types/recordReview"
import { useDocumentTitle } from "../hooks/useDocumentTitle"

/**
 * Record review: every record, and whether a person has judged it.
 *
 * Named "Record review" on screen, not "Review queue", because the two
 * queues differ in what they ASSERT, not in who opens them. This one is
 * about records, the other (`/admin/curator-queue`, shown as
 * "Machine findings") is about what a machine flagged.
 *
 * This is the **authoritative** review axis, and approving is a one-way
 * door for the data even though the review status is not.
 *
 * `_ALLOWED_TRANSITIONS`
 * does permit `approved -> under_review` and `approved -> deprecated`, so
 * the STATUS can be reopened -- but `set_record_review_status` stamps
 * `first_approved_at` only when it is null and CLEARS it nowhere (one
 * writer in `app/`, plus a one-off migration backfill), and the deployed
 * `tckdb_record_is_accepted` is exactly
 * `EXISTS (... WHERE record_type = $1 AND record_id = $2 AND
 * first_approved_at IS NOT NULL)`. So the accepted-science freeze keys off a
 * column that only ever goes from null to set: reopening the review does
 * not thaw the record, and the declared-repair ledger is the only way back.
 *
 * A reviewer is entitled to know that before they click approve, which is
 * why the lede says it rather than only this comment.
 *
 * Approving here changes what
 * a reader is told to trust, which is exactly what Machine findings does
 * not do -- that one triages a machine's advisory findings and endorses
 * nothing. Two queues, two meanings; the lede says which this is,
 * because "review" alone does not.
 *
 * The route is still `/review-queue`, and deliberately so: a rename of
 * the words a reader sees is not a reason to break every bookmark and
 * every link already sent to a curator. The file, the component and the
 * query keys keep their old names for the same reason -- this was a
 * wording defect, not a modelling one.
 *
 * Unlike Machine findings, nothing has to be run to fill this one. A
 * `record_review` row is written for every record by the review-policy
 * write that ends every upload, starting at `not_reviewed`. The default
 * filter is therefore the backlog: everything nobody has looked at.
 *
 * ## Subject grouping
 *
 * A flat, one-row-per-record table would render two
 * corrections on one species as two lines with nothing telling
 * them apart, and say nothing about what the chemistry WAS.
 *
 * This page reads `GET /api/v1/record-reviews/queue`
 * (`listReviewQueue`), which groups every record under the SUBJECT it
 * belongs to -- the species entry or transition-state entry a curator
 * actually judges as one unit, resolved server-side by
 * `app/services/review_queue.py`. Paging counts SUBJECTS, never records,
 * so a page boundary can never fall inside one subject's records. The
 * header reports honest, computed totals (`subject_total`/`record_total`)
 * over the WHOLE filtered backlog, not just the page shown.
 *
 * Within one response, a subject's records are never split across a page
 * boundary. Across separate requests that is NOT a promise that paging is
 * a stable walk: the server recomputes the subject order fresh each call,
 * with no cursor held between them, so a record leaving the filter (being
 * judged) between reading page 1 and asking for page 2 can shift every
 * later subject's position and skip one at the boundary -- the same
 * offset-pagination cost the flat list this replaces already carried, now
 * over subjects instead of rows. See `list_review_queue`'s own docstring.
 *

 * The review ACTION is unchanged: still per record, still routed through
 * `setRecordReviewStatus(recordType, recordId, ...)`. Grouping is a
 * presentation of the same rows, not a new kind of approval -- a
 * collapsed cluster of same-type records (two corrections on one
 * species) expands so each one is still reached and judged individually.
 * A per-subject bulk approve is not offered: it interacts with permanent
 * data freezing and needs its own design.
 */

type LoadState =
    | { status: "loading" }
    | { status: "error"; message: string }
    | {
          status: "ready"
          subjects: ReviewQueueSubject[]
          subjectTotal: number
          recordTotal: number
      }

/** The open transition form, for the one row it belongs to. */
type Draft = { rowId: number; status: RecordReviewStatus; note: string }

/**
 * A refusal, carrying enough to name its record after the row is gone.
 *
 * The commonest refusal is a state conflict -- somebody else moved the
 * record -- and the re-read that follows drops the row out of the
 * default `not_reviewed` view. Keyed only by row id and rendered only
 * inside the table, the message then vanished together with the row: the
 * curator pressed the button, the row disappeared, and nothing was ever
 * said. Carrying the label lets the message survive its row.
 */
type RowError = { message: string; recordLabel: string; sourcesRefusal?: Record<string, unknown> }

const PAGE_LIMIT = 50

/** A stable key for a row: the review row's own id. */
function keyOf(row: RecordReview): number {
    return row.id
}

/** A stable key for a subject: type+ref together, since either alone can repeat. */
function subjectKeyOf(subject: ReviewQueueSubject, index: number): string {
    return subject.subject_type && subject.subject_ref
        ? `${subject.subject_type}:${subject.subject_ref}`
        : `orphan:${index}`
}

/**
 * Every link out of this queue opens in a new tab.
 *
 * This is deliberately against the usual advice, which is that a page
 * should not decide how a link opens. It is made here because the queue is
 * **stateful in a way the URL does not capture**: the page
 * offset, which rows have an open form, which subject blocks are
 * expanded, and -- the one that actually costs work -- a half-typed reason
 * in one of them. Every transition here requires a written reason, so
 * navigating away in the same tab can discard several sentences a curator
 * has just composed, and the browser Back button restores the route
 * without restoring any of it.
 *
 * `rel="noopener noreferrer"` is not optional with `target="_blank"`:
 * without `noopener` the opened page gets a live `window.opener` handle
 * back into this one and can navigate it.
 *
 * The note is for screen reader users, who otherwise get no warning that
 * focus is about to leave for a window they did not ask for. It is read
 * aloud and never seen.
 */
function NewTabNote() {
    return <span className="admin-visually-hidden"> (opens in a new tab)</span>
}

/**
 * The subject block's heading: what the chemistry is. A species entry or transition state is named by its canonical
 * SMILES, never its formula; with no SMILES the name slot holds the record type and a caveat line says so. Species
 * entries add the spin word and the shared facet chips. Any other subject names its record type.
 */
function SubjectHeading({ subject }: { subject: ReviewQueueSubject }) {
    if (subject.subject_type === null || subject.subject_ref === null) {
        return (
            <p className="review-subject-heading admin-absent">
                No record could be found for this review row. It may have
                been deleted after it was queued.
            </p>
        )
    }

    if (subject.subject_type === "species_entry") {
        const effectiveKind = subject.chemistry.species_entry_kind ?? "minimum"
        // `includeState: false` drops the bare "ground state"/"excited
        // state" phrase -- the same opt-out `SpeciesOverviewPage.tsx`'s
        // `EntryCard` already uses for the identical reason: "singlet"
        // (from `spin` below) already says the electronic state is the
        // unremarkable default for nearly every species in the archive,
        // so restating "ground state" next to it on almost every block
        // was noise, not information. Any REAL
        // extra (a term symbol in a recognised shape) still survives
        // `includeState: false` -- see `facetChips`'s own docstring.
        //
        // `facetChips` always leads with a kind chip ("minimum"/"van der
        // Waals complex") -- there is no flag to omit it, because for a
        // van der Waals complex it is real information a reviewer needs.
        // For the ordinary "minimum" case, which is nearly every species,
        // it is exactly the same kind of noise "ground state" was, so it
        // is dropped here at the call site rather than in the shared
        // helper: the first chip is deterministically the kind chip,
        // dropped only when the kind is the unremarkable default.
        const rawChips = facetChips(
            {
                species_entry_kind: effectiveKind,
                electronic_state_kind: subject.chemistry.electronic_state_kind ?? "ground",
                electronic_state_label: subject.chemistry.electronic_state_label,
                term_symbol: subject.chemistry.term_symbol,
                stereo_label: subject.chemistry.stereo_label,
                stereo_descriptor: subject.chemistry.stereo_descriptor,
                stereo_resolution: subject.chemistry.stereo_resolution,
                isotope_key: subject.chemistry.isotope_key,
            },
            { includeState: false },
        )
        const chips = effectiveKind === "minimum" ? rawChips.slice(1) : rawChips
        const spin = spinWord(subject.chemistry.multiplicity)
        return (
            <>
                <h2 className="review-subject-heading">
                    {subject.chemistry.canonical_smiles ? (
                        <SpeciesFace smiles={subject.chemistry.canonical_smiles} />
                    ) : (
                        recordTypeGroupLabel("species_entry", 1)
                    )}
                    {spin && <span className="review-subject-chip">{spin}</span>}
                    {chips.map((chip) => (
                        <span key={chip} className="review-subject-chip">
                            {chip}
                        </span>
                    ))}
                </h2>
                {!subject.chemistry.canonical_smiles && (
                    <p className="review-subject-caveat admin-absent">SMILES not available</p>
                )}
            </>
        )
    }

    if (subject.subject_type === "transition_state_entry") {
        const spin = spinWord(subject.chemistry.multiplicity)
        return (
            <>
                <h2 className="review-subject-heading">
                    Transition state
                    {spin && <span className="review-subject-chip">{spin}</span>}
                </h2>
            </>
        )
    }

    if (subject.subject_type === "reaction_entry" && subject.reaction) {
        // A reaction_entry is not one molecule, so it has no formula --
        // but it has the fact a reviewer actually wants, the equation
        // itself, rather than "Reaction entry rxe_..." alone.
        // `<ReactionEquation>` is the SAME component the reaction
        // entry page renders -- reused, not a second implementation --
        // and `linkParticipants={false}` because every other link in
        // this queue opens in a new tab (see the module docstring on
        // why), and a per-participant in-page navigation link here would
        // be the one exception to that rule.
        //
        // Participants are named by SMILES, like every reaction equation in the app.
        return (
            <h2 className="review-subject-heading">
                <ReactionEquation
                    reactants={subject.reaction.reactants}
                    products={subject.reaction.products}
                    linkParticipants={false}
                />
            </h2>
        )
    }

    return (
        <h2 className="review-subject-heading">
            {recordTypeGroupLabel(subject.subject_type, 1)}
        </h2>
    )
}

/** The subject's own ref, shown quietly -- for citation, not for scanning. */
function SubjectRefLine({ subject }: { subject: ReviewQueueSubject }) {
    if (subject.subject_type === null || subject.subject_ref === null) return null
    const href = recordRoute(subject.subject_type, subject.subject_ref)
    return (
        <p className="review-subject-ref">
            {href ? (
                <Link
                    to={href}
                    className="data"
                    target="_blank"
                    rel="noopener noreferrer"
                >
                    {subject.subject_ref}
                    <NewTabNote />
                </Link>
            ) : (
                <>
                    <span className="data">{subject.subject_ref}</span>{" "}
                    <span className="admin-absent">
                        no page for this record type yet
                    </span>
                </>
            )}
        </p>
    )
}

/**
 * One record's own link, when its type has a page independent of the
 * subject it is nested under (a calculation, a conformer group nested
 * under a species entry, a reaction entry nested under a reaction). Types
 * with no page of their own render no link here -- the subject block's
 * own link already covers "go and look at this", and repeating "cannot be
 * named" or "shown on ..." for every such row is exactly the noise this
 * redesign removes.
 *
 * The one case that looks identical but is not: a `species_entry` or
 * `transition_state_entry` review row is its OWN subject (see
 * `app/services/review_queue.py`), so it is nested inside the very block
 * whose heading already names it. Rendering this link there repeated the
 * exact ref the block's own header and ref line already show, on nearly
 * every species in the queue --
 *
 *     H2O ...   spe_h2o (opens in a new tab)
 *       Thermochemistry           Review...
 *       Species entry  spe_h2o (opens in a new tab)   Review...
 *
 * -- which is the SAME complaint the subject grouping exists to fix,
 * reappearing one level down. `subject` is passed in so this can compare
 * the row against the block it is already inside, rather than only
 * knowing about the row.
 */
function RecordOwnLink({ row, subject }: { row: RecordReview; subject: ReviewQueueSubject }) {
    const isTheSubjectItself =
        row.record_type === subject.subject_type &&
        row.record_public_ref !== null &&
        row.record_public_ref === subject.subject_ref
    if (isTheSubjectItself) return null
    if (!row.record_public_ref) return null
    // A record with no page of its own still names itself, so a curator can match it to the approval panel's list.
    if (!recordTypeHasPage(row.record_type)) return <span className="data review-record-own-link">{row.record_public_ref}</span>
    const href = recordRoute(row.record_type, row.record_public_ref)
    if (href === null) return <span className="data review-record-own-link">{row.record_public_ref}</span>
    return (
        <Link to={href} className="data review-record-own-link" target="_blank" rel="noopener noreferrer">
            {row.record_public_ref}
            <NewTabNote />
        </Link>
    )
}

const isoDate = (value: string) => value.slice(0, 10)

/** Review and first-approval facts of one record row, from the parts the server served. Empty when none is. */
function recordRowMeta(row: RecordReview, signedInUserId: number | null): string[] {
    const parts: string[] = []
    const by = row.reviewed_by === null ? null : row.reviewed_by === signedInUserId ? "you" : "another curator"
    if (row.reviewed_at !== null || by !== null) {
        parts.push(`Reviewed${row.reviewed_at !== null ? ` ${isoDate(row.reviewed_at)}` : ""}${by !== null ? ` by ${by}` : ""}`)
    }
    if (row.first_approved_at !== null) parts.push(`First approved ${isoDate(row.first_approved_at)}`)
    return parts
}

const DEFAULT_STATUS_FILTER: RecordReviewStatus | "all" = "not_reviewed"

/** The status named in `?status=`, or the default when it is absent or not one the queue knows. */
function statusFromAddress(raw: string | null): RecordReviewStatus | "all" {
    if (raw === "all") return "all"
    return ALL_STATUSES.find((s) => s === raw) ?? DEFAULT_STATUS_FILTER
}

/** The order named in `?order=`, or the default when it is absent or not one the queue knows. */
function orderFromAddress(raw: string | null): ReviewQueueOrder {
    return raw === "flagged_first" ? "flagged_first" : "default"
}

/** The submission named in `?submission=`, as the id string the filter holds; empty when absent or not a whole number. */
function submissionFromAddress(raw: string | null): string {
    return raw !== null && /^[1-9][0-9]*$/.test(raw) ? raw : ""
}

/** The submission states the Submission filter lists: those an approval can still act on, and the approved. */
const LISTED_SUBMISSION_STATUSES = ["pending", "precheck_passed", "auto_flagged", "approved"]

/** A record's review history, read when it is opened. */
type History = { status: "loading" } | { status: "error" } | { status: "ready"; events: RecordReviewEvent[] }

/** A status as words; one this build does not know reads as itself with spaces. */
function statusWords(status: string): string {
    return (ALL_STATUSES as readonly string[]).includes(status) ? statusLabel(status as RecordReviewStatus) : status.replaceAll("_", " ")
}

function eventWho(event: RecordReviewEvent, signedInUserId: number | null): string {
    if (event.actor_user_id === null) return "by the system"
    return event.actor_user_id === signedInUserId ? "by you" : "by another curator"
}

export default function ReviewQueuePage() {
    useDocumentTitle("Record review")
    const { state } = useAuth()
    const [searchParams, setSearchParams] = useSearchParams()
    const statusFilter = statusFromAddress(searchParams.get("status"))
    const setStatusFilter = useCallback(
        (next: RecordReviewStatus | "all") => {
            setSearchParams(
                (current) => {
                    const params = new URLSearchParams(current)
                    if (next === DEFAULT_STATUS_FILTER) params.delete("status")
                    else params.set("status", next)
                    return params
                },
                { replace: true },
            )
        },
        [setSearchParams],
    )
    const order = orderFromAddress(searchParams.get("order"))
    const setOrder = useCallback(
        (next: ReviewQueueOrder) => {
            setSearchParams(
                (current) => {
                    const params = new URLSearchParams(current)
                    if (next === "default") params.delete("order")
                    else params.set("order", next)
                    return params
                },
                { replace: true },
            )
        },
        [setSearchParams],
    )
    const submissionFilter = submissionFromAddress(searchParams.get("submission"))
    const setSubmissionFilter = useCallback(
        (next: string) => {
            setSearchParams(
                (current) => {
                    const params = new URLSearchParams(current)
                    if (next === "") params.delete("submission")
                    else params.set("submission", next)
                    return params
                },
                { replace: true },
            )
        },
        [setSearchParams],
    )
    const [offset, setOffset] = useState(0)
    const [recordTypeFilter, setRecordTypeFilter] = useState("")
    const [submissions, setSubmissions] = useState<Array<{ id: number; label: string; status: string | null }>>([])
    // Set once the list above has been read (or has failed), so a submission named in the address that it lacks is looked up.
    const [submissionsRead, setSubmissionsRead] = useState(false)
    const [addressedSubmission, setAddressedSubmission] = useState<{ id: number; label: string; status: string | null } | null>(null)
    // Spoken through an always-mounted polite region: a result that only appears in the page is not announced.
    const [announcement, setAnnouncement] = useState("")
    // Checks made on this page, by review row; and the histories opened, by review row.
    const [checks, setChecks] = useState<ReadonlyMap<number, RecordReviewCheck>>(new Map())
    const [checking, setChecking] = useState<ReadonlySet<number>>(new Set())
    const [histories, setHistories] = useState<ReadonlyMap<number, History>>(new Map())
    // Bumped when a check or a status change may alter the approval sample, so the panel reads it again.
    const [sampleTick, setSampleTick] = useState(0)
    const [load, setLoad] = useState<LoadState>({ status: "loading" })
    const [busy, setBusy] = useState<ReadonlySet<number>>(new Set())
    const [rowErrors, setRowErrors] = useState<ReadonlyMap<number, RowError>>(new Map())
    const [draft, setDraft] = useState<Draft | null>(null)
    const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
    // Rows whose reproducibility detail is open; several may be open at once, and each loads only when opened.
    const [reproOpen, setReproOpen] = useState<ReadonlySet<number>>(new Set())
    // The reviewers on offer, read once and only when a row can be reviewed; `null` until read; a failed read sets `providersFailed`.
    const [providers, setProviders] = useState<Provider[] | null>(null)
    const [providersFailed, setProvidersFailed] = useState(false)
    const [requesting, setRequesting] = useState<ReadonlySet<number>>(new Set())
    const providersRead = useRef(false)
    const navigate = useNavigate()

    const role = state.status === "signed-in" ? state.user.role : null
    const canReview = role === "curator" || role === "admin"
    const isAdmin = role === "admin"

    // The filter as of *now*, for code that resumes after an await: a
    // transition can land after the curator has changed the view, and
    // re-reading under the filter captured when the write started would
    // refresh a list nobody is looking at.
    const filterRef = useRef(statusFilter)
    useEffect(() => {
        filterRef.current = statusFilter
    }, [statusFilter])

    const offsetRef = useRef(offset)
    useEffect(() => {
        offsetRef.current = offset
    }, [offset])

    // The record type and submission as of *now*, for the same reason as the status filter above.
    const orderRef = useRef(order)
    useEffect(() => {
        orderRef.current = order
    }, [order])
    const recordTypeRef = useRef(recordTypeFilter)
    useEffect(() => {
        recordTypeRef.current = recordTypeFilter
    }, [recordTypeFilter])
    const submissionRef = useRef(submissionFilter)
    useEffect(() => {
        submissionRef.current = submissionFilter
    }, [submissionFilter])

    // A refusal is about a row in a view. Change the view and it is no
    // longer about anything the curator is looking at -- left in place it
    // followed them from filter to filter announcing that a row they never
    // saw "is no longer in this view", which is both wrong and unclosable.
    useEffect(() => {
        setRowErrors(new Map())
    }, [statusFilter, offset, recordTypeFilter, submissionFilter, order])

    // Records the approval plan of the chosen submission would leave unapproved for want of sources, by type and ref.
    const [planWaits, setPlanWaits] = useState<ReadonlyMap<string, number>>(new Map())
    // Bumped after a status is saved, so the markers are re-read against the approvals just made.
    const [planTick, setPlanTick] = useState(0)
    useEffect(() => {
        setPlanWaits(new Map())
    }, [submissionFilter])
    useEffect(() => {
        const id = Number(submissionFilter)
        if (!canReview || !submissionFilter || !Number.isInteger(id)) return
        let live = true
        fetchApprovalRefusals(id)
            .then((refusals) => {
                if (!live) return
                const waits = new Map<string, number>()
                for (const entry of refusals) {
                    if (entry.reason !== "required_sources_not_approved" || entry.record_ref === null) continue
                    const count = requiredSourcesRefusal({ required_sources: entry.required_sources }).count
                    if (count > 0) waits.set(`${entry.record_type}:${entry.record_ref}`, count)
                }
                setPlanWaits(waits)
            })
            .catch(() => {})
        return () => {
            live = false
        }
    }, [canReview, submissionFilter, planTick])

    const requestSeq = useRef(0)

    const refresh = useCallback(async () => {
        setLoad({ status: "loading" })
        const seq = (requestSeq.current += 1)
        const current = filterRef.current
        try {
            const page = await listReviewQueue({
                ...(current === "all" ? {} : { status: current }),
                ...(recordTypeRef.current ? { recordType: recordTypeRef.current } : {}),
                ...(submissionRef.current ? { submissionId: Number(submissionRef.current) } : {}),
                order: orderRef.current,
                limit: PAGE_LIMIT,
                offset: offsetRef.current,
            })
            if (seq !== requestSeq.current) return
            setLoad({
                status: "ready",
                subjects: page.subjects,
                subjectTotal: page.subject_total,
                recordTotal: page.record_total,
            })
        } catch (caught) {
            if (seq !== requestSeq.current) return
            setLoad({
                status: "error",
                message:
                    caught instanceof AuthApiError
                        ? caught.message
                        : "Could not load the record review list.",
            })
        }
    }, [])

    useEffect(() => {
        if (canReview) void refresh()
    }, [canReview, refresh, statusFilter, offset, recordTypeFilter, submissionFilter, order])

    // The 200 newest submissions an approval can act on, or already has, for the Submission filter. A failure leaves the filter empty.
    useEffect(() => {
        if (!canReview) return
        let live = true
        listSubmissionMachineReviewOverview({ statuses: LISTED_SUBMISSION_STATUSES, limit: 200 })
            .then((page) => {
                if (!live) return
                setSubmissions(page.items.map((x) => ({ id: x.id, label: `${x.public_ref} · ${adminDate(x.submitted_at)}`, status: x.status })))
                setSubmissionsRead(true)
            })
            .catch(() => live && setSubmissionsRead(true))
        return () => {
            live = false
        }
    }, [canReview])

    // A submission named in the address that the list above does not hold is looked up, so the filter can show it.
    useEffect(() => {
        const id = Number(submissionFilter)
        if (!canReview || !submissionsRead || submissionFilter === "" || submissions.some((x) => x.id === id)) return
        let live = true
        fetchSubmission(id)
            .then((found) => live && setAddressedSubmission({ id, label: found.public_ref, status: found.status }))
            .catch(() => live && setAddressedSubmission({ id, label: "this submission (not in the list)", status: null }))
        return () => {
            live = false
        }
    }, [canReview, submissionsRead, submissionFilter, submissions])

    const anyReviewable =
        load.status === "ready" && load.subjects.some((subject) => subject.records.some((r) => r.submission_id !== null))
    useEffect(() => {
        if (!canReview || !anyReviewable || providersRead.current) return
        providersRead.current = true
        listProviders().then(setProviders, () => setProvidersFailed(true))
    }, [canReview, anyReviewable])

    if (state.status === "loading") {
        return (
            <section className="admin-page">
                <h1>Record review</h1>
                <p role="status">Checking your account…</p>
            </section>
        )
    }
    if (state.status === "unreachable") {
        return (
            <section className="admin-page">
                <h1>Record review</h1>
                <p className="auth-error" role="alert">
                    The archive could not be reached, so your account could not be
                    checked. This is not a sign that you are signed out.
                </p>
            </section>
        )
    }
    if (state.status === "signed-out") return <Navigate to="/login" replace />
    if (!canReview) {
        return (
            <section className="admin-page">
                <h1>Record review</h1>
                <p className="auth-error" role="alert">
                    This queue is for curators. Reviewing a record changes what every
                    reader is told to trust about it.
                </p>
            </section>
        )
    }

    function setRowError(rowId: number, error: RowError | null) {
        setRowErrors((current) => {
            const next = new Map(current)
            if (error === null) next.delete(rowId)
            else next.set(rowId, error)
            return next
        })
    }

    /**
     * How to name a record in a message that may outlive its row.
     *
     * Falls back to the container before giving up. "applied_energy_correction
     * (unnamed)" does not identify which row it refers to when several
     * correction rows are on a page. "applied_energy_correction on spc_..." does.
     */
    /** A record as spoken in an announcement: its kind and its name. */
    function spoken(row: RecordReview): string {
        const kind = recordTypeGroupLabel(row.record_type, 1)
        if (row.record_public_ref) return `${kind} ${row.record_public_ref}`
        return row.container_ref ? `${kind} on ${row.container_ref}` : kind
    }

    function labelOf(row: RecordReview): string {
        if (row.record_public_ref) return row.record_public_ref
        if (row.container_ref) return `${row.record_type} on ${row.container_ref}`
        return `${row.record_type} (unnamed)`
    }

    /**
     * The transitions this curator can actually perform on this row.
     *
     * "approved" is dropped when the server says the reader may not approve
     * the row (`actor_may_approve === false`); null leaves it offered.
     */
    function offeredTransitions(row: RecordReview): readonly RecordReviewStatus[] {
        const all = allowedTransitions(row.status)
        return row.actor_may_approve === false ? all.filter((s) => s !== "approved") : all
    }

    /** Open the transition form for one row, or shut it. Always starts blank. */
    function toggleDraft(row: RecordReview) {
        const rowId = keyOf(row)
        const first = offeredTransitions(row)[0]
        setDraft((current) =>
            current?.rowId === rowId || first === undefined
                ? null
                : { rowId, status: first, note: "" },
        )
    }

    /**
     * Whether a record's own status is worth printing next to it.
     *
     * Under a specific filter every record on screen already carries that
     * status -- the server filtered by it -- so repeating the word next to
     * every one of them says nothing "Showing: {filter}" above did not
     * already say, fifteen times on a five-subject page and hundreds
     * across a real backlog. Under "all" a status IS the information, so
     * it always shows there.
     */
    function showStatusFor(status: RecordReviewStatus): boolean {
        return statusFilter === "all" || status !== statusFilter
    }

    function toggleRepro(rowId: number) {
        setReproOpen((current) => {
            const next = new Set(current)
            if (!next.delete(rowId)) next.add(rowId)
            return next
        })
    }

    function toggleExpanded(groupKey: string) {
        setExpanded((current) => {
            const next = new Set(current)
            if (next.has(groupKey)) next.delete(groupKey)
            else next.add(groupKey)
            return next
        })
    }

    async function submit(row: RecordReview, draftNow: Draft) {
        const rowId = keyOf(row)
        setBusy((current) => new Set(current).add(rowId))
        setRowError(rowId, null)
        try {
            await setRecordReviewStatus({
                recordType: row.record_type,
                recordId: row.record_id,
                status: draftNow.status,
                note: draftNow.note.trim() || undefined,
            })
            setDraft((current) => (current?.rowId === rowId ? null : current))
            setPlanTick((tick) => tick + 1)
            setSampleTick((tick) => tick + 1)
            await refresh()
        } catch (caught) {
            const saved = caught instanceof RecordReviewResponseError
            const unapprovedSources = caught instanceof AuthApiError && caught.code === "required_sources_not_approved"
            setRowError(rowId, {
                message:
                    saved || caught instanceof AuthApiError
                        ? caught.message
                        : "That did not go through. Nothing was changed.",
                recordLabel: labelOf(row),
                ...(unapprovedSources ? { sourcesRefusal: caught.context ?? {} } : {}),
            })
            if (saved) {
                setDraft((current) => (current?.rowId === rowId ? null : current))
                setPlanTick((tick) => tick + 1)
                setSampleTick((tick) => tick + 1)
            }
            // A refusal is usually a disallowed transition or a
            // self-approval block, both of which mean the row on screen
            // may already disagree with the server. Re-read rather than
            // leave a stale status under a live control.
            await refresh()
        } finally {
            setBusy((current) => {
                const next = new Set(current)
                next.delete(rowId)
                return next
            })
        }
    }

    /** Mark one record checked. The record's status is untouched; the approval panel reads its sample again. */
    async function checkRecord(row: ReviewQueueRecord) {
        const rowId = keyOf(row)
        setChecking((current) => new Set(current).add(rowId))
        setRowError(rowId, null)
        setAnnouncement("")
        try {
            const done = await markRecordChecked({ recordType: row.record_type, recordId: row.record_id })
            setChecks((current) => new Map(current).set(rowId, done))
            setAnnouncement(`${spoken(row)} marked checked.`)
        } catch (caught) {
            const saved = caught instanceof RecordReviewResponseError
            setRowError(rowId, {
                message:
                    caught instanceof AuthApiError
                        ? (caught.code === "record_self_check" ? SELF_CHECK_WORDS : caught.message)
                        : saved
                          ? caught.message
                          : "That did not go through. Nothing was changed.",
                recordLabel: labelOf(row),
            })
        } finally {
            setChecking((current) => {
                const next = new Set(current)
                next.delete(rowId)
                return next
            })
        }
        setSampleTick((tick) => tick + 1)
        if (histories.has(rowId)) void loadHistory(row, false)
    }

    async function loadHistory(row: ReviewQueueRecord, announce: boolean) {
        const rowId = keyOf(row)
        try {
            const events = await listRecordReviewEvents({ recordType: row.record_type, recordId: row.record_id })
            setHistories((current) => (current.has(rowId) ? new Map(current).set(rowId, { status: "ready", events }) : current))
            if (announce) {
                setAnnouncement(
                    events.length === 0
                        ? `${spoken(row)}: no review events are recorded yet.`
                        : `${spoken(row)}: review history loaded, ${events.length} event${events.length === 1 ? "" : "s"}.`,
                )
            }
        } catch {
            setHistories((current) => (current.has(rowId) ? new Map(current).set(rowId, { status: "error" }) : current))
            if (announce) setAnnouncement(`${spoken(row)}: the review history could not be read.`)
        }
    }

    /** Open or close one record's review history; it is read only when opened. */
    function toggleHistory(row: ReviewQueueRecord) {
        const rowId = keyOf(row)
        if (histories.has(rowId)) {
            setHistories((current) => {
                const next = new Map(current)
                next.delete(rowId)
                return next
            })
            return
        }
        setHistories((current) => new Map(current).set(rowId, { status: "loading" }))
        setAnnouncement("")
        void loadHistory(row, true)
    }

    function goToReview(submissionId: number) {
        void navigate(`/admin/machine-review-inspection?submission=${submissionId}`)
    }

    async function requestReview(row: ReviewQueueRecord, submissionId: number, providerKey: string) {
        const rowId = keyOf(row)
        setRequesting((current) => new Set(current).add(rowId))
        setRowError(rowId, null)
        try {
            await requestMachineReview(submissionId, providerKey)
            goToReview(submissionId)
        } catch (caught) {
            setRowError(rowId, {
                message: caught instanceof AuthApiError ? `The review could not be requested: ${caught.message}` : "The review could not be requested.",
                recordLabel: labelOf(row),
            })
        } finally {
            setRequesting((current) => {
                const next = new Set(current)
                next.delete(rowId)
                return next
            })
        }
    }

    /** The row's "Request machine review" action: a request, a way to choose a reviewer, or a reason it is not offered. */
    function renderRequestReview(row: ReviewQueueRecord) {
        const rowId = keyOf(row)
        const reasonId = `request-review-reason-${rowId}`
        const ok = providers === null ? [] : okProviders(providers)
        let reason: string | null = null
        if (row.submission_id === null) reason = "This record is not linked to a submission"
        else if (providersFailed) reason = "The reviewers on offer could not be read"
        else if (providers === null) reason = null
        else if (ok.length === 0) {
            const why = blockingAvailability(providers)
            if (why === null) reason = "No reviewer is available"
            else {
                const words = wordsFor("availability", why)
                reason = words.meaning !== "" ? words.meaning : words.label.charAt(0).toUpperCase() + words.label.slice(1)
            }
        }
        if (row.submission_id !== null && ok.length > 1) {
            return (
                <Link to={`/admin/machine-review-inspection?submission=${row.submission_id}`} aria-describedby={`review-record-${rowId}`}>
                    Choose a reviewer…
                </Link>
            )
        }
        const submissionId = row.submission_id
        const unavailable = reason !== null || providers === null || requesting.has(rowId)
        return (
            <>
                <button
                    type="button"
                    aria-disabled={unavailable ? "true" : undefined}
                    aria-describedby={reason !== null ? `review-record-${rowId} ${reasonId}` : `review-record-${rowId}`}
                    onClick={() => {
                        if (unavailable || submissionId === null || ok.length !== 1) return
                        void requestReview(row, submissionId, ok[0].provider_key)
                    }}
                >
                    Request machine review
                </button>
                {reason !== null && (
                    <span id={reasonId} className="admin-hint">
                        {reason}
                    </span>
                )}
            </>
        )
    }

    /**
     * The record's latest machine review, in a line. Nothing for a record that was never reviewed. The curator task
     * link goes to the admin-only queue, so a curator is told who handles them instead.
     */
    function renderMachineFindings(row: ReviewQueueRecord) {
        const mf = row.machine_findings
        if (mf === null || mf.status === "not_run") return null
        return (
            <span className="review-machine-findings">
                {mf.status === "machine_review_failed" ? (
                    <span className="admin-absent">machine review failed</span>
                ) : (
                    <>
                        <MachineReviewStatusLabel status={mf.status} />
                        {mf.highest_severity ? <> · {wordLabel("severity", mf.highest_severity)}</> : null}
                        {" · "}
                        {mf.findings_count} finding{mf.findings_count === 1 ? "" : "s"}
                    </>
                )}
                {mf.open_task_count > 0 &&
                    (isAdmin ? (
                        <>
                            {" · "}
                            <Link
                                to={`/admin/curator-queue?state=open&record_type=${encodeURIComponent(row.record_type)}&record=${row.record_id}`}
                                target="_blank"
                                rel="noopener noreferrer"
                            >
                                {mf.open_task_count} open machine-finding task{mf.open_task_count === 1 ? "" : "s"}
                                <NewTabNote />
                            </Link>
                        </>
                    ) : (
                        <>
                            {" · "}
                            {mf.open_task_count} open machine-finding task{mf.open_task_count === 1 ? "" : "s"} (handled by
                            administrators)
                        </>
                    ))}
            </span>
        )
    }

    /** One record's status + action, whether shown alone or inside an expanded group. */
    function renderRecordRow(row: ReviewQueueRecord, subject: ReviewQueueSubject) {
        const rowId = keyOf(row)
        const rowBusy = busy.has(rowId)
        const options = offeredTransitions(row)
        // What the form will actually send. A re-read can change a row's
        // status under an open form, leaving the held choice no longer
        // among the options -- and a controlled <select> whose value
        // matches nothing displays the FIRST option. The select then
        // showed one state, the hint described it, and submitting sent a
        // third. Deriving all three from one value removes the
        // disagreement rather than papering it.
        const chosen =
            draft?.rowId === rowId && options.includes(draft.status)
                ? draft.status
                : options[0]
        const canSubmit = chosen !== undefined
        const cls = statusClass(row.status)
        const signedInUserId = state.status === "signed-in" ? state.user.id : null
        const meta = recordRowMeta(row, signedInUserId)
        const checkRefused = row.actor_may_approve === false
        const checkHintId = `check-hint-${rowId}`
        return (
            <li key={rowId} className="review-record-row">
                <div className="review-record-row-line">
                    <div className="review-record-row-left" id={`review-record-${rowId}`}>
                        <span className="review-record-type">
                            {recordTypeGroupLabel(row.record_type, 1)}
                        </span>
                        <RecordOwnLink row={row} subject={subject} />
                        {renderMachineFindings(row)}
                        {checks.has(rowId) && (
                            <span className="review-record-note">
                                Checked {isoDate(checks.get(rowId)!.checked_at)}
                                {checks.get(rowId)!.checked_by === signedInUserId ? " by you" : " by another curator"}
                            </span>
                        )}
                        {row.record_public_ref !== null && planWaits.has(`${row.record_type}:${row.record_public_ref}`) && (
                            <WaitingOnMarker count={planWaits.get(`${row.record_type}:${row.record_public_ref}`) ?? 0} />
                        )}
                        {row.note && (
                            <span className="review-record-note">{row.note}</span>
                        )}
                        {meta.length > 0 && (
                            <span className="review-record-note">{meta.join(" · ")}</span>
                        )}
                        <ReviewRecordSignals record={row} />
                    </div>
                    <div className="review-record-row-right">
                        {/* Dropped when it just repeats the active filter --
                            "not reviewed" fifteen times on a five-subject
                            page under the default filter said nothing a
                            reader did not already know from "Showing: not
                            reviewed" above. Shown in full under "all",
                            where a status IS the information. */}
                        {showStatusFor(row.status) && (
                            <span className={cls ?? undefined}>{statusLabel(row.status)}</span>
                        )}
                        <button
                            type="button"
                            aria-expanded={reproOpen.has(rowId)}
                            aria-controls={reproOpen.has(rowId) ? `repro-${rowId}` : undefined}
                            aria-describedby={`review-record-${rowId}`}
                            onClick={() => toggleRepro(rowId)}
                        >
                            Reproducibility…
                        </button>
                        {renderRequestReview(row)}
                        <button
                            type="button"
                            aria-disabled={checkRefused || checking.has(rowId) ? "true" : undefined}
                            aria-describedby={checkRefused ? `review-record-${rowId} ${checkHintId}` : `review-record-${rowId}`}
                            onClick={() => {
                                if (checkRefused || checking.has(rowId)) return
                                void checkRecord(row)
                            }}
                        >
                            Mark checked
                        </button>
                        {checkRefused && (
                            <span id={checkHintId} className="admin-hint">
                                You deposited this record; another curator must check it
                            </span>
                        )}
                        <button
                            type="button"
                            aria-expanded={histories.has(rowId)}
                            aria-controls={histories.has(rowId) ? `history-${rowId}` : undefined}
                            aria-describedby={`review-record-${rowId}`}
                            onClick={() => toggleHistory(row)}
                        >
                            History…
                        </button>
                        {options.length > 0 ? (
                            <button
                                type="button"
                                disabled={rowBusy}
                                aria-expanded={draft?.rowId === rowId}
                                aria-controls={`review-form-${rowId}`}
                                onClick={() => toggleDraft(row)}
                            >
                                Review…
                            </button>
                        ) : (
                            <span className="admin-absent">no transition available</span>
                        )}
                    </div>
                </div>
                {rowErrors.has(rowId) && (
                    <div className="auth-error admin-row-error" role="alert">
                        {rowErrors.get(rowId)?.sourcesRefusal ? (
                            <RequiredSourcesRefusal context={rowErrors.get(rowId)?.sourcesRefusal} />
                        ) : (
                            rowErrors.get(rowId)?.message
                        )}
                    </div>
                )}
                {reproOpen.has(rowId) && (
                    <div id={`repro-${rowId}`} className="review-repro-panel">
                        <ReproducibilityDetailPanel
                            recordType={row.record_type}
                            recordHandle={row.record_public_ref ?? String(row.record_id)}
                            recordLabel={`the ${recordTypeGroupLabel(row.record_type, 1).toLowerCase()} record${row.record_public_ref ? ` ${row.record_public_ref}` : ""}`}
                            idBase={`row-${rowId}`}
                        />
                    </div>
                )}
                {histories.has(rowId) && (
                    <div id={`history-${rowId}`} className="review-repro-panel">
                        {(() => {
                            const history = histories.get(rowId)
                            if (history === undefined || history.status === "loading") return <p role="status">Loading the history…</p>
                            if (history.status === "error") return <p className="auth-error" role="alert">The review history could not be read.</p>
                            if (history.events.length === 0) return <p className="admin-hint">No review events are recorded for this record yet.</p>
                            return (
                                <ul className="review-history">
                                    {history.events.map((event, index) => (
                                        <li key={index}>
                                            <strong>{eventKindWords(event.event_kind)}</strong>
                                            {event.to_status !== null && (
                                                <>
                                                    {": "}
                                                    {event.from_status !== null
                                                        ? `${statusWords(event.from_status)} to ${statusWords(event.to_status)}`
                                                        : statusWords(event.to_status)}
                                                </>
                                            )}
                                            <span className="admin-hint">
                                                {" · "}
                                                {adminDate(event.created_at)} {eventWho(event, signedInUserId)}
                                            </span>
                                            {event.note !== null && <span className="review-record-note"> · Note: {event.note}</span>}
                                        </li>
                                    ))}
                                </ul>
                            )
                        })()}
                    </div>
                )}
                {draft?.rowId === rowId && canSubmit && (
                    <form
                        id={`review-form-${rowId}`}
                        className="admin-resolve"
                        onSubmit={(e) => {
                            e.preventDefault()
                            void submit(row, { ...draft, status: chosen })
                        }}
                    >
                        <label htmlFor={`st-${rowId}`}>New review state</label>
                        <select
                            id={`st-${rowId}`}
                            className="admin-role-select"
                            value={chosen}
                            onChange={(e) =>
                                setDraft({
                                    ...draft,
                                    status: e.target.value as RecordReviewStatus,
                                })
                            }
                        >
                            {options.map((s) => (
                                <option key={s} value={s}>
                                    {statusLabel(s)}
                                </option>
                            ))}
                        </select>
                        <p className="admin-hint">{statusMeaning(chosen)}</p>
                        <label htmlFor={`note-${rowId}`}>Why (required)</label>
                        <textarea
                            id={`note-${rowId}`}
                            value={draft.note}
                            rows={2}
                            onChange={(e) =>
                                setDraft({ ...draft, note: e.target.value })
                            }
                        />
                        <button
                            type="submit"
                            disabled={draft.note.trim().length === 0 || rowBusy}
                        >
                            Record this judgement
                        </button>
                    </form>
                )}
            </li>
        )
    }

    /**
     * Records of one type under one subject, collapsed to a count when
     * there is more than one (defect #2: two corrections on one species
     * rendering as an unexplained duplicate). The collapsed line still
     * expands to every individual record's own status and Review action
     * -- a per-subject bulk approve is explicitly NOT this.
     */
    function renderRecordGroup(
        groupKey: string,
        recordType: string,
        rows: ReviewQueueRecord[],
        subject: ReviewQueueSubject,
    ) {
        if (rows.length === 1) return renderRecordRow(rows[0], subject)

        const statuses = new Set(rows.map((r) => r.status))
        const uniformStatus = statuses.size === 1 ? [...statuses][0] : null
        const isExpanded = expanded.has(groupKey)
        return (
            <li key={groupKey} className="review-record-group">
                <div className="review-record-group-summary">
                    <span className="review-record-type">
                        {recordTypeGroupLabel(recordType, rows.length)}
                    </span>
                    <span className="review-record-count">{rows.length}</span>
                    {rows.some((r) => (r.machine_findings?.open_task_count ?? 0) > 0) && (
                        <span className="review-machine-findings">
                            <span aria-hidden="true">&middot; </span>
                            <span className="admin-visually-hidden">records, </span>
                            {rows.filter((r) => (r.machine_findings?.open_task_count ?? 0) > 0).length} with open
                            machine-finding tasks
                        </span>
                    )}
                    {rows.some((r) => r.flagged) && (
                        <span className="flag-marker">{rows.filter((r) => r.flagged).length} flagged</span>
                    )}
                    {uniformStatus ? (
                        showStatusFor(uniformStatus) && (
                            <span className={statusClass(uniformStatus) ?? undefined}>
                                {statusLabel(uniformStatus)}
                            </span>
                        )
                    ) : (
                        // Mixed only arises under "all" (a specific filter
                        // already narrows every grouped record to one
                        // status server-side), where a status is always
                        // worth showing -- so this is never suppressed.
                        <span className="admin-absent">mixed review state</span>
                    )}
                    <button
                        type="button"
                        aria-expanded={isExpanded}
                        onClick={() => toggleExpanded(groupKey)}
                    >
                        {isExpanded ? "Hide records" : `Show ${rows.length} records`}
                    </button>
                </div>
                {isExpanded && (
                    <ul className="review-record-group-detail">
                        {rows.map((row) => renderRecordRow(row, subject))}
                    </ul>
                )}
            </li>
        )
    }

    function renderSubject(subject: ReviewQueueSubject, index: number) {
        const subjectKey = subjectKeyOf(subject, index)
        // Group this subject's own records by type, preserving the order
        // the server returned them in (newest-first).
        const groups = new Map<string, ReviewQueueRecord[]>()
        for (const row of subject.records) {
            const existing = groups.get(row.record_type)
            if (existing) existing.push(row)
            else groups.set(row.record_type, [row])
        }
        return (
            <section key={subjectKey} className="card review-subject">
                <SubjectHeading subject={subject} />
                <SubjectRefLine subject={subject} />
                <ul className="review-subject-records">
                    {[...groups.entries()].map(([recordType, rows]) =>
                        renderRecordGroup(`${subjectKey}:${recordType}`, recordType, rows, subject),
                    )}
                </ul>
            </section>
        )
    }

    const submissionOptions =
        addressedSubmission !== null &&
        String(addressedSubmission.id) === submissionFilter &&
        !submissions.some((x) => x.id === addressedSubmission.id)
            ? [addressedSubmission, ...submissions]
            : submissions

    const resultText =
        load.status !== "ready"
            ? ""
            : load.subjects.length === 0
              ? offset > 0
                  ? order === "flagged_first"
                      ? "Nothing further on. Go back for the earlier subjects."
                      : "Nothing older than this. Go back for the newer subjects."
                  : recordTypeFilter !== "" || submissionFilter !== ""
                    ? "No records match these filters."
                    : statusFilter === "not_reviewed"
                      ? "Nothing is waiting. Every record has been looked at."
                      : "No records match this filter."
              : `${load.recordTotal} record${load.recordTotal === 1 ? "" : "s"}${
                    statusFilter === "not_reviewed" ? " awaiting review" : ""
                }, ${load.subjectTotal} subject${load.subjectTotal === 1 ? "" : "s"}${
                    offset > 0 ? ` (showing subjects ${offset + 1}-${offset + load.subjects.length})` : ""
                }`

    return (
        <section className="admin-page">
            <h1>Record review</h1>
            <p className="admin-lede">
                Every record in the archive, and whether a human has vouched for it.
                A review row exists for each one from the moment it is deposited, so
                this list needs nothing run to fill it. Approving here is{" "}
                <strong>authoritative, and permanent in its effect on the data</strong>:
                it changes what every reader is told to trust, and it makes the
                record immutable. Moving the review back to under review
                afterwards does not make it editable again. That is what{" "}
                {isAdmin ? <Link to="/admin/curator-queue">Machine findings</Link> : "Machine findings"} is not: it
                triages what an automated reviewer raised, and endorses nothing.
                Records are grouped below by the species or transition state they
                belong to; reviewing still happens one record at a time.
            </p>

            <div className="admin-filters">
                <div className="admin-filter">
                <label htmlFor="review-filter">Showing</label>{" "}
                <select
                    id="review-filter"
                    className="admin-role-select"
                    value={statusFilter}
                    onChange={(e) => {
                        // Back to the first page: an offset carried over
                        // from a longer view lands mid-way through a
                        // shorter one, showing a curator page three of a
                        // two-page list and calling it empty.
                        setOffset(0)
                        setStatusFilter(e.target.value as RecordReviewStatus | "all")
                    }}
                >
                    <option value="all">every record</option>
                    {ALL_STATUSES.map((s) => (
                        <option key={s} value={s}>
                            {statusLabel(s)}
                        </option>
                    ))}
                </select>
                </div>
                <div className="admin-filter">
                <label htmlFor="review-record-type">Record type</label>{" "}
                <select
                    id="review-record-type"
                    className="admin-role-select"
                    value={recordTypeFilter}
                    onChange={(e) => {
                        setOffset(0)
                        setRecordTypeFilter(e.target.value)
                    }}
                >
                    <option value="">any record type</option>
                    {RECORD_TYPE_OPTIONS.map((o) => (
                        <option key={o.value} value={o.value}>{o.label}</option>
                    ))}
                </select>
                </div>
                <div className="admin-filter">
                <label htmlFor="review-submission">Submission</label>{" "}
                <select
                    id="review-submission"
                    className="admin-role-select"
                    value={submissionFilter}
                    onChange={(e) => {
                        setOffset(0)
                        setSubmissionFilter(e.target.value)
                    }}
                >
                    <option value="">any submission</option>
                    {submissionOptions.map((x) => (
                        <option key={x.id} value={String(x.id)}>{x.label}</option>
                    ))}
                </select>
                </div>
                <div className="admin-filter">
                <label htmlFor="review-order">Order</label>{" "}
                <select
                    id="review-order"
                    className="admin-role-select"
                    value={order}
                    onChange={(e) => {
                        setOffset(0)
                        setOrder(orderFromAddress(e.target.value))
                    }}
                >
                    <option value="default">newest first</option>
                    <option value="flagged_first">flagged first</option>
                </select>
                </div>
            </div>

            {submissionFilter !== "" && (
                <SubmissionApprovalPanel
                    submissionId={Number(submissionFilter)}
                    submissionStatus={submissionOptions.find((x) => x.id === Number(submissionFilter))?.status ?? null}
                    tick={sampleTick}
                    signedInUserId={state.status === "signed-in" ? state.user.id : null}
                    onChanged={() => {
                        setPlanTick((tick) => tick + 1)
                        void refresh()
                    }}
                />
            )}

            <p aria-live="polite" aria-atomic="true" className="admin-visually-hidden">
                {announcement}
            </p>

            {/* Always mounted, so a count that arrives after a filter change is announced. */}
            <p
                role="status"
                className={!resultText ? "admin-visually-hidden" : load.status === "ready" && load.subjects.length > 0 ? "admin-count" : undefined}
            >
                {resultText}
            </p>

            {load.status === "loading" && <p role="status">Loading the queue…</p>}
            {load.status === "error" && (
                <p className="auth-error" role="alert">
                    {load.message}
                </p>
            )}

            {load.status === "ready" &&
                [...rowErrors.entries()]
                    .filter(
                        ([rowId]) =>
                            !load.subjects.some((s) =>
                                s.records.some((r) => keyOf(r) === rowId),
                            ),
                    )
                    .map(([rowId, error]) => (
                        // The row this refusal was about is no longer in
                        // view -- almost always because the re-read that
                        // followed found somebody else had moved it out of
                        // this filter. Saying nothing here is how a curator
                        // presses a button, watches a row vanish, and never
                        // learns why.
                        <div key={rowId} className="auth-error" role="alert">
                            {error.recordLabel}:{" "}
                            {error.sourcesRefusal ? <RequiredSourcesRefusal context={error.sourcesRefusal} /> : error.message}{" "}
                            It is no longer in this view.
                        </div>
                    ))}


            {load.status === "ready" && load.subjects.length > 0 && (
                <>
                    {load.subjects.map((subject, index) => renderSubject(subject, index))}
                </>
            )}

            {load.status === "ready" &&
                (load.subjects.length > 0 || offset > 0) && (
                    <div className="admin-paging">
                        <button
                            type="button"
                            disabled={offset === 0}
                            onClick={() => setOffset(Math.max(0, offset - PAGE_LIMIT))}
                        >
                            {order === "flagged_first" ? "Previous" : "Newer"}
                        </button>{" "}
                        <button
                            type="button"
                            disabled={offset + PAGE_LIMIT >= load.subjectTotal}
                            onClick={() => setOffset(offset + PAGE_LIMIT)}
                        >
                            {order === "flagged_first" ? "Next" : "Older"}
                        </button>
                    </div>
                )}
        </section>
    )
}
