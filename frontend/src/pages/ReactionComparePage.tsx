import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { Link, useLocation, useNavigate, useParams } from "react-router-dom"
import "../compare.css"
import { BROWSE_KIND_PATHS } from "../api/browseApi"
import type { HiddenStatus } from "../api/hiddenByDefaultFallback"
import { loadReactionOverview, type ReactionOverviewRecord } from "../api/reactionOverviewApi"
import type { EnergyProfileRead } from "../api/reactionEnergyProfileApi"
import { loadReactionKinetics } from "../api/reactionKineticsApi"
import { AlignedTable, PairChooser } from "../components/compare/AlignedTable"
import { ProvenanceDiff } from "../components/compare/ProvenanceDiff"
import { ReferenceControl } from "../components/compare/ReferenceControl"
import { SelectedStrip } from "../components/compare/SelectedStrip"
import { ArrheniusChart, type LetteredRates } from "../components/ArrheniusChart"
import { LetterMark } from "../components/compare/SelectedStrip"
import { Breadcrumbs } from "../components/Breadcrumbs"
import { Profiles } from "../components/EnergyProfile"
import { HiddenRecordBanner } from "../components/HiddenRecordBanner"
import { LevelDetails } from "../components/LevelLabel"
import { LicenceNoticesFor } from "../components/LicenceNotices"
import { ListNotes, WalkStatus } from "../components/NumbersTable"
import { OrderNote } from "../components/OrderNote"
import { SectionHeading } from "../components/PageSections"
import { PageShell } from "../components/PageShell"
import { RecordPlaceholder } from "../components/RecordPlaceholder"
import { ReactionEquation } from "../components/ReactionEquation"
import { baseSearch, recordSearch } from "../components/table/pendingSearch"
import { KINETICS_FACETS } from "../components/table/kineticsFacets"
import { methodGroupings } from "../components/table/methodGroupings"
import { MethodDetails } from "../components/table/MethodDetails"
import { AbsentDash } from "../components/table/AbsentDash"
import { RecordTable } from "../components/table/RecordTable"
import { rateRecordColumns } from "../components/table/rateRecordColumns"
import { valueColumn, type GroupingDef } from "../components/table/columns"
import { referenceNeedSentence } from "../domain/arrheniusChartLayout"
import { lettered } from "../domain/compareModel"
import { MAX_SELECTED, parseCompareState, reconcileCompareState, writeCompareState, type CompareState } from "../domain/compareState"
import { modelKindWord } from "../domain/kineticsWords"
import { kineticsRows, type KineticsRow } from "../domain/kineticsTable"
import { inlineQualifiers, levelLine, type LevelKey, type Qualifier } from "../domain/levelLabel"
import { depositedAs, displayLevel, inlineForSummaries, programLabeler } from "../domain/methodSummary"
import { orderWords } from "../domain/paging"
import { formatWaitSeconds } from "../domain/rateLimitFormat"
import { equationText } from "../domain/reactionEquation"
import {
    groupKinetics, K_TEMPERATURES, kineticsCompareColumns, kineticsComparisons, kineticsGuard, kineticsProvenanceRows, levelGroups, MAX_PROFILE_ENTRIES,
    profileAtGroupLevel, profilesOfGroup, reactionRows, type KineticsCompareColumn, type KineticsGroup,
} from "../domain/reactionCompare"
import { recordWords, versionWords } from "../domain/recordWords"
import { guardWords, type Guard } from "../domain/speciesCompare"
import { legendStatuses, reviewWord } from "../domain/reviewWords"
import { useDocumentTitle } from "../hooks/useDocumentTitle"
import { useEnergyProfiles } from "../hooks/useEnergyProfiles"
import { RECORD_LIST_QUERY, useMediaQuery } from "../hooks/useMediaQuery"
import { useScientificRecord } from "../hooks/useScientificRecord"
import { useWalked } from "../hooks/useWalked"
import { ReviewMarkGlyph } from "../components/ReviewMark"

const NOT_STATED_LEVEL = "Energy level of theory not recorded"
const plural = (count: number, one: string, many: string) => (count === 1 ? one : many)

export default function ReactionComparePage() {
    const { reactionRef = "" } = useParams<{ reactionRef: string }>()
    const state = useScientificRecord(reactionRef, loadReactionOverview)
    const first = state.status === "ready" ? state.record.records[0] : undefined
    useDocumentTitle("Compare", first ? equationText(first.reactants, first.products) : null)

    if (state.status === "loading" || state.status === "retrying") return <State title="Loading reaction…" busy />
    if (state.status === "missing" || (state.status === "ready" && !first)) {
        return <State title="Reaction not found" message="No reaction with this stable reference is available in this archive projection." />
    }
    if (state.status === "rate-limited") {
        return <State title="Archive is busy" alert message={`The archive is receiving too many requests right now. Wait ${formatWaitSeconds(state.retryAfterSeconds)} and reload the page.`} />
    }
    if (state.status !== "ready" || !first) return <State title="Reaction unavailable" alert message="The archive response could not be read. Try again later." />
    return <CompareDocument reactionRef={reactionRef} first={first} revealed={state.record.revealed} overview={state.record.records} />
}

function State({ title, busy, alert, message }: { title: string; busy?: boolean; alert?: boolean; message?: string }) {
    return (
        <RecordPlaceholder busy={busy} alert={alert}>
            <p className="eyebrow">Archive record</p>
            <h1>{title}</h1>
            <p>{message ?? "Retrieving the reaction and its rate records."}</p>
        </RecordPlaceholder>
    )
}

function speciesOfEntries(records: readonly ReactionOverviewRecord[]): Map<string, string> {
    const species = new Map<string, string>()
    for (const record of records) {
        for (const participant of [...record.reactants, ...record.products]) {
            if (participant.species_ref) species.set(participant.species_entry_ref, participant.species_ref)
        }
    }
    return species
}

function speciesLabels(records: readonly ReactionOverviewRecord[]): Map<string, string> {
    const labels = new Map<string, string>()
    for (const record of records) {
        for (const participant of [...record.reactants, ...record.products]) labels.set(participant.species_entry_ref, participant.smiles)
    }
    return labels
}

/** A group's level and program as plain text, for a heading; qualifiers that tell it from another group's are inline. */
function groupHeading(group: KineticsGroup, inline: ReadonlyMap<LevelKey, Qualifier[]>): string {
    if (!group.level) return `${NOT_STATED_LEVEL}${group.program ? ` · ${group.program.text}` : ""}`
    return `${levelLine(displayLevel(group.level), inline, group.program?.text ?? null)}${group.levelDeclared ? " (declared)" : ""}`
}

const versionName = (versions: ReadonlyMap<string, number>, entryRef: string) => (versions.has(entryRef) ? versionWords(versions.get(entryRef)!) : "Another version")

function GroupProfiles({ group, position, reads, readRefs, labels, versions, inline, letters }: {
    versions: ReadonlyMap<string, number>
    inline: ReadonlyMap<LevelKey, Qualifier[]>
    group: KineticsGroup
    position: number
    reads: ReadonlyMap<string, EnergyProfileRead | null>
    readRefs: readonly string[]
    labels: ReadonlyMap<string, string>
    /** The letters of the selected records this profile is the energy of. */
    letters: readonly string[]
}) {
    const heading = groupHeading(group, inline)
    const stored = group.level ? depositedAs(group.level) : null
    const unread = group.entryRefs.filter((ref) => !readRefs.includes(ref))
    const failed = group.entryRefs.filter((ref) => readRefs.includes(ref) && !reads.get(ref))
    const matching = profilesOfGroup(group, group.entryRefs.flatMap((ref) => reads.get(ref)?.profiles ?? []))
    let body
    if (!group.level || !group.program) {
        body = <p className="empty-projection">These records do not state both an energy level of theory and a program; no profile can be matched.</p>
    } else if (matching.length > 0) {
        // A profile that only lists the group's level states its own level, since the heading names another.
        body = <Profiles read={{ profiles: matching }} labels={labels} showLevel={matching.some((profile) => !profileAtGroupLevel(group, profile))} />
    } else {
        body = <p className="empty-projection">No complete energy profile is available at this level of theory from this program for the reaction entries of these records.</p>
    }
    return (
        <>
            <SectionHeading id={`compare-profile-${position}`} subsection label={heading}>{heading}</SectionHeading>
            <p className="note">{letters.length === 1 ? "Record" : "Records"} {letters.join(", ")}</p>
            {stored && <p className="note">Deposited as <span className="t-preserve-case">{stored}</span>.</p>}
            {group.level && <LevelDetails levelOfTheory={displayLevel(group.level)} program={group.program?.text ?? null} />}
            {group.level && group.levelDeclared && <p className="note">The level of theory is declared by the depositor.</p>}
            {unread.length > 0 && <p className="note" role="note">Not read here: {unread.map((ref) => versionName(versions, ref)).join(", ")}. Open the entry's own page for its profile.</p>}
            {failed.length > 0 && <p className="note" role="alert">The energy profile of {failed.map((ref) => versionName(versions, ref)).join(", ")} could not be loaded.</p>}
            {body}
        </>
    )
}

/** What the link carried that the page could not keep: ids no record has, and ids past the most one comparison holds. */
type Notice = { dropped: number; overLimit: number }

function noticeOf(state: unknown): Notice | null {
    if (typeof state !== "object" || state === null) return null
    const { dropped, overLimit } = state as Partial<Notice>
    return typeof dropped === "number" && typeof overLimit === "number" ? { dropped, overLimit } : null
}

const NO_COLUMNS: readonly KineticsCompareColumn[] = []
const ROW_PREFIX = "kinetics-"

function CompareDocument({ reactionRef, first, revealed, overview }: {
    reactionRef: string
    first: ReactionOverviewRecord
    /** The statuses the default read left every entry out for; empty when the reaction was listed. */
    revealed: readonly HiddenStatus[]
    overview: readonly ReactionOverviewRecord[]
}) {
    const labels = useMemo(() => speciesLabels(overview), [overview])
    const speciesOf = useMemo(() => speciesOfEntries(overview), [overview])
    const state = useWalked(reactionRef, loadReactionKinetics)
    const data = state.status === "ready" ? state.data : null
    const location = useLocation()
    const navigate = useNavigate()
    const phone = useMediaQuery(RECORD_LIST_QUERY)
    const notice = noticeOf(location.state)
    const [copy, setCopy] = useState<{ search: string; text: string } | null>(null)
    const refocus = useRef<number | null>(null)
    const pageRef = useRef<HTMLElement | null>(null)

    const versions = useMemo(() => new Map((data?.records ?? []).map((row) => [row.entryRef, row.entryPosition] as const)), [data])
    const columns = useMemo(() => (data ? kineticsCompareColumns(data.records, speciesOf) : NO_COLUMNS), [data, speciesOf])
    const complete = data ? !data.capped : false
    const loadedRefs = useMemo(() => columns.map((column) => column.ref), [columns])
    const parsed = useMemo(() => parseCompareState(location.search), [location.search])

    /** Writes the state to the URL, building on a write the router has not rendered yet. A page of rate records has no kinds. */
    const update = useCallback((next: CompareState, replace = false, carried?: Notice) => {
        const search = writeCompareState(baseSearch(location.search), next, null)
        recordSearch(location.search, search)
        navigate({ pathname: location.pathname, search, hash: "" }, { replace, state: carried ?? null })
    }, [location.pathname, location.search, navigate])

    // What a link brought is checked once the records are loaded: ids no record has go from the URL and are reported.
    useEffect(() => {
        if (!data || parsed.ids.length === 0) return
        const result = reconcileCompareState(parsed, loadedRefs, complete)
        if (result.dropped.length === 0 && result.overLimit.length === 0) return
        update(result.next, true, { dropped: result.dropped.length, overLimit: result.overLimit.length })
    }, [data, parsed, loadedRefs, complete, update])

    const known = useMemo(() => new Set(loadedRefs), [loadedRefs])
    const ids = useMemo(() => parsed.ids.filter((id) => known.has(id)).slice(0, MAX_SELECTED), [parsed.ids, known])
    const unverified = complete ? 0 : parsed.ids.filter((id) => !known.has(id)).length
    const selected = useMemo(() => lettered(columns, parsed.explicit ? ids : null), [columns, parsed.explicit, ids])
    const implicit = !parsed.explicit && selected.length > 0
    const reference = parsed.ref !== null ? (selected.find((entry) => entry.column.ref === parsed.ref)?.letter ?? null) : null
    const refOf = (letter: string | null) => (letter === null ? null : (selected.find((entry) => entry.letter === letter)?.column.ref ?? null))

    const choose = (refs: string[], ref: string | null) => {
        update({ ...parsed, explicit: true, ids: refs, ref: ref !== null && refs.includes(ref) ? ref : null, vs: parsed.vs !== null && refs.includes(parsed.vs) ? parsed.vs : null })
    }
    /** The records now picked: what the link names, or, before the reader has picked, what the page compares. */
    const current = () => (parsed.explicit ? (complete ? ids : parsed.ids) : selected.map((entry) => entry.column.ref))
    const toggleMany = (refs: readonly string[], on: boolean) => {
        const now = current()
        choose(on ? [...now, ...refs.filter((ref) => !now.includes(ref))].slice(0, MAX_SELECTED) : now.filter((id) => !refs.includes(id)), parsed.ref)
    }
    const toggle = (ref: string, on: boolean) => toggleMany([ref], on)
    const remove = (ref: string, index: number) => {
        refocus.current = index
        toggle(ref, false)
    }

    // The picker: every rate record, with the numbers a reader compares, and a checkbox on each.
    const rows = useMemo(() => kineticsRows(columns.map((column) => column.record), { calculationsByRef: new Map(), dependencyEdgesByChildRef: new Map() }), [columns])
    const positions = useMemo(() => new Map(rows.map((row, index) => [row.ref, index + 1] as const)), [rows])
    const entryOf = useMemo(() => new Map(columns.map((column) => [column.ref, column.entryRef] as const)), [columns])
    const nameOf = useCallback((row: KineticsRow) => recordWords(positions.get(row.ref) ?? 1), [positions])
    const labelOf = useMemo(() => programLabeler(rows.map((row) => row.method)), [rows])
    const inlineMethods = useMemo(() => inlineForSummaries(rows.map((row) => row.method)), [rows])
    const letterOfRef = useMemo(() => new Map(selected.map((entry) => [entry.column.ref, entry.letter] as const)), [selected])
    const pickerColumns = useMemo(() => [
        ...rateRecordColumns(rows, { nameOf, labelOf, trustOf: () => null }),
        valueColumn<KineticsRow>({
            id: "letter", header: "Compared as", numeric: false, priority: 1,
            cell: (row) => { const letter = letterOfRef.get(row.ref); return letter ? <LetterMark letter={letter} /> : <AbsentDash /> },
        }),
        valueColumn<KineticsRow>({
            id: "version", header: "Version", numeric: false, priority: 2,
            cell: (row) => <Link to={`/reaction-entries/${entryOf.get(row.ref)}`}>{versionName(versions, entryOf.get(row.ref) ?? "")}</Link>,
        }),
    ], [rows, nameOf, labelOf, entryOf, versions, letterOfRef])
    const groupings = useMemo<GroupingDef<KineticsRow>[]>(() => [
        ...methodGroupings(rows, inlineMethods, labelOf),
        { id: "model", label: "Model kind", key: (row) => row.record.model_kind, heading: (members) => modelKindWord(members[0].record.model_kind) ?? members[0].record.model_kind },
    ], [rows, inlineMethods, labelOf])

    // The phone shows two records: the reference (or the first letter) and one other, chosen by the reader.
    const left = reference ?? selected[0]?.letter ?? null
    const others = selected.filter((entry) => entry.letter !== left)
    const right = others.find((entry) => entry.column.ref === parsed.vs)?.letter ?? others[0]?.letter ?? null
    const shown = useMemo(() => (phone && left !== null && right !== null ? selected.filter((entry) => entry.letter === left || entry.letter === right) : selected), [phone, left, right, selected])
    const shownReference = reference !== null && shown.some((entry) => entry.letter === reference) ? reference : null

    const referenceRecord = reference === null ? null : selected.find((entry) => entry.letter === reference)?.column.record
    const referenceSentence = reference !== null && referenceRecord ? referenceNeedSentence(reference, referenceRecord) : null

    const comparison = useMemo(() => {
        const records = shown.map((entry) => entry.column)
        const at = shownReference === null ? -1 : shown.findIndex((entry) => entry.letter === shownReference)
        const referenceIndex = at < 0 ? null : at
        const guards = records.map((column, index) => (referenceIndex === null || index === referenceIndex ? null : kineticsGuard(records[referenceIndex], column, labels)))
        const aligned = reactionRows(records, labels)
        return { rows: aligned, guards, grid: kineticsComparisons(aligned, records, referenceIndex, guards) }
    }, [shown, shownReference, labels])
    const provenance = useMemo(() => kineticsProvenanceRows(shown.map((entry) => entry.column), labels), [shown, labels])

    // The curves are drawn for every selected record, also on a phone.
    const curves = useMemo<LetteredRates | null>(() => {
        if (selected.length < 2) return null
        const at = reference === null ? -1 : selected.findIndex((entry) => entry.letter === reference)
        const blocked: Record<string, string> = {}
        if (at >= 0) {
            selected.forEach((entry, index) => {
                const reason: Guard | null = index === at ? null : kineticsGuard(selected[at].column, entry.column, labels)
                if (reason) blocked[entry.column.ref] = guardWords(reason)
            })
        }
        return {
            letters: selected.map((entry) => ({ ref: entry.column.ref, letter: entry.letter })),
            reference: at < 0 ? null : selected[at].column.ref,
            blocked, fixedTemperatures: K_TEMPERATURES, headingId: "compare-curves", compact: phone,
        }
    }, [selected, reference, labels, phone])

    // Energy profiles: one axis per level and program, for the entries of the selected records only.
    const groupsOfSelected = useMemo(() => levelGroups(groupKinetics(selected.map((entry) => entry.column))), [selected])
    const entryOrder = useMemo(() => [...new Set(selected.map((entry) => entry.column.entryRef))], [selected])
    const readRefs = useMemo(() => entryOrder.slice(0, MAX_PROFILE_ENTRIES), [entryOrder])
    const profiles = useEnergyProfiles(readRefs)
    const inlineLevels = useMemo(() => inlineQualifiers(groupsOfSelected.flatMap((group) => (group.level ? [displayLevel(group.level)] : []))), [groupsOfSelected])
    const lettersOf = (group: KineticsGroup) => group.columns.flatMap((column) => selected.find((entry) => entry.column.ref === column.ref)?.letter ?? [])

    const copyLink = () => {
        const say = (text: string) => setCopy({ search: location.search, text })
        const failed = () => say("The link could not be copied. Copy it from the address bar.")
        if (!navigator.clipboard) { failed(); return }
        void navigator.clipboard.writeText(window.location.href).then(() => say("Link copied."), failed)
    }
    // A copied link says nothing once the selection it was copied from has changed.
    const copyStatus = copy?.search === location.search ? copy.text : ""
    // After a record is taken out, focus stays in the strip, or on the picker's heading when no strip is left.
    useEffect(() => {
        const index = refocus.current
        if (index === null) return
        refocus.current = null
        const buttons = pageRef.current?.querySelectorAll<HTMLElement>(".compare-strip-remove") ?? []
        const target = buttons.length > 0 ? buttons[Math.min(index, buttons.length - 1)] : document.getElementById("compare-pick")
        if (target && buttons.length === 0) target.tabIndex = -1
        target?.focus()
    }, [selected])

    const message = (() => {
        if (columns.length === 0) return "No rate records are deposited for this reaction."
        if (columns.length === 1) return "Only one rate record is deposited, so there is nothing to compare it with."
        if (selected.length === 0) return "Pick two or more records to compare."
        if (selected.length === 1) return "Pick one more record to compare."
        return null
    })()
    const comparing = selected.length >= 2
    const equation = <ReactionEquation reactants={first.reactants} products={first.products} />
    // The breadcrumb is itself a link, so its equation carries no participant links.
    const crumbEquation = <ReactionEquation reactants={first.reactants} products={first.products} linkParticipants={false} />
    const order = `${orderWords(data?.sort ?? null) ?? "The archive did not state an order"}.`

    return (
        <section className="species-overview" ref={pageRef}>
            <PageShell
                identity={<>
                    <Breadcrumbs crumbs={[
                        { label: "Reactions", to: BROWSE_KIND_PATHS.reaction },
                        { label: crumbEquation, to: `/reactions/${reactionRef}` },
                        { label: "Compare" },
                    ]} />
                    <h1>Compare rate coefficients for {equation}</h1>
                    <p className="note" role="note">Side by side, not ranked. Pick a reference to see ratios and differences; none is picked for you. Nothing is filled in from another record.</p>
                </>}
            >
                {revealed.length > 0 && <HiddenRecordBanner variant="overview" kind="reaction" statuses={revealed} />}
                <WalkStatus
                    state={state}
                    loading="Loading the rate records for this reaction…"
                    failed="The rate records for this reaction could not be loaded. Each version's page still shows its own."
                />
                {data && <LicenceNoticesFor response={{ license_notices: data.licenseNotices }} />}
                {data && (
                    <>
                        <ListNotes lists={[["rate", data]]} rest={() => "Each version's page lists its own."} />
                        {(notice?.dropped ?? 0) > 0 && (
                            <p className="note" role="status">
                                {notice?.dropped} {plural(notice?.dropped ?? 0, "record", "records")} from the link {plural(notice?.dropped ?? 0, "is", "are")} not among this reaction's rate records, so {plural(notice?.dropped ?? 0, "it was", "they were")} left out.
                            </p>
                        )}
                        {(notice?.overLimit ?? 0) > 0 && (
                            <p className="note" role="status">{notice?.overLimit} {plural(notice?.overLimit ?? 0, "record", "records")} from the link {plural(notice?.overLimit ?? 0, "was", "were")} left out: a comparison holds at most {MAX_SELECTED}.</p>
                        )}
                        {unverified > 0 && (
                            <p className="note" role="status">{unverified} {plural(unverified, "record", "records")} from the link {plural(unverified, "is", "are")} not among the records loaded here, which stop at the first {columns.length.toLocaleString("en-US")}; {plural(unverified, "it is", "they are")} kept in the link but not shown.</p>
                        )}
                        <section aria-labelledby="compare-pick">
                            <SectionHeading id="compare-pick" intro="Tick the records to compare. Identical records are one row until opened.">Rate records</SectionHeading>
                            {columns.length > 0 && (
                                <>
                                    <OrderNote order={order} />
                                    <RecordTable<KineticsRow>
                                        rows={rows}
                                        columns={pickerColumns}
                                        rowId={(row) => `${ROW_PREFIX}${row.ref}`}
                                        caption="Rate records to compare, one row per record"
                                        label="Rate records to compare"
                                        tableId="kin"
                                        facets={KINETICS_FACETS}
                                        complete={complete}
                                        views
                                        groupings={groupings}
                                        identity={(row) => row.identity}
                                        nameOf={nameOf}
                                        listHeading={3}
                                        detail={(row) => <MethodDetails summary={row.method} recordName={nameOf(row)} />}
                                        legend={(all) => (
                                            <>
                                                Review status:
                                                {legendStatuses(all.map((row) => row.review)).map((status) => (
                                                    <span key={status} className="review-legend-item"><ReviewMarkGlyph status={status} />{reviewWord(status)}</span>
                                                ))}
                                            </>
                                        )}
                                        collapsedRecord={(members) => ({
                                            names: members.map((member) => nameOf(member)).join(", "),
                                            shared: <>{reviewWord(members[0].review)}</>,
                                        })}
                                        selection={{
                                            selected: new Set(selected.map((entry) => `${ROW_PREFIX}${entry.column.ref}`)),
                                            onToggle: (rowId, on) => toggle(rowId.slice(ROW_PREFIX.length), on),
                                            onToggleMany: (rowIds, on) => toggleMany(rowIds.map((rowId) => rowId.slice(ROW_PREFIX.length)), on),
                                            label: (row) => `${nameOf(row)} (${versionName(versions, entryOf.get(row.ref) ?? "")}${letterOfRef.has(row.ref) ? `, compared as ${letterOfRef.get(row.ref)}` : ""})`,
                                            limit: MAX_SELECTED,
                                        }}
                                    />
                                </>
                            )}
                            {message && <p className={columns.length === 0 ? "empty-projection" : "note"}>{message}</p>}
                        </section>
                        {comparing && (
                            <>
                                <section aria-labelledby="compare-selected">
                                    <SectionHeading id="compare-selected">Selected records</SectionHeading>
                                    <SelectedStrip columns={selected} implicit={implicit} onRemove={remove} />
                                    <ReferenceControl ratios columns={selected} reference={reference} onChange={(letter) => update({ ...parsed, ref: refOf(letter) })} />
                                    <p className="compare-share">
                                        <button type="button" className="compare-link-button" onClick={copyLink}>Copy link to this comparison</button>
                                        <span role="status">{copyStatus}</span>
                                    </p>
                                </section>
                                <section>
                                    <SectionHeading id="compare-values" intro="As deposited. k only inside each fitted range, tunnelling only if the fit had it.">Rate coefficients compared</SectionHeading>
                                    {phone && left !== null && right !== null && <PairChooser columns={selected} left={left} right={right} onRight={(letter) => update({ ...parsed, vs: refOf(letter) }, true)} />}
                                    <p className="note">A and k are compared as ratios, n and Ea as differences.</p>
                                    {referenceSentence && <p className="note" role="note" data-testid="reference-not-formed">{referenceSentence}</p>}
                                    <AlignedTable
                                        columns={shown} rows={comparison.rows} grid={comparison.grid} guards={comparison.guards} reference={shownReference}
                                        label="Rate records compared" formed="ratios or differences"
                                    />
                                </section>
                                {curves && (
                                    <section aria-labelledby="compare-curves">
                                        <SectionHeading id="compare-curves" intro="Each line stays inside its own fitted range. A record needing a pressure is named.">Rate coefficient curves</SectionHeading>
                                        <ArrheniusChart kinetics={selected.map((entry) => entry.column.record)} curves={curves} />
                                    </section>
                                )}
                                <section aria-labelledby="compare-differs">
                                    <SectionHeading id="compare-differs" intro="Levels, programs and settings behind the numbers; rows that match are left out.">What differs</SectionHeading>
                                    <ProvenanceDiff columns={shown} rows={provenance} asList={phone} />
                                </section>
                                <section aria-labelledby="compare-profiles">
                                    <SectionHeading id="compare-profiles" intro="One axis per level and program. Different levels or programs are never drawn together.">
                                        Energy profiles by level and program
                                    </SectionHeading>
                                    {entryOrder.length > readRefs.length && <p className="note" role="note">Profiles were read for the first {readRefs.length} of {entryOrder.length} reaction entries.</p>}
                                    {profiles.status === "retrying" && <p className="note" role="status" aria-busy="true">The archive is busy. Retrying in {formatWaitSeconds(profiles.retryAfterSeconds)}.</p>}
                                    {profiles.status === "loading" && <p className="note" role="status" aria-busy="true">Loading the energy profiles.</p>}
                                    {profiles.status === "ready" && groupsOfSelected.map((group, position) => (
                                        <GroupProfiles key={group.key} group={group} position={position} reads={profiles.reads} readRefs={readRefs} labels={labels} versions={versions} inline={inlineLevels} letters={lettersOf(group)} />
                                    ))}
                                </section>
                            </>
                        )}
                    </>
                )}
            </PageShell>
        </section>
    )
}
