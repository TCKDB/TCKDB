import { useEffect, useState, type ReactNode } from "react"
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom"
import "../browse.css"
import {
    BROWSE_KIND_CONTENT,
    BROWSE_KIND_LABELS,
    BROWSE_KIND_PATHS,
    RELATED_BROWSE_KIND,
    DEFAULT_BROWSE_KIND,
    EMPTY_BROWSE_FILTERS,
    browseKindForPath,
    clearInapplicableFilters,
    hasActiveFilters,
    isBrowseKind,
    seedFiltersFromUrl,
} from "../api/browseApi"
import { loadBrowseReference, referenceBrowseRef, type BrowseFilters, type BrowseKind, type BrowseResult } from "../api/browseApi"
import { BrowseFilterForm } from "../components/BrowseFilterForm"
import { PageShell } from "../components/PageShell"
import { ReferenceTier } from "../components/ReferenceTier"
import { WithoutDataLine } from "../components/WithoutDataLine"
import type { WithoutDataEcho } from "../api/listEnvelope"
import { ReactionBrowseRow } from "../components/ReactionBrowseRow"
import { SpeciesBrowseRow } from "../components/SpeciesBrowseRow"
import { TransitionStateBrowseRow } from "../components/TransitionStateBrowseRow"
import { archiveEmptyMessage, filteredEmptyMessage, pagedPastEndMessage, referenceOnlyEmptyMessage, withoutDataOnlyEmptyMessage } from "../domain/browseEmptyState"
import { formatWaitSeconds } from "../domain/rateLimitFormat"
import type { BrowseState } from "../hooks/useBrowse"
import { useAnnounce } from "../hooks/useAnnounce"
import { useBrowse } from "../hooks/useBrowse"
import { useDocumentTitle } from "../hooks/useDocumentTitle"
import { NARROW_QUERY, useMediaQuery } from "../hooks/useMediaQuery"

const PAGE_SIZE = 20
const WITHOUT_DATA_PARAM = "include_without_data"

/**
 * The archive index: /species/browse and /transition-states/browse have
 * always existed on the backend (composition filters included) with no UI
 * ever calling them -- this page is that UI, not a new capability.
 */
/** How many filters differ from the empty form: what the phone "Filters" summary counts. */
function countActiveFilters(filters: BrowseFilters): number {
    return (Object.keys(EMPTY_BROWSE_FILTERS) as (keyof BrowseFilters)[]).filter((key) => filters[key] !== EMPTY_BROWSE_FILTERS[key]).length
}

export default function BrowsePage() {
    const location = useLocation()
    const navigate = useNavigate()
    const [searchParams, setSearchParams] = useSearchParams()

    // The kind is fixed by the ROUTE now, not read from `?kind=` -- see
    // `BROWSE_KIND_PATHS`/`browseKindForPath` (`api/browseApi.ts`) and
    // `App.tsx`, which mounts this exact component at all four kind paths.
    // `routeKind` falls back to the default only defensively; every real
    // route this page is mounted at resolves.
    const routeKind = browseKindForPath(location.pathname) ?? DEFAULT_BROWSE_KIND

    // Backward compatibility: every browse link before this change pointed
    // at `/species?kind=...` -- `/species` is the one path that still
    // interprets that query param, so an old link keeps working. A
    // recognised, non-default kind is resolved HERE (synchronously, on the
    // very same render) rather than only in the redirect effect below, so
    // the first paint already shows the right kind's content/request --
    // without this, the page would flash species content (and fire a
    // species/browse request) for one render before redirecting. `kind=
    // species` or no `kind` at all needs no special casing (`/species` IS
    // species already); an unrecognised value falls through to `routeKind`,
    // preserving today's fallback -- `/species` already renders species,
    // so there is nothing to redirect to.
    const requestedKind = searchParams.get("kind")
    const legacyKind: BrowseKind | null =
        routeKind === DEFAULT_BROWSE_KIND && isBrowseKind(requestedKind) ? requestedKind : null
    const kind: BrowseKind = legacyKind ?? routeKind

    // The actual redirect: replace (never push -- the Back button must not
    // bounce through the old `?kind=` URL) to the resolved kind's own path,
    // carrying every OTHER query parameter forward untouched (filters,
    // pagination, whatever a bookmarked/shared link carried -- only `kind`
    // itself is stripped, since the path now says that).
    useEffect(() => {
        if (legacyKind === null || legacyKind === DEFAULT_BROWSE_KIND) return
        const next = new URLSearchParams(searchParams)
        next.delete("kind")
        const query = next.toString()
        const target = BROWSE_KIND_PATHS[legacyKind]
        navigate(query ? `${target}?${query}` : target, { replace: true })
        // eslint-disable-next-line react-hooks/exhaustive-deps -- re-run only when the resolved legacy kind or the location itself changes, not on every searchParams object identity change
    }, [legacyKind, location.pathname, location.search])

    // Seeded ONCE from the URL on mount (a lazy initializer, not an effect
    // that keeps re-syncing) -- arrives as a fresh navigation (a different
    // route, so `BrowsePage` mounts fresh and this runs with the real query
    // params). See `seedFiltersFromUrl`'s own doc comment for which kinds
    // seed what, and why this stays a hand-listed per-kind step rather than
    // a general filters<->URL sync.
    const [filters, setFilters] = useState<BrowseFilters>(() => ({
        ...EMPTY_BROWSE_FILTERS,
        ...seedFiltersFromUrl(kind, searchParams),
    }))
    const [offset, setOffset] = useState(0)
    const [filtersOpen, setFiltersOpen] = useState(() => countActiveFilters(filters) > 0)

    // The kind is fixed by the ROUTE, and `BrowsePage` is the same component
    // reference at all four kind paths, so React Router keeps this instance
    // mounted across a kind change instead of remounting it -- filter state
    // survives the navigation untouched. Without this, a species-only filter
    // (formula, elements, heavy-atom bounds) would stay in state after moving
    // to /reactions and be shown in a form that cannot send it. The clearing
    // keys on the resolved kind itself (there are no per-page kind buttons).
    useEffect(() => {
        setFilters((current) => clearInapplicableFilters(kind, current))
        setOffset(0)
    }, [kind])

    function updateFilters(patch: Partial<BrowseFilters>) {
        setFilters((current) => ({ ...current, ...patch }))
        setOffset(0)
    }

    // Entries holding no data are left out of the species listing unless the URL says `include_without_data=true`.
    const withoutDataApplies = kind === "species" || kind === "vdw"
    const includeWithoutData = withoutDataApplies && searchParams.get(WITHOUT_DATA_PARAM) === "true"
    function toggleWithoutData() {
        setSearchParams((current) => {
            const next = new URLSearchParams(current)
            if (includeWithoutData) next.delete(WITHOUT_DATA_PARAM)
            else next.set(WITHOUT_DATA_PARAM, "true")
            return next
        }, { replace: true })
        setOffset(0)
    }

    const state = useBrowse(kind, filters, offset, PAGE_SIZE, includeWithoutData)
    // The count line stays mounted while a reload runs, so the button keeps keyboard focus and the line's change is
    // announced in place. It carries the last echo read for this kind and these filters.
    const listKey = `${kind}|${JSON.stringify(filters)}`
    const [lastEcho, setLastEcho] = useState<{ key: string; echo: WithoutDataEcho | null } | null>(null)
    useEffect(() => {
        if (state.status === "ready") setLastEcho({ key: listKey, echo: state.result.withoutData })
    }, [state, listKey])
    const heldEcho = lastEcho !== null && lastEcho.key === listKey ? lastEcho.echo : null
    // What the archive made of the typed formula, for the Formula field. Held while a reload runs so the line stays put.
    const [formulaFeedback, setFormulaFeedback] = useState<{ formula: string; searched: string | null; error: string | null } | null>(null)
    useEffect(() => {
        if (state.status === "ready" && (state.result.kind === "species" || state.result.kind === "vdw") && state.result.formulaTyped === filters.formula) {
            setFormulaFeedback({ formula: filters.formula, searched: state.result.formulaSearched, error: null })
        } else if (state.status === "invalid" && state.code === INVALID_FORMULA_CODE && state.formula === filters.formula) {
            setFormulaFeedback({ formula: filters.formula, searched: null, error: state.detail })
        }
    }, [state, filters.formula])
    const heldFormula = formulaFeedback !== null && formulaFeedback.formula === filters.formula ? formulaFeedback : null
    const formulaError = heldFormula?.error ?? null
    const formulaNote = heldFormula?.searched && heldFormula.searched !== filters.formula.trim() ? heldFormula.searched : null
    const content = BROWSE_KIND_CONTENT[kind]
    const related = RELATED_BROWSE_KIND[kind]
    useDocumentTitle(content.breadcrumbLabel)
    const narrow = useMediaQuery(NARROW_QUERY)
    const filterForm = <BrowseFilterForm filters={filters} formulaError={formulaError} formulaNote={formulaNote} kind={kind} onChange={updateFilters} />
    const activeFilters = countActiveFilters(filters)

    return (
        <section className="browse-page">
            {/* Per-kind trail end, not the literal string "Browse" on all
                four paths -- a breadcrumb is supposed to say where you ARE,
                and "Browse" said the same thing regardless of which of the
                four archives `location.pathname` actually named. */}
            <PageShell contents="none" side={narrow ? undefined : filterForm}>
            {/* Each kind's own identity now (`BROWSE_KIND_CONTENT`,
                `api/browseApi.ts`). The
                heading names the kind directly, and the intro states
                what this specific index holds -- including, for species/
                vdw, the one thing it deliberately does NOT (they hit the
                same `/species/browse` endpoint under the hood, a distinction
                no reader can see from the URL alone). */}
            <header className="browse-header">
                <p className="eyebrow">{content.eyebrow}</p>
                <h1>{content.heading}</h1>
                <p className="browse-intro">{content.intro}</p>
                <p className="browse-related">
                    Also see: <Link to={BROWSE_KIND_PATHS[related]}>{BROWSE_KIND_CONTENT[related].breadcrumbLabel}</Link>
                </p>
            </header>

            {narrow && (
                <details className="browse-filters-disclosure" open={filtersOpen} onToggle={(event) => setFiltersOpen(event.currentTarget.open)}>
                    <summary>{activeFilters > 0 ? `Filters (${activeFilters})` : "Filters"}</summary>
                    {filterForm}
                </details>
            )}

            <BrowseResults filters={filters} kind={kind} offset={offset} setOffset={setOffset} state={state} heldEcho={heldEcho} includeWithoutData={includeWithoutData} onToggleWithoutData={toggleWithoutData} />
            </PageShell>
        </section>
    )
}

/**
 * What a `family` filter could not consider: reaction entries that state no family and whose stored derivation is
 * missing or out of date. They are neither matched nor ruled out, so the count is stated, and read out when it appears.
 */
function familyFilterNoteText(kind: BrowseKind, result: BrowseResult): string | null {
    if (kind !== "reaction" && kind !== "transition_state") return null
    if (result.kind !== "reaction" && result.kind !== "transition_state") return null
    const report = result.familyFilter
    if (!report) return null
    const missing = report.not_considered_missing
    const stale = report.not_considered_stale
    if (missing + stale === 0) return null
    const parts = [
        missing > 0 ? `${missing} with no stored family derivation` : null,
        stale > 0 ? `${stale} whose stored derivation is out of date` : null,
    ].filter((part): part is string => part !== null)
    const noun = kind === "reaction"
        ? "reaction entries that state no family"
        : "transition state entries whose reaction entry states no family"
    return `The family filter could not consider ${missing + stale} ${noun}: ${parts.join(" and ")}. Entries that state a family were all searched.`
}

function FamilyFilterNote({ kind, result }: { kind: BrowseKind; result: BrowseResult }) {
    const announce = useAnnounce()
    const text = familyFilterNoteText(kind, result)
    useEffect(() => {
        if (text) announce(text)
    }, [text, announce])
    if (!text) return null
    return <p className="browse-note" role="note">{text}</p>
}

/**
 * The reference-only entries the wall left out of this listing, with their own count line and block. Keyed on the kind
 * and filters, so changing either closes the block and starts its next opening at the first window.
 */
function BrowseReference({ kind, filters, result }: { kind: BrowseKind; filters: BrowseFilters; result: BrowseResult }) {
    const listRef = referenceBrowseRef(kind, filters)
    return (
        <ReferenceTier
            key={listRef}
            section="entries"
            label="Reference entries"
            tier={result.referenceTier}
            listRef={listRef}
            load={loadBrowseReference}
            itemsOf={(page) => page.items}
            noun="reported-only entry"
            nounPlural="reported-only entries"
            storage="local"
            heading="Reported-only entries"
            headingLevel={2}
            explanation={BROWSE_REFERENCE_EXPLANATION}
        >
            {(items) => (
                <ul className="reference-rows">
                    {items.map((item) => item.kind === "reaction"
                        ? <ReactionBrowseRow key={item.record.reaction_entry_ref} record={item.record} reference />
                        : <SpeciesBrowseRow key={item.record.species_ref} record={item.record} reference />)}
                </ul>
            )}
        </ReferenceTier>
    )
}

/** The archive's code for a `formula` that is not a formula. */
const INVALID_FORMULA_CODE = "invalid_formula"

const BROWSE_REFERENCE_EXPLANATION = "These entries exist only for values deposited without a complete set of calculations with output files behind them. They are shown as reported."

function BrowseResults({ kind, filters, offset, setOffset, state, heldEcho, includeWithoutData, onToggleWithoutData }: {
    kind: BrowseKind
    filters: BrowseFilters
    offset: number
    setOffset: (updater: (current: number) => number) => void
    state: BrowseState
    heldEcho: WithoutDataEcho | null
    includeWithoutData: boolean
    onToggleWithoutData: () => void
}) {
    // Always three slots, so the count line keeps its place in the tree (and its button its focus) as the list reloads.
    const { lead, echo, rest } = browseParts({ kind, filters, offset, setOffset, state, heldEcho })
    return <>
        {lead}
        <WithoutDataLine echo={echo} shown={includeWithoutData} onToggle={onToggleWithoutData} />
        {rest}
    </>
}

function browseParts({ kind, filters, offset, setOffset, state, heldEcho }: {
    kind: BrowseKind
    filters: BrowseFilters
    offset: number
    setOffset: (updater: (current: number) => number) => void
    state: BrowseState
    heldEcho: WithoutDataEcho | null
}): { lead: ReactNode; echo: WithoutDataEcho | null; rest: ReactNode } {
    if (state.status === "loading") {
        return {
            lead: (
                <p aria-busy="true" className="browse-status">
                    Loading {BROWSE_KIND_LABELS[kind].toLowerCase()} records…
                </p>
            ),
            echo: heldEcho,
            rest: null,
        }
    }
    // Three distinct FAILURE reasons -- an invalid request (a bad filter
    // value, or an offset past the archive's cap) must never share copy
    // with a malformed response (an archive-side schema bug) or a
    // transient outage (5xx/network, where "try again later" is honest
    // advice). See `useBrowse`'s doc comment for the full classification.
    if (state.status === "invalid") {
        // A refused formula is explained under the Formula field, which the reader is typing in.
        if (state.code === INVALID_FORMULA_CODE) return { lead: null, echo: null, rest: null }
        return { lead: <p className="browse-status" role="alert">{state.detail}</p>, echo: null, rest: null }
    }
    if (state.status === "malformed") {
        return {
            lead: (
                <p className="browse-status" role="alert">
                    The archive responded, but this listing could not be validated. That is an archive-side issue, not a
                    connection problem.
                </p>
            ),
            echo: null,
            rest: null,
        }
    }
    if (state.status === "rate-limited") {
        return {
            lead: (
                <p className="browse-status" role="alert">
                    The archive is receiving too many requests right now. Wait {formatWaitSeconds(state.retryAfterSeconds)} and reload the page.
                </p>
            ),
            echo: null,
            rest: null,
        }
    }
    if (state.status === "unavailable") {
        return { lead: <p className="browse-status" role="alert">The archive service could not load this listing. Try again later.</p>, echo: null, rest: null }
    }

    const { result } = state
    const { pagination } = result
    if (result.records.length === 0) {
        // FOUR states, never collapsed: this branch alone covers three of
        // them. `pagination.total > 0` is checked FIRST -- a nonzero total
        // with zero returned records means the reader paged past the end
        // of the archive, which is neither "nothing of this kind exists"
        // nor "filters excluded everything" and must not be reported as
        // either. Only once that is ruled out does `hasActiveFilters`
        // decide between the other two. See `domain/browseEmptyState.ts`.
        // The failed-request states above cover the fourth.
        const message = pagination.total > 0
            ? pagedPastEndMessage(kind)
            : hasActiveFilters(kind, filters) ? filteredEmptyMessage(kind)
                : (result.referenceTier?.not_shown ?? 0) > 0 ? referenceOnlyEmptyMessage(kind)
                    : (result.withoutData?.not_shown ?? 0) > 0 ? withoutDataOnlyEmptyMessage(kind) : archiveEmptyMessage(kind)
        return {
            lead: <><p className="browse-empty">{message}</p><FamilyFilterNote kind={kind} result={result} /></>,
            echo: result.withoutData,
            rest: <>
                {pagination.total > 0 && (
                    <div className="browse-pagination">
                        <button disabled={offset === 0} onClick={() => setOffset((current) => Math.max(0, current - PAGE_SIZE))} type="button">
                            Previous
                        </button>
                        <button disabled type="button">Next</button>
                    </div>
                )}
                <BrowseReference kind={kind} filters={filters} result={result} />
            </>,
        }
    }

    const rangeStart = pagination.offset + 1
    const rangeEnd = pagination.offset + result.records.length
    const hasNextPage = rangeEnd < pagination.total

    return {
        lead: (
            <>
                <p className="browse-count">
                    {pagination.total} {pagination.total === 1 ? "record" : "records"} · showing {rangeStart}–{rangeEnd}
                </p>
                <FamilyFilterNote kind={kind} result={result} />
            </>
        ),
        echo: result.withoutData,
        rest: <>
            <ul className="browse-rows">
                {result.kind === "transition_state" && result.records.map((record) => (
                    <TransitionStateBrowseRow key={record.transition_state_entry.transition_state_entry_ref} record={record} />
                ))}
                {result.kind === "reaction" && result.records.map((record) => (
                    <ReactionBrowseRow key={record.reaction_entry_ref} record={record} />
                ))}
                {(result.kind === "species" || result.kind === "vdw") && result.records.map((record) => (
                    <SpeciesBrowseRow key={record.species_ref} record={record} />
                ))}
            </ul>
            <div className="browse-pagination">
                <button disabled={offset === 0} onClick={() => setOffset((current) => Math.max(0, current - PAGE_SIZE))} type="button">
                    Previous
                </button>
                <button disabled={!hasNextPage} onClick={() => setOffset((current) => current + PAGE_SIZE)} type="button">
                    Next
                </button>
            </div>
            <BrowseReference kind={kind} filters={filters} result={result} />
        </>,
    }
}
