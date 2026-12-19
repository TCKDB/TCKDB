import { useCallback, useMemo } from "react"
import { Link, useLocation, useNavigate } from "react-router-dom"
import "../data-table.css"
import "../entry-numbers.css"
import type { ConformerProjection } from "../api/speciesEntryApi"
import { conformerLabel } from "../domain/conformerEvidence"
import { numbersOrderSentence, statmechRow, thermoRow, transportRow, type NumberKind } from "../domain/entryNumbers"
import { PREVIEW_ROWS } from "../api/entryNumbersApi"
import { useEntryNumbers } from "../hooks/useEntryNumbers"
import { useSpeciesOverview } from "../hooks/useSpeciesOverview"
import { useScrollToHash } from "../hooks/useScrollToHash"
import { SectionHeading } from "./PageSections"
import { OrderNote } from "./OrderNote"
import { MAX_SELECTED, NOTHING_PICKED, parsePicked, writePicked, type CompareKind, type PickedRecords } from "../domain/compareState"
import { RECORD_KIND_NOUN } from "../domain/recordWords"
import { ListNotes, NumbersTable, WalkStatus } from "./NumbersTable"
import { CompareTray, type TrayKind } from "./compare/CompareTray"
import { baseSearch, recordSearch } from "./table/pendingSearch"

/** The tables of this page that carry a filter toolbar, each under its own prefix in the query string. */
const TABLE_IDS = { thermo: "thermo", statmech: "statmech", transport: "transport" } as const

/** The link to the molecule's compare page: this entry holds two records of a kind, or one that another version also has. */
function CompareLink({ speciesRef, entryRef, thermo, statmech }: { speciesRef: string; entryRef: string; thermo: number; statmech: number }) {
    const state = useSpeciesOverview(speciesRef)
    const others = state.status === "ready" && state.speciesRef === speciesRef ? state.species.entries.filter((entry) => entry.species_entry_ref !== entryRef) : []
    const offered = thermo >= 2 || statmech >= 2
        || (thermo >= 1 && others.some((entry) => entry.availability.has_thermo))
        || (statmech >= 1 && others.some((entry) => entry.availability.has_statmech))
    if (!offered) return null
    return <p><Link className="compare-link" to={`/species/${speciesRef}/compare`}>Compare these values</Link></p>
}

const PICKED_KINDS: readonly CompareKind[] = ["thermo", "statmech"]

/** The refs after ticking or unticking some, in the order ticked and no more than a comparison holds. */
function tick(current: readonly string[], refs: readonly string[], on: boolean): string[] {
    return on ? [...current, ...refs.filter((ref) => !current.includes(ref))].slice(0, MAX_SELECTED) : current.filter((ref) => !refs.includes(ref))
}

/** "Thermo records 3 and 1": the records' places in their list, in the order they were ticked. */
function pickedNames(kind: CompareKind, refs: readonly string[], listed: readonly string[]): string {
    const noun = RECORD_KIND_NOUN[kind]
    const places = refs.map((ref) => listed.indexOf(ref) + 1).filter((place) => place > 0)
    if (places.length < 2 || listed.length < 2) return places.length === 1 && listed.length > 1 ? `${noun} ${places[0]}` : noun
    const text = places.length > 1 ? `${places.slice(0, -1).join(", ")} and ${places.at(-1)}` : String(places[0])
    return `${noun}s ${text}`
}

/** Every thermo, statmech and transport record of this entry with its values, levels, programs and review status. */
export function EntryNumbers({ entryRef, entryPath, conformerQuery, conformers, speciesRef, compact = false }: {
    entryRef: string
    entryPath: string
    /** `?conformer=...` of the shape on screen, kept on same-page links so a link does not change the selection. */
    conformerQuery: string
    conformers: ConformerProjection[]
    /** The molecule, whose compare page is offered when this entry or another version has records to set beside each other. */
    speciesRef?: string
    /** The short form for another page: a smaller heading, no grouping control, the first records only. */
    compact?: boolean
}) {
    useScrollToHash()
    const state = useEntryNumbers(entryRef, compact)
    const data = state.status === "ready" ? state.data : null
    const rows = useMemo(() => (data
        ? [...data.thermo.records.map(thermoRow), ...data.statmech.records.map(statmechRow), ...data.transport.records.map(transportRow)]
        : []), [data])
    const shownRows = compact ? rows.slice(0, PREVIEW_ROWS) : rows
    const totalRecords = data ? data.thermo.total + data.statmech.total + data.transport.total : 0
    const groupLabels = useMemo(() => new Map(conformers.map((conformer) => [conformer.conformer_group.conformer_group_ref, conformerLabel(conformer)])), [conformers])
    const location = useLocation()
    const navigate = useNavigate()
    const pickable = !compact && Boolean(speciesRef)
    // The records ticked live in the query string (`pick.thermo`, `pick.statmech`), so Back and a reload keep them.
    const picked = useMemo<PickedRecords>(() => {
        const named = parsePicked(location.search)
        const listed = (kind: CompareKind) => new Set(rows.filter((row) => row.kind === kind).map((row) => row.ref))
        return { thermo: named.thermo.filter((ref) => listed("thermo").has(ref)), statmech: named.statmech.filter((ref) => listed("statmech").has(ref)) }
    }, [location.search, rows])
    const pick = useCallback((change: (current: PickedRecords) => PickedRecords) => {
        const base = baseSearch(location.search)
        const search = writePicked(base, change(parsePicked(base)))
        recordSearch(location.search, search)
        navigate({ pathname: location.pathname, search, hash: "" }, { replace: true })
    }, [location.pathname, location.search, navigate])
    const selection = useMemo(() => (pickable
        ? Object.fromEntries(PICKED_KINDS.map((kind) => [kind, {
            selected: new Set(picked[kind]),
            limit: MAX_SELECTED,
            onToggle: (ref: string, on: boolean) => pick((current) => ({ ...current, [kind]: tick(current[kind], [ref], on) })),
            onToggleMany: (refs: string[], on: boolean) => pick((current) => ({ ...current, [kind]: tick(current[kind], refs, on) })),
        }]))
        : undefined), [pickable, picked, pick])
    const trayKinds: TrayKind[] = PICKED_KINDS.map((kind) => ({
        kind, refs: picked[kind], names: pickedNames(kind, picked[kind], rows.filter((row) => row.kind === kind).map((row) => row.ref)),
    }))
    const clearPicked = () => {
        pick(() => NOTHING_PICKED)
        // The bar that held focus goes; focus moves to the section's heading rather than to the top of the page.
        const heading = document.getElementById("entry-numbers")
        heading?.setAttribute("tabindex", "-1")
        heading?.focus()
    }
    const tabPath = (kind: NumberKind) => `${entryPath.replace(/\/(geometry|sp|statmech|thermo|transport)$/, "")}/${kind}`
    return (
        <section className="entry-numbers" aria-labelledby="entry-numbers">
            <SectionHeading
                id="entry-numbers"
                subsection={compact}
            >
                Numbers for this entry
            </SectionHeading>
            <WalkStatus state={state} loading="Loading the numbers for this entry…" failed="The numbers for this entry could not be loaded. The tabs below still show each record." />
            {data && rows.length === 0 && (
                <p className="empty-projection">
                    {data.thermo.referenceNotShown || data.statmech.referenceNotShown || data.transport.referenceNotShown
                        ? "No TCKDB scientific thermochemistry, statistical mechanics or transport records for this entry."
                        : "No thermochemistry, statistical mechanics or transport records are deposited for this entry."}
                </p>
            )}
            {data && rows.length > 0 && (
                <>
                    <OrderNote order={numbersOrderSentence((["thermo", "statmech", "transport"] as const)
                        .filter((kind) => data[kind].records.length > 0)
                        .map((kind) => ({ kind, sort: data[kind].sort })))}
                    />
                    {!compact && speciesRef && (
                        <CompareLink speciesRef={speciesRef} entryRef={entryRef} thermo={data.thermo.records.length} statmech={data.statmech.records.length} />
                    )}
                    {!compact && <ListNotes
                        lists={[["thermochemistry", data.thermo], ["statistical mechanics", data.statmech], ["transport", data.transport]]}
                        rest={(label) => `All in the ${label.charAt(0).toUpperCase()}${label.slice(1)} tab.`}
                    />}
                    {compact && totalRecords > shownRows.length && (
                        <p className="note">Showing the first {shownRows.length} of {totalRecords.toLocaleString("en-US")} records. <Link to={entryPath}>All records on the molecule page</Link></p>
                    )}
                    <NumbersTable
                        compact={compact}
                        rows={shownRows}
                        caption="Numbers for this entry, one row per record"
                        label="Table of numbers"
                        groupLabels={groupLabels}
                        selection={selection}
                        tableIds={compact ? undefined : TABLE_IDS}
                        listComplete={{ thermo: !data.thermo.capped, statmech: !data.statmech.capped, transport: !data.transport.capped }}
                        hrefs={(row) => {
                            const query = row.conformerGroupRef ? `?conformer=${encodeURIComponent(row.conformerGroupRef)}` : conformerQuery
                            return { to: `${tabPath(row.kind)}${query}#${row.kind}-heading-${row.ref}`, entryPath }
                        }}
                    />
                    {pickable && speciesRef && <CompareTray speciesRef={speciesRef} kinds={trayKinds} onClear={clearPicked} />}
                </>
            )}
        </section>
    )
}

