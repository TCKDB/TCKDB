import { useEffect, useMemo } from "react"
import { RecordPlaceholder } from "../components/RecordPlaceholder"
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom"
import "../molecule-page.css"
import type { ConformerProjection, SpeciesEntryProjection } from "../api/speciesEntryApi"
import { useSpeciesOptimisations, useSpeciesSinglePoints, type SinglePointsState } from "../hooks/useSpeciesSinglePoints"
import { ConformerEvidenceLinkage } from "../components/ConformerEvidenceLinkage"
import { conformerLabel, sortConformersForDisplay } from "../domain/conformerEvidence"
import { ConformerGeometryTab } from "../components/ConformerGeometryTab"
import { ConformerGallery } from "../components/ConformerGallery"
import { ShapeCalculations } from "../components/ShapeCalculations"
import { SpeciesEntryRelationshipMap } from "../components/RelationshipMap"
import { ConformerSinglePointTab } from "../components/ConformerSinglePointTab"
import { EntryReportedValues } from "../components/EntryReportedValues"
import { EntryStatmechSection } from "../components/EntryStatmechSection"
import { EntryTabs } from "../components/EntryTabs"
import { EntryThermoSection } from "../components/EntryThermoSection"
import { Breadcrumbs } from "../components/Breadcrumbs"
import { HiddenRecordBanner } from "../components/HiddenRecordBanner"
import { BareEntryNotice } from "../components/BareEntryNotice"
import { EntryNetworks } from "../components/EntryNetworks"
import { EntryNumbers } from "../components/EntryNumbers"
import { SpeciesFace } from "../components/Formula"
import { OtherVersions } from "../components/OtherVersions"
import { BROWSE_KIND_PATHS } from "../api/browseApi"
import { constrainedOmittedSentence } from "../domain/conformerGallery"
import { facetChips } from "../domain/recordFacets"
import { EntryTransportSection } from "../components/EntryTransportSection"
import { PageShell } from "../components/PageShell"
import { SectionHeading } from "../components/PageSections"
import { EntryIdentity } from "../components/SpeciesEntrySummary"
import { baseSearch, recordSearch, settleSearch } from "../components/table/pendingSearch"
import { RetryCountdown } from "../components/RetryCountdown"
import { formatWaitSeconds } from "../domain/rateLimitFormat"
import { DEFAULT_SECTION, isEntrySection, LEGACY_ENTRY_SECTION_ALIASES } from "../domain/speciesEntrySections"
import type { EntrySection } from "../domain/speciesEntrySections"
import { useConformerByRef, useConformerLabelIndex } from "../hooks/useConformerLookup"
import { useConformerPages } from "../hooks/useConformerPages"
import { useEntryNumbers } from "../hooks/useEntryNumbers"
import { useSpeciesEntry } from "../hooks/useSpeciesEntry"
import { isBareAvailability, numbersProveBare } from "../domain/bareEntry"
import type { ListMeta } from "../api/listEnvelope"
import { useDocumentTitle } from "../hooks/useDocumentTitle"

export default function SpeciesEntryPage() {
    const { entryRef = "", section } = useParams<{ entryRef: string; section?: string }>()
    const location = useLocation()
    const navigate = useNavigate()
    const state = useSpeciesEntry(entryRef)
    const titleName = state && !("status" in state) && state.entryRef === entryRef ? state.entry.canonicalSmiles : null
    useDocumentTitle("Molecule", titleName)

    // Canonicalize a known legacy section alias (e.g. a stale
    // `/calculations` link --
    // `LEGACY_ENTRY_SECTION_ALIASES`, the same set `App.tsx`'s
    // `SpeciesEntrySectionRoute` uses to let this alias reach this
    // page instead of the not-found one) to the default tab's own path.
    // `isEntrySection` below already falls back to `DEFAULT_SECTION` for
    // what RENDERS; the address bar must say the same thing that's on
    // screen, not silently keep showing a path for content that isn't
    // there. `?conformer=` already self-heals on its own effect below --
    // this preserves it rather than dropping it.
    useEffect(() => {
        if (section !== undefined && !isEntrySection(section) && LEGACY_ENTRY_SECTION_ALIASES.has(section)) {
            navigate(`/species-entries/${entryRef}/${DEFAULT_SECTION}${location.search}`, { replace: true })
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps -- re-run only when the entry/section identity changes, not on every navigate/location re-render
    }, [entryRef, section])

    if (!state || state.entryRef !== entryRef) return <LoadingEntry />
    if ("status" in state && state.status === "retrying") return <RetryingEntry retryAfterSeconds={state.retryAfterSeconds} />
    if ("status" in state && state.status === "missing") return <MissingEntry entryRef={entryRef} />
    if ("status" in state && state.status === "malformed") return <MalformedEntry />
    if ("status" in state && state.status === "rate-limited") return <RateLimitedEntry retryAfterSeconds={state.retryAfterSeconds} />
    if ("status" in state) return <UnavailableEntry />

    const activeSection: EntrySection = isEntrySection(section) ? section : DEFAULT_SECTION
    // The canonical path of what renders: the sectionless form stays
    // sectionless, and a section segment is always the section on screen --
    // a legacy alias becomes `DEFAULT_SECTION`, exactly as the
    // canonicalization above rewrites it.
    const entryPath = section === undefined
        ? `/species-entries/${entryRef}`
        : `/species-entries/${entryRef}/${activeSection}`
    return (
        <EntryDocument
            entry={state.entry}
            conformers={state.conformers}
            conformerMeta={state.conformerMeta}
            constrainedOmitted={state.constrainedOmitted}
            activeSection={activeSection}
            entryRef={entryRef}
            entryPath={entryPath}
        />
    )
}

function LoadingEntry() {
    return <RecordPlaceholder busy>
        <p className="eyebrow">Archive record</p><h1>Loading species entry</h1>
    </RecordPlaceholder>
}

function MissingEntry({ entryRef }: { entryRef: string }) {
    return <RecordPlaceholder>
        <p className="eyebrow">Archive record</p><h1>Entry not found</h1><code>{entryRef}</code>
        <p>No species entry with this stable reference is available in this archive projection.</p>
    </RecordPlaceholder>
}

function MalformedEntry() {
    return <RecordPlaceholder alert>
        <p className="eyebrow">Archive record</p><h1>Entry data could not be read</h1>
        <p>The archive responded, but this page could not validate the scientific entry projection.</p>
    </RecordPlaceholder>
}

function UnavailableEntry() {
    return <RecordPlaceholder alert>
        <p className="eyebrow">Archive record</p><h1>Entry unavailable</h1>
        <p>The archive service could not load this entry projection. Try again later.</p>
    </RecordPlaceholder>
}

// A 429 was seen and `requestScientificJson` is in the middle of its own
// automatic `Retry-After` wait -- up to a minute
// (`rate_limit_anon_read_per_minute`, `backend/app/api/config.py`). Never
// terminal: this state always resolves into either the loaded entry (the
// retry worked) or `RateLimitedEntry` below (it didn't). Distinct from
// `LoadingEntry` so a wait that can run a full minute reads as "the
// archive is busy" with a live countdown, not an indefinite spinner a
// reader has no way to distinguish from a stuck page.
function RetryingEntry({ retryAfterSeconds }: { retryAfterSeconds: number }) {
    return <RecordPlaceholder busy>
        <p className="eyebrow">Archive record</p><h1>Loading species entry…</h1>
        <p>
            The archive is receiving too many requests right now. Retrying automatically in{" "}
            <RetryCountdown retryAfterSeconds={retryAfterSeconds} />…
        </p>
    </RecordPlaceholder>
}

// Distinct from `UnavailableEntry`: this only renders once `useSpeciesEntry`
// has ALREADY retried automatically (see `ScientificRateLimitError` /
// `requestScientificJson`) and the archive was still over its anonymous-read
// budget a `Retry-After` window later. "Try again later" is honest for a
// real outage; a rate limit that already tried once and is still throttled
// deserves the actual wait time, not a generic apology -- absence describes
// the request, null describes the data, and a rate limit is neither. Plain
// language, not operator vocabulary: "Wait about 30 seconds", never "Wait
// about 30s" -- see `formatWaitSeconds`.
function RateLimitedEntry({ retryAfterSeconds }: { retryAfterSeconds: number }) {
    return <RecordPlaceholder alert>
        <p className="eyebrow">Archive record</p><h1>Archive is busy</h1>
        <p>
            The archive is receiving too many requests right now.
            {" "}Wait {formatWaitSeconds(retryAfterSeconds)} and reload the page.
        </p>
    </RecordPlaceholder>
}

// ---------------------------------------------------------------------------
// Conformer-first: pick a basin, then read its geometry, single-point
// energy, statistical mechanics and thermochemistry in tab blocks beneath
// it -- The selected conformer is
// carried in the `?conformer=` query param (not just component state) so a
// reload lands back on the same basin, the same way `:section` already
// carries the active tab; an unset or stale param self-heals to the first
// conformer via `useEffect` below rather than erroring.
// ---------------------------------------------------------------------------
// Whether this entry has ANYTHING to show below the hero -- reads the same
// `availability` flags the hero's own "Archive availability" fact row
// already carries (`SpeciesEntrySummary.tsx`), never a second, independent
// check. When every flag is false (the empty-N2 case: no conformers, no
// thermo, no statmech, no transport) the picker/evidence/tab strip below
// would otherwise each restate that same emptiness in their own words --
// three empty states instead of one. When at least one flag is true, the
// full picker+tabs UI renders as normal; `EntryTabs` marks which of ITS
// tabs are populated using these same flags.
function hasAnyEvidence(entry: SpeciesEntryProjection): boolean {
    const availability = entry.availability
    return availability.has_conformers || availability.has_thermo || availability.has_statmech || availability.has_transport
}

// The ONE empty state for an entry with nothing recorded at all (in place
// of separate empty states in the conformer picker, the evidence panel and
// the active tab panel). Reuses the picker's own container shape (`.conformer-
// picker`, the `conformer-picker-title` heading id) for visual continuity
// -- `ConformerSelector` itself never renders in this branch, so there is
// no id collision.
function EmptyEntryEvidence({ constrainedOmitted }: { constrainedOmitted: number }) {
    const omitted = constrainedOmittedSentence(constrainedOmitted)
    return (
        <section className="conformer-picker" aria-labelledby="shapes-heading">
            <SectionHeading id="shapes-heading">Its 3D shapes</SectionHeading>
            <p className="empty-projection">No conformers are recorded for this entry.</p>
            {omitted && <p className="note">{omitted}</p>}
        </section>
    )
}

function EntryDocument({ entry, conformers: firstPageConformers, conformerMeta: firstPageMeta, constrainedOmitted: firstPageOmitted, activeSection, entryRef, entryPath }: {
    entry: SpeciesEntryProjection
    conformers: ConformerProjection[]
    conformerMeta: ListMeta
    constrainedOmitted: number
    activeSection: EntrySection
    entryRef: string
    entryPath: string
}) {
    const [searchParams] = useSearchParams()
    const navigate = useNavigate()
    // Bare: the flags say nothing is held and the numbers, read to the end, prove it. Never claimed before the proof.
    const numbers = useEntryNumbers(entryRef)
    const bare = isBareAvailability(entry.availability) && numbers.status === "ready" && numbersProveBare(numbers.data)
    const requestedRef = searchParams.get("conformer")
    // The shapes and the single-point tab share this one read; loading the entry never waits for it.
    const spEnergies = useSpeciesSinglePoints(entryRef, entry.availability.has_conformers)
    const optEnergies = useSpeciesOptimisations(entryRef, entry.availability.has_conformers)
    const selectionParam = searchParams.get("selection")
    // The conformer groups are paged. `pageConformers` is the page on screen (the picker lists exactly these); the
    // SELECTION does not depend on it. A conformer on another page is opened by its own ref, and paging never writes
    // `?conformer=`.
    const conformerPages = useConformerPages(entryRef, { records: firstPageConformers, meta: firstPageMeta, constrainedOmitted: firstPageOmitted })
    const pageConformers = conformerPages.records
    // The default pick is the first card of the FIRST page as displayed (not the archive's top-ranked conformer, and
    // not whatever page the reader has since opened): `conformers/search` orders by review rank, the cards render in
    // numeric label order, and a highlighted card that is not the first one reads as a bug rather than as a signal.
    const defaultConformer = sortConformersForDisplay(firstPageConformers)[0] ?? null
    const requestedKnown = requestedRef
        ? [...pageConformers, ...firstPageConformers].find((conformer) => conformer.conformer_group.conformer_group_ref === requestedRef)
        : undefined
    const byRef = useConformerByRef(entryRef, requestedRef && !requestedKnown ? requestedRef : null)
    const requestedConformer = requestedKnown ?? (byRef.status === "ready" ? byRef.record : undefined)
    const requestedMissing = Boolean(requestedRef) && !requestedKnown && byRef.status === "missing"
    const selectionLoading = Boolean(requestedRef) && !requestedKnown && byRef.status === "loading"
    // A selection the page made itself (no `?conformer=`, a ref that names nothing, or a link that says so with
    // `selection=default`) is a default and says so; it is never presented as the reader's choice.
    const pickedByPage = !requestedRef || requestedMissing || byRef.status === "error" || selectionParam === "default"
    const selectedConformer = selectionLoading ? null : (requestedConformer ?? defaultConformer)
    const selectedRef = selectedConformer?.conformer_group.conformer_group_ref ?? (selectionLoading ? requestedRef : null)
    const selectionIsDefault = selectedConformer !== null && pickedByPage
    // Basins the records cite may sit on pages the reader has not opened: labels are resolved by ref from an index of
    // every group (read only when the list is longer than the page on screen), then the richer page and selected ones.
    const meta = conformerPages.meta
    const labelIndex = useConformerLabelIndex(entryRef, meta.pagination.total > meta.pagination.returned || meta.pagination.offset > 0)
    const conformers = useMemo(() => {
        const byGroup = new Map<string, ConformerProjection>()
        for (const group of [...labelIndex, ...firstPageConformers, ...pageConformers, ...(selectedConformer ? [selectedConformer] : [])]) {
            byGroup.set(group.conformer_group.conformer_group_ref, group)
        }
        return [...byGroup.values()]
    }, [labelIndex, firstPageConformers, pageConformers, selectedConformer])

    // Every `?conformer=` write names the canonical path of what's on screen
    // (`entryPath`, never a legacy alias) instead of inheriting a pathname.
    // `setSearchParams` -- functional form included -- resolves its `"?..."`
    // target against the pathname captured at render time, and
    // `BrowserRouter` commits each navigation inside `startTransition`, so
    // that render can be stale: on a fresh load of a legacy `/calculations`
    // link, `SpeciesEntryPage`'s canonicalization had already replaced the
    // URL with `/geometry` when this page first rendered, but this render
    // still saw `/calculations` and wrote it straight back.
    const location = useLocation()
    useEffect(() => settleSearch(location.search), [location.search])
    function writeConformerParam(conformerGroupRef: string, byPage: boolean) {
        const next = new URLSearchParams(baseSearch(location.search))
        next.set("conformer", conformerGroupRef)
        if (byPage) next.set("selection", "default")
        else next.delete("selection")
        recordSearch(location.search, `?${next}`)
        navigate({ pathname: entryPath, search: `?${next}`, hash: byPage ? location.hash : "" }, { replace: true })
    }

    // Self-heal the URL to name what's actually selected, and say when the page chose it: a missing `conformer` param,
    // or one that names no group of this entry, becomes the default pick. It reads only the default and the
    // request, never the page of the list on screen, so paging cannot trigger it.
    const defaultRef = defaultConformer?.conformer_group.conformer_group_ref ?? null
    useEffect(() => {
        if (!defaultRef) return
        if (!requestedRef || requestedMissing) writeConformerParam(defaultRef, true)
        // eslint-disable-next-line react-hooks/exhaustive-deps -- re-run only when what is requested or defaulted changes, not on every searchParams object identity change
    }, [defaultRef, requestedRef, requestedMissing])

    const conformerQuery = selectedRef
        ? `?conformer=${encodeURIComponent(selectedRef)}${selectionIsDefault && selectionParam === "default" ? "&selection=default" : ""}`
        : ""

    function selectConformer(conformerGroupRef: string) {
        writeConformerParam(conformerGroupRef, false)
    }

    return <section className="entry-page">
        {/* `EntryIdentity` renders through `PageShell`'s `identity` slot, so the side column starts level with the header. */}
        <PageShell side={<SpeciesEntryRelationshipMap entryRef={entryRef} smiles={entry.canonicalSmiles} />} identity={<>
            <Breadcrumbs crumbs={[
                { label: "Molecules", to: BROWSE_KIND_PATHS.species },
                { label: <SpeciesFace smiles={entry.canonicalSmiles} />, to: `/species/${entry.speciesRef}` },
                { label: facetChips(entry).join(" · ") },
            ]} />
            <EntryIdentity entry={entry} hideAvailability={bare} />
        </>}>
        {entry.revealed.length > 0 && <HiddenRecordBanner variant="record" status={entry.review.status} note={entry.review.note} />}
        {/* "Transition states for reactions of this species"
            renders INSIDE `EntryIdentity` (`SpeciesEntrySummary.tsx`),
            with the identity/provenance block, styled as a `.note` line --
            see that component's own comment. */}
        {bare && <BareEntryNotice entryRef={entryRef} smiles={entry.canonicalSmiles} />}
        {!bare && <EntryNumbers entryRef={entryRef} entryPath={entryPath} conformerQuery={conformerQuery} conformers={conformers} speciesRef={entry.speciesRef} />}
        <OtherVersions entry={entry} />
        {bare ? null : hasAnyEvidence(entry) ? (
            <>
                <ConformerGallery
                    entryRef={entryRef}
                    name={entry.canonicalSmiles}
                    conformers={pageConformers}
                    allConformers={conformers}
                    meta={conformerPages.meta}
                    constrainedOmitted={conformerPages.constrainedOmitted}
                    onPage={conformerPages.goTo}
                    pagingBusy={conformerPages.busy}
                    pagingFailed={conformerPages.failed}
                    selectedRef={selectedRef}
                    selectedLabel={selectedConformer ? conformerLabel(selectedConformer) : null}
                    selectionIsDefault={selectionIsDefault}
                    defaultReferenceRef={defaultConformer?.conformer_group.conformer_group_ref ?? null}
                    singlePoints={spEnergies}
                    optimisations={optEnergies}
                    onSelect={selectConformer}
                />
                {selectedConformer && <ShapeCalculations conformer={selectedConformer} otherConformers={conformers} singlePoints={spEnergies} optimisations={optEnergies} />}
                {selectedConformer && <ConformerEvidenceLinkage conformer={selectedConformer} />}

                <EntryTabs
                    entryRef={entryRef}
                    activeSection={activeSection}
                    conformerQuery={conformerQuery}
                    availability={entry.availability}
                />
                {selectionLoading ? (
                    <p className="note" role="status" aria-busy="true">Loading the selected conformer…</p>
                ) : (
                    <TabPanel
                        section={activeSection}
                        entryRef={entryRef}
                        conformer={selectedConformer}
                        conformers={conformers}
                        spEnergies={spEnergies}
                    />
                )}
            </>
        ) : (
            <>
                <EmptyEntryEvidence constrainedOmitted={conformerPages.constrainedOmitted} />
                <EntryReportedValues entryRef={entryRef} />
            </>
        )}
        <EntryNetworks entryRef={entryRef} />
        </PageShell>
    </section>
}

// The tab itself already carries the section's name (`EntryTabs`, id
// `tab-${section}`) -- `aria-labelledby` points there per the standard
// tabpanel pattern, so the panel does not repeat it as its own heading.
// Each panel body supplies its own `<h2>` instead, matching the
// `ledger-section` shape `EntryThermoSection`/`EntryStatmechSection`/
// `EntryTransportSection` already use.
function TabPanel({ section, entryRef, conformer, conformers, spEnergies }: {
    section: EntrySection
    entryRef: string
    conformer: ConformerProjection | null
    conformers: ConformerProjection[]
    spEnergies: SinglePointsState
}) {
    return (
        <div className="tab-panel" role="tabpanel" id={`panel-${section}`} aria-labelledby={`tab-${section}`} tabIndex={0}>
            <TabPanelBody section={section} entryRef={entryRef} conformer={conformer} conformers={conformers} spEnergies={spEnergies} />
        </div>
    )
}

function TabPanelBody({ section, entryRef, conformer, conformers, spEnergies }: {
    section: EntrySection
    entryRef: string
    conformer: ConformerProjection | null
    conformers: ConformerProjection[]
    spEnergies: SinglePointsState
}) {
    if (section === "geometry") {
        return conformer
            ? <ConformerGeometryTab conformer={conformer} />
            : <p className="empty-projection">No conformers are recorded for this entry, so there is no geometry evidence to show.</p>
    }
    if (section === "sp") {
        return conformer
            ? <ConformerSinglePointTab conformer={conformer} spEnergies={spEnergies} />
            : <p className="empty-projection">No conformers are recorded for this entry, so there is no single-point evidence to show.</p>
    }
    if (section === "statmech") return <EntryStatmechSection entryRef={entryRef} conformer={conformer} conformers={conformers} />
    if (section === "thermo") return <EntryThermoSection entryRef={entryRef} conformer={conformer} conformers={conformers} />
    return <EntryTransportSection entryRef={entryRef} />
}
