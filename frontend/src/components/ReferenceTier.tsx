import { useEffect, useId, useState, type ReactNode } from "react"
import { evidenceBasisLabel, referenceListMetaOf, reportedAsLabel, type ListMeta, type ReferenceTierEcho } from "../api/listEnvelope"
import { countLineText, type PageRequest } from "../domain/paging"
import { usePagedList } from "../hooks/usePagedList"
import { useReferenceToggle } from "../hooks/useReferenceToggle"
import type { RecordLicense } from "../api/licenseSchema"
import { LicenceLabel } from "./LicenceLabel"
import { LicenceNoticesFor } from "./LicenceNotices"
import { ListPager } from "./ListPager"
import { TableRegionOwnerContext } from "./tableRegionOwnerContext"
import "../reference-tier.css"

export const REFERENCE_HEADING = "Reported values (not TCKDB scientific record)"
export const REFERENCE_EXPLANATION = "These values were deposited without a complete set of calculations with output files behind them, and are shown as reported."

type Loader<T> = (ref: string, signal: AbortSignal, onRateLimited?: (retryAfterSeconds: number) => void) => Promise<T>

const EMPTY_META: ListMeta = { pagination: { offset: 0, limit: 50, returned: 0, total: 0 }, sort: null, hiddenByDefault: null }
const referenceMeta = (page: { reference_pagination?: ListMeta["pagination"] | null }): ListMeta => referenceListMetaOf(page) ?? EMPTY_META

/** The tag every reference item carries: its tier, what it was reported as and how far calculations back it. */
export function ReferenceChip({ reportedAs, evidenceBasis }: { reportedAs?: string; evidenceBasis?: string }) {
    return (
        <span className="reference-chip">
            <span className="value-pill value-pill--muted">Reference</span>
            {reportedAs && <span>{`Reported as ${reportedAsLabel(reportedAs)}`}</span>}
            {evidenceBasis && <span>{evidenceBasisLabel(evidenceBasis)}</span>}
        </span>
    )
}

/** One reference item in the section's own card shape, headed by its own numbering and never by a review status. */
export function ReferenceCard({ id, heading, marker, facts, license, children }: {
    id: string
    heading: string
    /** A short mark after the heading, for what the heading alone does not say. */
    marker?: ReactNode
    facts: { reported_as: string; evidence_basis: string }
    license?: RecordLicense | null
    children: ReactNode
}) {
    return (
        <article className="science-record card reference-card" aria-labelledby={id}>
            <div className="science-record-heading">
                <h4 id={id}>{heading}{marker}</h4>
                <ReferenceChip reportedAs={facts.reported_as} evidenceBasis={facts.evidence_basis} />
                <LicenceLabel license={license} />
            </div>
            <TableRegionOwnerContext.Provider value={heading}>{children}</TableRegionOwnerContext.Provider>
        </article>
    )
}

const FAILURE_TEXT: Record<string, string> = {
    missing: "The reported values were not found.",
    invalid: "The reported values could not be requested.",
    unprocessable: "The reported values could not be requested.",
    malformed: "The archive responded, but the reported values could not be validated.",
    "rate-limited": "The archive is receiving too many requests right now. Try again in a minute.",
    unavailable: "The archive could not load the reported values. Try again later.",
}

/**
 * The count of reference-tier records a read left out, with a Show / Hide button. Opening it loads the reference list in
 * one extra request, into a block of its own below the scientific records, paged on its own window. Nothing renders
 * when the read counted none.
 *
 * `load` is a module-level loader for this section (its own cache namespace); `itemsOf` reads the items off its page.
 * `storage` is where the open state lives: the URL flag `?reference=<section>`, or local state.
 */
export function ReferenceTier<T, I>({
    section, label, caption, tier, listRef, load, itemsOf, noun, nounPlural, storage = "url", heading = REFERENCE_HEADING, headingLevel = 3, explanation = REFERENCE_EXPLANATION, children,
}: {
    section: string
    /** Accessible name of the count line, e.g. "Reference thermo records". */
    label: string
    /** A short visible name for the count line, for a page that shows more than one. */
    caption?: string
    tier: ReferenceTierEcho | null | undefined
    listRef: string
    load: Loader<T>
    itemsOf: (page: T) => I[]
    noun: string
    nounPlural?: string
    storage?: "url" | "local"
    heading?: string
    /** The heading level of the block, so it sits one below its page's own headings. */
    headingLevel?: 2 | 3
    explanation?: string
    children: (items: I[], offset: number) => ReactNode
}) {
    const url = useReferenceToggle(section)
    const [local, setLocal] = useState(false)
    const expanded = storage === "url" ? url.expanded : local
    const toggle = storage === "url" ? url.toggle : () => setLocal((open) => !open)
    const textId = useId()
    const blockId = useId()
    const [announcement, setAnnouncement] = useState("")
    const text = tier ? countLineText(tier.not_shown, tier.counted, expanded) : null
    if (!text) return null
    return (
        <>
            <div className="reference-count" role="group" aria-label={label}>
                {caption && <span className="reference-count-caption" aria-hidden="true">{caption}</span>}
                <p id={textId} aria-live="polite">{text}</p>
                <button type="button" aria-expanded={expanded} aria-controls={blockId} aria-describedby={textId} onClick={toggle}>
                    {expanded ? "Hide" : "Show"}
                </button>
                <span className="reference-announce" role="status">{expanded ? announcement : ""}</span>
            </div>
            {expanded && (
                <ReferenceList id={blockId} listRef={listRef} load={load} itemsOf={itemsOf} noun={noun} nounPlural={nounPlural} heading={heading} headingLevel={headingLevel} explanation={explanation} onAnnounce={setAnnouncement}>
                    {children}
                </ReferenceList>
            )}
        </>
    )
}

function ReferenceList<T, I>({ id, listRef, load, itemsOf, noun, nounPlural, heading, headingLevel, explanation, onAnnounce, children }: {
    id: string
    listRef: string
    load: Loader<T>
    itemsOf: (page: T) => I[]
    noun: string
    nounPlural?: string
    heading: string
    headingLevel: 2 | 3
    explanation: string
    /** Reports loading and loaded to the count line's always-present status element, which is what a screen reader hears. */
    onAnnounce: (text: string) => void
    children: (items: I[], offset: number) => ReactNode
}) {
    const { state, meta, goTo } = usePagedList<T>(listRef, load, referenceMeta as (page: T) => ListMeta)
    const headingId = useId()
    const items = state.status === "ready" ? itemsOf(state.record) : []
    const busy = state.status === "loading" || state.status === "retrying"
    useEffect(() => {
        onAnnounce(busy ? "Loading reported values…" : state.status === "ready" ? "Reported values loaded." : "")
    }, [busy, state.status, onAnnounce])
    const Heading = `h${headingLevel}` as const
    return (
        <section id={id} className="reference-block" aria-labelledby={headingId}>
            <Heading id={headingId} className="t-heading-2">{heading}</Heading>
            <p>{explanation}</p>
            {state.status === "ready" && <LicenceNoticesFor response={state.record} />}
            {busy && <p>Loading reported values…</p>}
            {state.status !== "ready" && state.status !== "loading" && state.status !== "retrying" && (
                <p className="empty-projection" role="alert">{FAILURE_TEXT[state.status]}</p>
            )}
            {state.status === "ready" && children(items, meta?.pagination.offset ?? 0)}
            {meta && (
                <ListPager
                    meta={meta}
                    noun={noun}
                    nounPlural={nounPlural}
                    onPage={(request: PageRequest) => goTo(request)}
                    label="Reported values paging"
                    hideOrder
                />
            )}
        </section>
    )
}
