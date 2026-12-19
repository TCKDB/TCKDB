import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { Link, useLocation, useNavigate, useParams } from "react-router-dom"
import "../compare.css"
import "../data-table.css"
import { BROWSE_KIND_PATHS } from "../api/browseApi"
import type { SpeciesOverview } from "../api/speciesOverviewApi"
import type { ConformerProjection } from "../api/speciesEntryApi"
import { AlignedTable, PairChooser } from "../components/compare/AlignedTable"
import { ProvenanceDiff } from "../components/compare/ProvenanceDiff"
import { ReferenceControl } from "../components/compare/ReferenceControl"
import { SelectedStrip } from "../components/compare/SelectedStrip"
import { Breadcrumbs } from "../components/Breadcrumbs"
import { ThermoCpChart, type LetteredCurves } from "../components/ThermoCpChart"
import { SpeciesFace } from "../components/Formula"
import { HiddenRecordBanner } from "../components/HiddenRecordBanner"
import { LicenceNoticesFor } from "../components/LicenceNotices"
import { ListNotes, NumbersTable, WalkStatus } from "../components/NumbersTable"
import { OrderNote } from "../components/OrderNote"
import { SectionHeading } from "../components/PageSections"
import { PageShell } from "../components/PageShell"
import { RecordPlaceholder } from "../components/RecordPlaceholder"
import { baseSearch, recordSearch } from "../components/table/pendingSearch"
import {
    defaultCompareKind, MAX_SELECTED, parseCompareState, reconcileCompareState, writeCompareState, type CompareKind, type CompareState,
} from "../domain/compareState"
import { numbersOrderSentence } from "../domain/entryNumbers"
import { versionRowName } from "../domain/entryVersions"
import { formatWaitSeconds } from "../domain/rateLimitFormat"
import { lettered } from "../domain/compareModel"
import { compareColumns, guardsFor, guardWords, provenanceRows, speciesComparison, speciesSubjects, type CompareColumn } from "../domain/speciesCompare"
import { THERMO_QUANTITY_WORDS, type ThermoQuantity } from "../domain/thermoCpSeries"
import { speciesValueRows, valueRecordLinks, type SpeciesValueRow } from "../domain/speciesValues"
import { useDocumentTitle } from "../hooks/useDocumentTitle"
import { RECORD_LIST_QUERY, useMediaQuery } from "../hooks/useMediaQuery"
import { useSpeciesOverview } from "../hooks/useSpeciesOverview"
import { useSpeciesValues } from "../hooks/useSpeciesValues"

const KIND_WORDS: Record<CompareKind, string> = { thermo: "Thermochemistry", statmech: "Statistical mechanics" }
const KINDS: readonly CompareKind[] = ["thermo", "statmech"]
const QUANTITIES: readonly ThermoQuantity[] = ["cp", "dh", "s"]
const QUANTITY_BUTTONS: Readonly<Record<ThermoQuantity, string>> = { cp: "Heat capacity Cp(T)", dh: "Enthalpy H(T) − H(298 K)", s: "Entropy S(T)" }

export default function SpeciesComparePage() {
    const { speciesRef = "" } = useParams<{ speciesRef: string }>()
    const state = useSpeciesOverview(speciesRef)
    const ready = state.status === "ready" && state.speciesRef === speciesRef
    useDocumentTitle("Compare", ready ? state.species.canonical_smiles : null)

    if (state.speciesRef !== speciesRef || state.status === "loading") return <State title="Loading molecule…" busy />
    if (state.status === "missing") return <State title="Molecule not found" message="No molecule with this stable reference is available in this archive projection." />
    if (state.status === "rate-limited") {
        return <State title="Archive is busy" alert message={`The archive is receiving too many requests right now. Wait ${formatWaitSeconds(state.retryAfterSeconds)} and reload the page.`} />
    }
    if (state.status !== "ready") return <State title="Molecule unavailable" alert message="The archive response could not be read. Try again later." />
    return <CompareDocument species={state.species} />
}

function State({ title, busy, alert, message }: { title: string; busy?: boolean; alert?: boolean; message?: string }) {
    return (
        <RecordPlaceholder busy={busy} alert={alert}>
            <p className="eyebrow">Archive record</p>
            <h1>{title}</h1>
            <p>{message ?? "Retrieving the molecule and its records."}</p>
        </RecordPlaceholder>
    )
}

const NO_COLUMNS: readonly CompareColumn[] = []
const plural = (count: number, one: string, many: string) => (count === 1 ? one : many)

/** What the link carried that the page could not keep: ids no record has, and ids past the most one comparison holds. Kept in the history entry that removed them, so the next change of the selection clears it. */
type Notice = { dropped: number; overLimit: number }

function noticeOf(state: unknown): Notice | null {
    if (typeof state !== "object" || state === null) return null
    const { dropped, overLimit } = state as Partial<Notice>
    return typeof dropped === "number" && typeof overLimit === "number" ? { dropped, overLimit } : null
}

function CompareDocument({ species }: { species: SpeciesOverview }) {
    const values = useSpeciesValues(species.species_ref)
    const data = values.status === "ready" ? values.data : null
    const location = useLocation()
    const navigate = useNavigate()
    const phone = useMediaQuery(RECORD_LIST_QUERY)
    const notice = noticeOf(location.state)
    const [copy, setCopy] = useState<{ search: string; text: string } | null>(null)
    const refocus = useRef<number | null>(null)
    const pageRef = useRef<HTMLElement | null>(null)

    const columnsByKind = useMemo(() => (data ? compareColumns(data) : null), [data])
    const defaultKind = defaultCompareKind({ thermo: data?.thermo.records.length ?? 0, statmech: data?.statmech.records.length ?? 0 })
    const parsed = useMemo(() => parseCompareState(location.search), [location.search])
    const kind = parsed.kind ?? defaultKind
    const columns = columnsByKind?.[kind] ?? NO_COLUMNS
    const complete = data ? !data[kind].capped : false
    const loadedRefs = useMemo(() => columns.map((column) => column.ref), [columns])

    const rowNames = useMemo(() => new Map(species.entries.map((entry, index) => [entry.species_entry_ref, versionRowName(entry, index + 1)])), [species])

    /** Writes the state to the URL, building on a write the router has not rendered yet. */
    const update = useCallback((next: CompareState, replace = false, carried?: Notice) => {
        const base = baseSearch(location.search)
        const search = writeCompareState(base, next, defaultKind)
        recordSearch(location.search, search)
        navigate({ pathname: location.pathname, search, hash: "" }, { replace, state: carried ?? null })
    }, [location.pathname, location.search, navigate, defaultKind])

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

    /** What the link names, kept as it is when the reader changes only the reference or the phone's second record. */
    const named: CompareState = { ...parsed, kind }
    const refOf = (letter: string | null) => (letter === null ? null : (selected.find((entry) => entry.letter === letter)?.column.ref ?? null))
    const choose = (refs: string[], ref: string | null) => {
        update({ ...named, explicit: true, ids: refs, ref: ref !== null && refs.includes(ref) ? ref : null, vs: parsed.vs !== null && refs.includes(parsed.vs) ? parsed.vs : null })
    }
    /** The records now picked: what the link names, or, before the reader has picked, what the page compares. */
    const current = () => (parsed.explicit ? (complete ? ids : parsed.ids) : selected.map((entry) => entry.column.ref))
    const toggleMany = (refs: readonly string[], on: boolean) => {
        const now = current()
        const next = on ? [...now, ...refs.filter((ref) => !now.includes(ref))].slice(0, MAX_SELECTED) : now.filter((id) => !refs.includes(id))
        choose(next, parsed.ref)
    }
    const toggle = (ref: string, on: boolean) => toggleMany([ref], on)
    const remove = (ref: string, index: number) => {
        refocus.current = index
        toggle(ref, false)
    }
    const switchKind = (next: CompareKind) => {
        const kept = { ...parsed.kept }
        kept[kind] = parsed.explicit || parsed.ref !== null ? { ids: parsed.explicit ? parsed.ids : null, ref: parsed.ref } : undefined
        const back = kept[next]
        delete kept[next]
        update({ kind: next, explicit: back?.ids != null, ids: back?.ids ?? [], ref: back?.ref ?? null, vs: null, kept, curve: parsed.curve })
    }

    const name = <SpeciesFace smiles={species.canonical_smiles} />
    const total = data ? data.thermo.records.length + data.statmech.records.length : 0
    const pickerRows = useMemo<SpeciesValueRow[]>(() => (data ? speciesValueRows(data).filter((row) => row.kind === kind) : []), [data, kind])

    // The phone shows two records: the reference (or the first letter) and one other, chosen by the reader.
    const left = reference ?? selected[0]?.letter ?? null
    const others = selected.filter((entry) => entry.letter !== left)
    const right = others.find((entry) => entry.column.ref === parsed.vs)?.letter ?? others[0]?.letter ?? null
    const shown = useMemo(() => (phone && left !== null && right !== null ? selected.filter((entry) => entry.letter === left || entry.letter === right) : selected), [phone, left, right, selected])
    const shownReference = reference !== null && shown.some((entry) => entry.letter === reference) ? reference : null
    const comparison = useMemo(() => speciesComparison(kind, shown, shownReference), [kind, shown, shownReference])
    const shownSubjects = useMemo(() => speciesSubjects(shown), [shown])
    const selectedSubjects = useMemo(() => speciesSubjects(selected), [selected])
    const differs = useMemo(() => provenanceRows(shown.map((entry) => entry.column)), [shown])

    // Curves are drawn for every selected record, also on a phone, each only inside its own range.
    const quantity: ThermoQuantity = parsed.curve ?? "cp"
    const setQuantity = (which: ThermoQuantity) => update({ ...named, curve: which === "cp" ? null : which }, true)
    const curveRecords = useMemo(() => (kind === "thermo" ? selected.flatMap((entry) => (entry.column.thermo ? [entry.column.thermo] : [])) : []), [kind, selected])
    const curves = useMemo<LetteredCurves | null>(() => {
        if (kind !== "thermo" || curveRecords.length < 2 || curveRecords.length !== selected.length) return null
        const referenceIndex = reference === null ? -1 : selected.findIndex((entry) => entry.letter === reference)
        const reasons = guardsFor(selected.map((entry) => entry.column), referenceIndex < 0 ? null : referenceIndex)
        const blocked: Record<string, string> = {}
        reasons.forEach((reason, index) => { if (reason) blocked[curveRecords[index].thermo_ref] = guardWords(reason) })
        return {
            letters: selected.map((entry, index) => ({ ref: curveRecords[index].thermo_ref, letter: entry.letter })),
            reference: referenceIndex < 0 ? null : curveRecords[referenceIndex].thermo_ref,
            blocked,
            headingId: "compare-curves",
            compact: phone,
        }
    }, [kind, curveRecords, selected, reference, phone])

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
    const kindCount = (which: CompareKind) => data?.[which].records.length ?? 0

    const message = (() => {
        if (columns.length === 0) return `No ${KIND_WORDS[kind].toLowerCase()} records are deposited for this molecule.`
        if (columns.length === 1) return `Only one ${KIND_WORDS[kind].toLowerCase()} record is deposited, so there is nothing to compare it with.`
        if (selected.length === 0) return "Pick two or more records to compare."
        if (selected.length === 1) return "Pick one more record to compare."
        return null
    })()
    const comparing = selected.length >= 2

    return (
        <section className="species-overview" ref={pageRef}>
            <PageShell
                identity={<>
                    <Breadcrumbs crumbs={[
                        { label: "Molecules", to: BROWSE_KIND_PATHS.species },
                        { label: name, to: `/species/${species.species_ref}` },
                        { label: "Compare" },
                    ]} />
                    <h1>Compare values for {name}</h1>
                    <p className="note" role="note">Side by side, not ranked. Pick a reference to see differences; none is picked for you. Nothing is filled in from another record.</p>
                </>}
            >
                {species.revealed.length > 0 && <HiddenRecordBanner variant="overview" kind="molecule" statuses={species.revealed} />}
                <WalkStatus
                    state={values}
                    loading="Loading the records for this molecule…"
                    failed="The records for this molecule could not be loaded. Each version's page still shows its own."
                />
                {data && <LicenceNoticesFor response={{ license_notices: { ...data.thermo.licenseNotices, ...data.statmech.licenseNotices } }} />}
                {data && total === 0 && <p className="empty-projection">No thermochemistry or statistical mechanics records are deposited for this molecule.</p>}
                {data && total > 0 && (
                    <>
                        <ListNotes
                            lists={[["thermochemistry", data.thermo], ["statistical mechanics", data.statmech]]}
                            rest={() => "Each version's page lists its own."}
                        />
                        <div className="compare-kinds" role="group" aria-label="Kind of record to compare">
                            {KINDS.map((which) => (
                                <button key={which} type="button" className="compare-kind-button" aria-pressed={kind === which} onClick={() => switchKind(which)}>
                                    {KIND_WORDS[which]} <span className="compare-kind-count">{kindCount(which)}</span>
                                </button>
                            ))}
                        </div>
                        {(notice?.dropped ?? 0) > 0 && (
                            <p className="note" role="status">
                                {notice?.dropped} {plural(notice?.dropped ?? 0, "record", "records")} from the link {plural(notice?.dropped ?? 0, "is", "are")} not among this molecule's records, so {plural(notice?.dropped ?? 0, "it was", "they were")} left out.
                            </p>
                        )}
                        {(notice?.overLimit ?? 0) > 0 && (
                            <p className="note" role="status">{notice?.overLimit} {plural(notice?.overLimit ?? 0, "record", "records")} from the link {plural(notice?.overLimit ?? 0, "was", "were")} left out: a comparison holds at most {MAX_SELECTED}.</p>
                        )}
                        {unverified > 0 && (
                            <p className="note" role="status">{unverified} {plural(unverified, "record", "records")} from the link {plural(unverified, "is", "are")} not among the records loaded here, which stop at the first {columns.length.toLocaleString("en-US")}; {plural(unverified, "it is", "they are")} kept in the link but not shown.</p>
                        )}
                        <section aria-labelledby="compare-pick">
                            <SectionHeading id="compare-pick" intro="Tick the records to compare. Identical records are one row until opened.">Records</SectionHeading>
                            {columns.length > 0 && (
                                <>
                                    <OrderNote order={numbersOrderSentence([{ kind, sort: data[kind].sort }])} />
                                    <NumbersTable<SpeciesValueRow>
                                        rows={pickerRows}
                                        caption="Records to compare, one row per record"
                                        label="Records to compare"
                                        groupLabels={NO_LABELS}
                                        hrefs={valueRecordLinks}
                                        tableIds={{ [kind]: kind }}
                                        listComplete={{ [kind]: complete }}
                                        selection={{ [kind]: { selected: new Set(selected.map((entry) => entry.column.ref)), onToggle: toggle, onToggleMany: toggleMany, limit: MAX_SELECTED } }}
                                        versionName={(row) => (row.entryRef ? rowNames.get(row.entryRef) ?? "Another version" : "Version not stated by the archive")}
                                        version={(row) => (row.entryRef
                                            ? <Link to={`/species-entries/${row.entryRef}`}>{rowNames.get(row.entryRef) ?? "Another version"}</Link>
                                            : <>Version not stated by the archive</>)}
                                    />
                                </>
                            )}
                            {message && <p className={columns.length === 0 ? "empty-projection" : "note"}>{message}</p>}
                        </section>
                        {comparing && (
                            <>
                                <section aria-labelledby="compare-selected">
                                    <SectionHeading id="compare-selected">Selected records</SectionHeading>
                                    <SelectedStrip columns={selectedSubjects} implicit={implicit} onRemove={remove} />
                                    <ReferenceControl columns={selectedSubjects} reference={reference} onChange={(letter) => update({ ...named, ref: refOf(letter) })} />
                                    <p className="compare-share">
                                        <button type="button" className="compare-link-button" onClick={copyLink}>Copy link to this comparison</button>
                                        <span role="status">{copyStatus}</span>
                                    </p>
                                </section>
                                <section>
                                    <SectionHeading
                                        id="compare-values"
                                        intro={kind === "thermo" ? "As deposited. Heat capacity only where two records have a point, inside each record's range." : "Scalar values only; frequencies and torsions are on each record's page."}
                                    >
                                        {`${KIND_WORDS[kind]} compared`}
                                    </SectionHeading>
                                    {phone && left !== null && right !== null && <PairChooser columns={selectedSubjects} left={left} right={right} onRight={(letter) => update({ ...named, vs: refOf(letter) }, true)} />}
                                    <AlignedTable columns={shownSubjects} rows={comparison.rows} grid={comparison.grid} guards={comparison.guards} reference={shownReference} label={`${KIND_WORDS[kind]} compared`} />
                                </section>
                                {curves && (
                                    <section aria-labelledby="compare-curves">
                                        <SectionHeading id="compare-curves" intro="One line per selected record. Pick a reference to see the others against it.">Curves</SectionHeading>
                                        <div className="compare-curve-tabs" role="group" aria-label="Quantity to draw">
                                            {QUANTITIES.map((which) => (
                                                <button key={which} type="button" className="compare-kind-button" aria-pressed={quantity === which} onClick={() => setQuantity(which)}>{QUANTITY_BUTTONS[which]}</button>
                                            ))}
                                        </div>
                                        <ThermoCpChart records={curveRecords} conformers={NO_CONFORMERS} selectedConformerGroupRef={null} quantity={quantity} curves={curves} />
                                        <p className="note">
                                            Each line runs only inside its own record's temperature range. {THERMO_QUANTITY_WORDS[quantity]} is drawn through the deposited points{quantity === "cp" ? ", with the fitted curve where the record has one" : ""}; nothing is filled in from another record.
                                        </p>
                                    </section>
                                )}
                                <section aria-labelledby="compare-differs">
                                    <SectionHeading id="compare-differs" intro="Levels, programs and settings behind the numbers; rows that match are left out.">What differs</SectionHeading>
                                    <ProvenanceDiff columns={shownSubjects} rows={differs} asList={phone} />
                                </section>
                            </>
                        )}
                    </>
                )}
            </PageShell>
        </section>
    )
}

const NO_LABELS = new Map<string, string>()
const NO_CONFORMERS: ConformerProjection[] = []
