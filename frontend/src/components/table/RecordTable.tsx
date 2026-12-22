import {
    getCoreRowModel, getFacetedRowModel, getFacetedUniqueValues, getFilteredRowModel, getSortedRowModel, useReactTable,
    type ColumnDef, type ColumnFiltersState, type SortingState,
} from "@tanstack/react-table"
import { Fragment, useEffect, useId, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react"
import { useLocation } from "react-router-dom"
import { useAnnounce } from "../../hooks/useAnnounce"
import { RECORD_LIST_QUERY, useMediaQuery } from "../../hooks/useMediaQuery"
import { useOverflows } from "../../hooks/useOverflows"
import { SUPPRESS_SCROLL_SPY_EVENT } from "../../hooks/useScrollToHash"
import { alignmentPads, alignmentPoints } from "../../domain/quantityFormat"
import "../../entry-numbers.css" // the entry-numbers-* classes this table emits
import "../../record-table.css"
import {
    boundColumns, columnPriority, coversColumnId, facetColumnId, facetColumns, filterOf, hasGroupRange, rangeColumnId, sortColumn,
    type CellContext, type FacetDef, type FacetOptionDef, type GroupingDef, type RecordColumn, type Shown,
} from "./columns"
import type { FacetOption } from "./FacetMenu"
import { FilterBar, type FacetView } from "./FilterBar"
import { FilterSheet } from "./FilterSheet"
import { FilterChips, FilterSummary, type FilterChip } from "./FilterSummary"
import { RECORDS, type Noun } from "./nouns"
import { GroupHeader, GroupRange } from "./GroupHeader"
import { toDisplay } from "./boundFormat"
import { CoverFilter, RangeFilter } from "./RangeFilter"
import { RecordList } from "./RecordList"
import { columnRange, layoutRows } from "./rowLayout"
import { useTableDensity } from "./useTableDensity"
import { useTableUrlState, type Dropped, type FacetCheck, type FacetShape, type ValidView } from "./useTableUrlState"
import { ViewControls, type UnitChoice } from "./ViewControls"

/** What a ticked token says: its option's words, or the token itself when no record has it. */
function orphanText(options: readonly FacetOptionDef[], token: string, orphan?: (token: string) => string): string {
    return options.find((candidate) => candidate.tokens.includes(token))?.label ?? orphan?.(token) ?? token
}

/** More rows than this and the box gets a height of its own, so the header can stay in view while the rows scroll. */
export const TALL_ROWS = 12

/** What a table's columns may depend on: the unit the reader chose. */
export type TableView = { unit: string }

/** Rows the reader ticks to compare: the ids ticked, what a tick does, how a row is named and how many a comparison holds. */
export type RecordSelection<R> = {
    selected: ReadonlySet<string>
    onToggle: (rowId: string, on: boolean) => void
    /** Ticks or unticks every record of a row of identical records at once; falls back to `onToggle` for each. */
    onToggleMany?: (rowIds: string[], on: boolean) => void
    /** The record's name, for its checkbox: "Select <name> to compare". */
    label: (row: R) => string
    /** No more than this many may be ticked; the unticked boxes are disabled and a note says so. */
    limit?: number
}

const NO_FACETS: readonly FacetDef<never>[] = []
const NO_GROUPINGS: readonly GroupingDef<never>[] = []
const NO_UNITS: readonly UnitChoice[] = []
const notRankedNote = (noun: Noun) => `Groups follow the order their first ${noun.one} has in the archive's list. The order is not a ranking.`
const BOUND_NOTE = "Records that do not state a value for a filtered column are hidden."

/** What a capped list says of its filters: the ones above search the server's records, bar those only the loaded rows can answer. */
function serverNote<R>(server: { total: number; localOnly?: readonly string[] }, facets: readonly FacetDef<R>[]): string {
    const total = server.total.toLocaleString("en-US")
    const local = (server.localOnly ?? []).map((id) => facets.find((facet) => facet.id === id)?.label ?? id)
    if (local.length === 0) return `The filters above search all ${total} records on the server.`
    return `The filters above search the ${total} records on the server, except ${local.join(", ")}, which ${local.length === 1 ? "applies" : "apply"} only to the records loaded.`
}

/**
 * The one table of the archive's record lists: a native table in a focusable scroll box, with a sticky header and
 * record column, sort buttons and, when it has an id, filters above it whose state lives in the URL. With `views` it
 * also offers grouping, collapse of identical records, columns and density (kept in component state when it has no id).
 * Under the phone width the same rows, columns, filters and sort are drawn as a list of records, with a Filter button
 * and a Sort select in place of the toolbar and the header buttons. It is the only file that talks to the table
 * library; pages hand it rows and columns.
 */
export function RecordTable<R>({
    rows, columns, rowId, caption, label, tableId, facets = NO_FACETS as readonly FacetDef<R>[], groupings = NO_GROUPINGS as readonly GroupingDef<R>[],
    identity, units = NO_UNITS, unitNotes, views = false, detail, collapsedRecord, legend, footnote, complete = false,
    nameOf, listHeading = 4, noun = RECORDS, defaultOpenRow = null, openOnHash = false, selection, tableDomId, server,
}: {
    /** Every row of the list, in the archive's order. */
    rows: readonly R[]
    /** The columns, or a function of the view (the unit the reader chose) for columns that convert. */
    columns: readonly RecordColumn<R>[] | ((view: TableView) => readonly RecordColumn<R>[])
    rowId: (row: R) => string
    caption: string
    label: string
    /** Turns on sorting and the toolbar, and keeps their state in the URL under this id. */
    tableId?: string
    facets?: readonly FacetDef<R>[]
    groupings?: readonly GroupingDef<R>[]
    /** Rows with the same identity are shown as one row of "N identical records" until opened. */
    identity?: (row: R) => string
    /** The unit choices of the toolbar; the first is the default. */
    units?: readonly UnitChoice[]
    /** A line under the table for a unit that is not the deposited one, by unit id. */
    unitNotes?: Readonly<Record<string, string>>
    /** Show the layout controls (group by, collapse, columns, density), even without a table id. */
    views?: boolean
    /** What a row's detail row holds; the row's method cell opens it. `members` is every row of a collapsed row, else empty. */
    detail?: (row: R, members: readonly R[], context: { compact: boolean; list?: boolean }) => ReactNode
    /** What a collapsed row's record cell says: its members' names, and what is shared by them (status, version). */
    collapsedRecord?: (rows: readonly R[], context: { compact: boolean }) => { names: string; shared: ReactNode }
    /** A line shown above the table while the rows are compact; `shown` is every row passing the filters. */
    legend?: (shown: readonly R[]) => ReactNode
    /** A line under the table that depends on what it shows: the rows left after the filters and the ids of the columns shown. */
    footnote?: (shown: readonly R[], columnIds: ReadonlySet<string>) => ReactNode
    /** The list is every record there is, so a filter value from a link that matches none may be dropped. */
    complete?: boolean
    /** A record's name, for the screen reader's name of its More button in the list. Default: the row's id. */
    nameOf?: (row: R) => string
    /** The heading level of a record in the list; a page puts it one below its own heading of the table. */
    listHeading?: 3 | 4 | 5
    /** What a row is called in counts and notes, when it is not a record. */
    noun?: Noun
    /** The row whose detail is open when the table first draws, as `rowId` names it (a list's More panel on a phone). */
    defaultOpenRow?: string | null
    /** A link to a row (`#<row id>`) also opens that row's detail, not only the collapsed row or group that holds it. */
    openOnHash?: boolean
    /** A checkbox in each record's header cell (and on line 1 of its list entry); a collapsed row of identical records has one that ticks its first member. */
    selection?: RecordSelection<R>
    /** The id of the `<table>` (of the list of records on a phone), for a link or a description that points at it. */
    tableDomId?: string
    /** The list is cut short of this many records; its filters were sent to the server and search all of them, except the facets in `localOnly` (ids), which apply to the loaded rows only. */
    server?: { total: number; localOnly?: readonly string[] }
}) {
    const domId = useId()
    const boxRef = useRef<HTMLDivElement | null>(null)
    const toolbarRef = useRef<HTMLDivElement | null>(null)
    const asList = useMediaQuery(RECORD_LIST_QUERY)
    const overflows = useOverflows(boxRef, !asList)
    const announce = useAnnounce()
    const location = useLocation()
    const [density, setDensity] = useTableDensity()
    const [openRow, setOpenRow] = useState<string | null>(defaultOpenRow)
    const [opened, setOpened] = useState<ReadonlySet<string>>(new Set())
    const [closedGroups, setClosedGroups] = useState<ReadonlySet<string>>(new Set())
    const [boxInline, setBoxInline] = useState(0)
    const [dropped, setDropped] = useState<Dropped>({ values: 0, sort: false })
    const interactive = Boolean(tableId)
    const activeFacets = useMemo(() => (tableId ? facets : (NO_FACETS as readonly FacetDef<R>[])), [tableId, facets])

    const shapes = useMemo<FacetShape[]>(() => activeFacets.map((facet) => ({ id: facet.id })), [activeFacets])
    const url = useTableUrlState(tableId ?? null, shapes)
    const { state } = url

    const unitId = units.some((choice) => choice.id === state.unit) ? (state.unit as string) : (units[0]?.id ?? "")
    const resolved = useMemo(() => (typeof columns === "function" ? columns({ unit: unitId }) : columns), [columns, unitId])

    // A column is shown when it is always shown, or on by default and not hidden, or turned on by the reader.
    const defaultShown = (column: RecordColumn<R>) => columnPriority(column) < 3
    const isShown = (column: RecordColumn<R>) => columnPriority(column) === 1
        || (defaultShown(column) ? !state.cols.hide.includes(column.id) : state.cols.show.includes(column.id))
    const visible = useMemo(() => resolved.filter(isShown),
        // eslint-disable-next-line react-hooks/exhaustive-deps
        [resolved, state.cols])
    const hideable = useMemo(() => resolved.filter((column) => columnPriority(column) !== 1), [resolved])

    const sortableIds = useMemo(() => new Set(resolved.filter((column) => column.value).map((column) => column.id)), [resolved])
    const boundIds = useMemo(() => new Set(resolved.filter((column) => filterOf(column) === "range").map((column) => column.id)), [resolved])
    const grouping = useMemo(() => groupings.find((candidate) => candidate.id === state.group) ?? null, [groupings, state.group])
    const tableColumns = useMemo<ColumnDef<R>[]>(
        () => [...resolved.filter((column) => column.value).map(sortColumn), ...facetColumns(activeFacets), ...boundColumns(resolved)],
        [resolved, activeFacets],
    )
    const coverColumn = useMemo(() => resolved.find((column) => filterOf(column) === "covers" && column.range), [resolved])
    const columnFilters = useMemo<ColumnFiltersState>(() => [
        ...activeFacets.flatMap((facet) => {
            const selection = state.filters[facet.id]
            return selection && selection.values.length > 0 ? [{ id: facetColumnId(facet.id), value: selection.values }] : []
        }),
        ...Object.entries(state.ranges).flatMap(([id, bounds]) => (boundIds.has(id) ? [{ id: rangeColumnId(id), value: bounds }] : [])),
        ...(coverColumn && state.covers ? [{ id: coversColumnId(coverColumn.id), value: state.covers }] : []),
    ], [activeFacets, state.filters, state.ranges, state.covers, boundIds, coverColumn])
    const sorting = useMemo<SortingState>(() => (state.sort && sortableIds.has(state.sort.id) ? [{ id: state.sort.id, desc: state.sort.desc }] : []), [state.sort, sortableIds])

    const table = useReactTable<R>({
        data: rows as R[],
        columns: tableColumns,
        state: { sorting, columnFilters },
        getRowId: (row) => rowId(row),
        getCoreRowModel: getCoreRowModel(),
        getFilteredRowModel: getFilteredRowModel(),
        getSortedRowModel: getSortedRowModel(),
        getFacetedRowModel: getFacetedRowModel(),
        getFacetedUniqueValues: getFacetedUniqueValues(),
        enableSortingRemoval: true,
    })
    const shownRows = table.getRowModel().rows.map((row) => row.original)

    // What a link brought is checked once per page load, when the table first has its data: values of an older format
    // are translated and, for a whole list, values no record has are dropped. What the reader sets afterwards is never
    // checked, so a filter that leaves no record stays, however often the table is mounted again.
    const facetOptions = useMemo(() => activeFacets.map((facet) => facet.options(rows)), [activeFacets, rows])
    const facetChecks = useMemo(() => Object.fromEntries(activeFacets.map((facet): [string, FacetCheck] => [facet.id, {
        known: new Set(rows.flatMap((row) => facet.values(row))),
        legacy: facet.legacy ? (value, role) => facet.legacy?.(rows, value, role) ?? [] : undefined,
        adopts: facet.adopts,
    }])), [activeFacets, rows])
    useEffect(() => {
        if (!tableId || rows.length === 0) return
        const valid: ValidView = {
            numeric: boundIds,
            groups: new Set(groupings.map((candidate) => candidate.id)),
            columns: new Set(hideable.map((column) => column.id)),
            units: new Set(units.map((choice) => choice.id)),
        }
        const gone = url.reconcileLink({ facets: facetChecks, complete, sortable: sortableIds, valid })
        if (gone && (gone.values > 0 || gone.sort)) setDropped(gone)
    }, [tableId, complete, rows, facetChecks, url, sortableIds, boundIds, groupings, hideable, units])

    // Each facet's options are those of every record; a count follows the other filters. The bar lists the options
    // that have a record under them, and keeps one the reader unticked in an open panel until the panel is reopened.
    const tickedByFacet = useMemo(() => Object.fromEntries(Object.entries(state.filters).map(([id, selection]) => [id, selection.values])), [state.filters])
    const facetStates = useMemo(() => activeFacets.map((facet, index) => {
        const selected = state.filters[facet.id]?.values ?? []
        const chosen = new Set(selected)
        const present = (table.getColumn(facetColumnId(facet.id))?.getFacetedRowModel().rows ?? []).map((row) => new Set(facet.values(row.original)))
        const allowed = facet.within?.(rows, tickedByFacet) ?? null
        const all = facetOptions[index].map((option): FacetOption => {
            const ticked = option.tokens.some((token) => chosen.has(token))
            // An option the other filters rule out is counted as none, unless it is ticked, which keeps its true count.
            const ruledOut = allowed !== null && !ticked && !option.tokens.some((token) => allowed.has(token))
            return {
                id: option.id, tokens: option.tokens, label: option.label,
                count: ruledOut ? 0 : present.filter((tokens) => option.tokens.some((token) => tokens.has(token))).length,
                ticked,
                ...(ruledOut ? { ruledOut } : {}),
            }
        })
        const covered = new Set(all.filter((option) => option.ticked).flatMap((option) => option.tokens))
        const entries = [
            ...all.filter((option) => option.ticked).map((option) => ({ key: option.id, text: option.label, tokens: [...option.tokens] })),
            ...selected.filter((token) => !covered.has(token)).map((token) => ({
                key: token, text: orphanText(facetOptions[index], token, facet.orphan), tokens: [token],
            })),
        ]
        const view: FacetView = {
            id: facet.id, label: facet.label, options: all, selected: entries.length,
            emptyNote: facet.emptyNote, more: facet.more,
        }
        return { facet, view, entries }
    // `table` is stable; the faceted counts follow the filters, which are in `columnFilters`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }), [activeFacets, facetOptions, state.filters, tickedByFacet, columnFilters, rows])
    // A facet that asks to hide when empty has no button while no record gives it an option and nothing is ticked; its chips stay in `facetStates`.
    const facetViews = useMemo(() => facetStates.filter(({ facet, view }) => !(facet.hideEmpty && view.options.length === 0 && view.selected === 0)).map((entry) => entry.view), [facetStates])

    const toggleOption = (facetId: string, option: FacetOption) => {
        url.setValues(facetId, (selected) => (option.tokens.some((token) => selected.includes(token))
            ? selected.filter((token) => !option.tokens.includes(token))
            : [...selected, ...option.tokens]))
    }

    const boundText = (column: RecordColumn<R>, bounds: { min?: number; max?: number }): string => {
        const scale = column.scale ?? 1
        const unit = column.unit ? ` ${column.unit}` : ""
        if (bounds.min !== undefined && bounds.max !== undefined) return `${toDisplay(bounds.min, scale)} to ${toDisplay(bounds.max, scale)}${unit}`
        if (bounds.min !== undefined) return `at least ${toDisplay(bounds.min, scale)}${unit}`
        return `at most ${toDisplay(bounds.max, scale)}${unit}`
    }

    const chips = useMemo<FilterChip[]>(() => {
        const facetChips = facetStates.flatMap(({ facet, entries }) => entries.map((entry) => ({
            key: `${facet.id}:${entry.key}`,
            text: `${facet.chipLabel}: ${entry.text}`,
            onRemove: () => {
                url.setValues(facet.id, (current) => current.filter((token) => !entry.tokens.includes(token)))
                focusToolbar()
            },
        })))
        const rangeChips = Object.entries(state.ranges).flatMap(([id, bounds]) => {
            const column = resolved.find((candidate) => candidate.id === id && boundIds.has(id))
            return column ? [{ key: `range:${id}`, text: `${column.header}: ${boundText(column, bounds)}`, onRemove: () => { url.setRange(id, null); focusToolbar() } }] : []
        })
        const coverChips = coverColumn && state.covers
            ? [{
                key: "covers",
                text: state.covers.to === undefined ? `Covers ${state.covers.from} K` : `Covers ${state.covers.from} to ${state.covers.to} K`,
                onRemove: () => { url.setCovers(null); focusToolbar() },
            }]
            : []
        return [...facetChips, ...rangeChips, ...coverChips]
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [facetStates, url, state.ranges, state.covers, resolved, boundIds, coverColumn])

    function focusToolbar() {
        window.setTimeout(() => toolbarRef.current?.querySelector<HTMLElement>(".record-table-facet-button")?.focus(), 0)
    }

    const filtered = chips.length > 0
    const wasFiltered = useRef(false)
    /** The record a link-driven clear was made for, until the count announcement that follows says so. */
    const clearedFor = useRef<string | null>(null)
    useEffect(() => {
        if (filtered) announce(`${shownRows.length} of ${rows.length} ${noun.many} shown`)
        else if (wasFiltered.current) {
            // One message: a second one would replace the reason for the clear before it is spoken.
            const reason = clearedFor.current === null ? "" : `Filters cleared to show ${clearedFor.current}. `
            clearedFor.current = null
            announce(`${reason}All ${rows.length} ${noun.many} shown`)
        }
        wasFiltered.current = filtered
    }, [filtered, shownRows.length, rows.length, announce, noun.many])

    const sortHeader = state.sort ? resolved.find((column) => column.id === state.sort?.id) : undefined
    const sortActive = sortHeader !== undefined && sortableIds.has(sortHeader.id)

    // The note under the toolbar mounts already filled, which a screen reader may not read; a change of sort is spoken here.
    const sortText = sortActive && sortHeader && state.sort ? `Sorted by you: ${sortHeader.header}, ${state.sort.desc ? "descending" : "ascending"}. This is not a recommendation.` : null
    const lastSortText = useRef(sortText)
    useEffect(() => {
        if (sortText !== lastSortText.current) {
            lastSortText.current = sortText
            announce(sortText ?? "Back in the archive's order.")
        }
    }, [sortText, announce])

    // Keyboard focus is scrolled clear of the sticky header and record column by their measured size.
    useEffect(() => {
        const box = boxRef.current
        if (!box) return undefined
        const measure = () => {
            const head = box.querySelector("thead")
            const column = box.querySelector("thead th.record-table-sticky")
            setBoxInline(box.clientWidth)
            if (head) box.style.scrollPaddingTop = `${head.getBoundingClientRect().height}px`
            if (column) box.style.scrollPaddingLeft = `${column.getBoundingClientRect().width}px`
        }
        measure()
        if (typeof ResizeObserver === "undefined") return undefined
        const observer = new ResizeObserver(measure)
        observer.observe(box)
        const table = box.querySelector("table")
        if (table) observer.observe(table)
        return () => observer.disconnect()
    }, [visible, rows.length, asList])

    const cycleSort = (column: RecordColumn<R>) => {
        if (!sortActive || state.sort?.id !== column.id) url.setSort({ id: column.id, desc: false })
        else if (!state.sort.desc) url.setSort({ id: column.id, desc: true })
        else url.setSort(null)
    }
    const backToArchiveOrder = () => {
        const id = state.sort?.id
        url.setSort(null)
        if (id) document.getElementById(asList ? `${domId}-sort-select` : `${domId}-sort-${id}`)?.focus()
    }

    const closeDetail = () => {
        const id = openRow
        setOpenRow(null)
        if (id) document.getElementById(`${domId}-${id}-toggle`)?.focus()
    }

    const archiveIndex = useMemo(() => new Map(rows.map((row, index) => [row, index])), [rows])
    const collapse = identity !== undefined && state.identical
    const layout = useMemo(
        () => layoutRows(shownRows, (row) => archiveIndex.get(row) ?? 0, grouping ? grouping.key : null, collapse ? identity : null),
        // `shownRows` is a new array each render; the table's own models change with these.
        // eslint-disable-next-line react-hooks/exhaustive-deps
        [table.getRowModel().rows, archiveIndex, grouping, collapse, identity],
    )

    // A link to a record that sits inside a collapsed row or a closed group opens that row or group, so the row exists to land on.
    // A record the filters hide is brought back by clearing them, with the link kept; the page then lands on it.
    const handled = useRef("")
    const [landing, setLanding] = useState<string | null>(null)
    useEffect(() => {
        const token = `${location.key}:${location.hash}`
        // Leaving the hash forgets it, so coming back to the same entry opens the record again.
        if (!location.hash) { handled.current = ""; return }
        if (handled.current === token) return
        const id = decodeURIComponent(location.hash.slice(1))
        let found = false
        const nextOpened = new Set(opened)
        const nextClosed = new Set(closedGroups)
        for (const group of layout) {
            if (!group.rows.some((row) => rowId(row) === id)) continue
            found = true
            if (group.key !== null && nextClosed.delete(group.key)) setClosedGroups(nextClosed)
            for (const item of group.items) {
                if (item.kind === "same" && item.rows.some((row) => rowId(row) === id) && !nextOpened.has(rowId(item.rows[0]))) {
                    nextOpened.add(rowId(item.rows[0]))
                    setOpened(nextOpened)
                }
            }
        }
        if (found) {
            handled.current = token
            if (openOnHash && detail) {
                setOpenRow(id)
                setLanding(id)
            }
        } else if (openOnHash && detail && filtered) {
            const hidden = rows.find((row) => rowId(row) === id)
            if (hidden !== undefined) {
                clearedFor.current = nameOf ? nameOf(hidden) : "the linked record"
                // The clear replaces the entry that named the record, so Back leaves it rather than clearing again.
                url.clearAll({ keepHash: true, replace: true })
            }
        }
    // The state read here is the state being changed; `handled` stops a second pass.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [location.key, location.hash, layout])

    // Once the linked row and its detail are drawn, the page scrolls to the row and focuses it, at once: a smooth scroll
    // started while the rest of the page is still loading stops short. Content that loads above the row afterwards moves it,
    // so the scroll is repeated as the page grows, until the reader scrolls or presses a key, or a few seconds pass.
    const settle = useRef<(() => void) | null>(null)
    useEffect(() => () => settle.current?.(), [])
    useEffect(() => {
        if (landing === null) return
        if (openRow !== landing) { setLanding(null); return }
        const target = document.getElementById(landing)
        if (!target) return
        setLanding(null)
        settle.current?.()
        if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "-1")
        let reached = 0
        const reach = () => {
            window.dispatchEvent(new Event(SUPPRESS_SCROLL_SPY_EVENT))
            target.scrollIntoView?.({ block: "start", behavior: "instant" })
            reached = window.scrollY
        }
        target.focus({ preventScroll: true })
        reach()
        const events = ["wheel", "touchstart", "keydown", "pointerdown"] as const
        const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(reach)
        observer?.observe(document.body)
        const stop = () => {
            observer?.disconnect()
            window.clearTimeout(timer)
            for (const name of events) window.removeEventListener(name, stop, true)
            window.removeEventListener("scroll", moved)
            settle.current = null
        }
        // A scroll this effect did not make (a dragged scrollbar) ends it as well.
        const moved = () => { if (Math.abs(window.scrollY - reached) > 2) stop() }
        const timer = window.setTimeout(stop, 3000)
        for (const name of events) window.addEventListener(name, stop, true)
        window.addEventListener("scroll", moved, { passive: true })
        settle.current = stop
    }, [landing, openRow, layout, opened, closedGroups])

    // Decimal points line up by a pad after the last digit of each cell; no digit is added to the text.
    const pads = useMemo(() => {
        const byColumn = new Map<string, Map<R, { pad: number; point: boolean }>>()
        for (const column of visible) {
            if (column.type !== "quantity" || !column.shown || column.unitInCell) continue
            const cells = shownRows.map((row) => {
                const shown = column.shown?.(row)
                return shown ? { value: shown.text, exponent: shown.exponent } : null
            })
            const counts = alignmentPads(cells)
            const points = alignmentPoints(cells)
            byColumn.set(column.id, new Map(shownRows.map((row, index) => [row, { pad: counts[index], point: points[index] }])))
        }
        return byColumn
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [visible, table.getRowModel().rows])

    // The pad of a range row's last number, so its decimal point sits where the column's numbers have theirs.
    const rangePad = (column: RecordColumn<R>, last: Shown): { pad: number; point: boolean } => {
        const none = { pad: 0, point: false }
        if (column.type !== "quantity" || !column.shown || column.unitInCell) return none
        const cells = [...shownRows.map((row) => column.shown?.(row) ?? null), last]
            .map((shown) => (shown ? { value: shown.text, exponent: shown.exponent } : null))
        if (cells.some((cell) => cell?.value.includes("±"))) return none
        const at = cells.length - 1
        return { pad: alignmentPads(cells)[at], point: alignmentPoints(cells)[at] }
    }

    const atLimit = selection?.limit !== undefined && selection.selected.size >= selection.limit
    /** One box for one record, or for a row of identical records: ticked when every one is, half-ticked when only some are. */
    const selectBox = selection ? (ids: string[], name: string) => {
        const have = ids.filter((id) => selection.selected.has(id))
        const ticked = have.length === ids.length
        const room = selection.limit === undefined || selection.selected.size + ids.length - have.length <= selection.limit
        return (
            <input
                type="checkbox"
                className="record-table-pick"
                aria-label={`Select ${name} to compare`}
                checked={ticked}
                ref={(box) => { if (box) box.indeterminate = have.length > 0 && !ticked }}
                disabled={!ticked && !room}
                onChange={(event) => {
                    if (selection.onToggleMany) selection.onToggleMany(ids, event.target.checked)
                    else for (const id of ids) selection.onToggle(id, event.target.checked)
                }}
            />
        )
    } : undefined
    const rowIds = new Set(rows.map(rowId))
    const shownIds = new Set(shownRows.map(rowId))
    const hiddenTicked = selection ? [...selection.selected].filter((id) => rowIds.has(id) && !shownIds.has(id)).length : 0
    const identicalName = (members: readonly R[], names: string | undefined) => `${names ?? `${members.length} identical records`} (identical)`
    /** A header cell's content with the record's checkbox before it. */
    const withSelect = (box: ReactNode, content: ReactNode) => (box ? <div className="record-table-record-cell">{box}<div>{content}</div></div> : content)

    const compact = density === "compact"
    const contextFor = (key: string): CellContext => ({
        detailOpen: openRow === key, detailId: `${domId}-${key}`, toggleDetail: () => setOpenRow(openRow === key ? null : key), compact,
    })

    const dataCell = (column: RecordColumn<R>, row: R, context: CellContext) => {
        // The header's rule: a column that ends its cells on the right is numeric to the eye, whatever its type.
        const numeric = (column.type === "quantity" || column.type === "range" || column.align === "end") && column.align !== "start"
        const { pad = 0, point = false } = pads.get(column.id)?.get(row) ?? {}
        const words = (column.type === "text" || column.type === "enum") && column.align !== "end"
        const clipped = compact && words && !column.whole
        return (
            <td
                key={column.id}
                // A words cell cut short by a compact row keeps its whole text in its title.
                ref={clipped ? (cell) => {
                    if (!cell) return undefined
                    cell.title = cell.textContent ?? ""
                    return () => cell.removeAttribute("title")
                } : undefined}
                className={[column.type === "method" ? "record-table-method" : "", words ? "record-table-text" : "", words && column.whole ? "record-table-whole" : "", numeric ? "record-table-num" : ""].filter(Boolean).join(" ") || undefined}>
                {clipped ? <span className="record-table-text-clip">{column.cell(row, context)}</span> : column.cell(row, context)}
                {pad > 0 && <span className="record-table-num-pad" aria-hidden="true" data-point={point ? "" : undefined} style={{ "--pad": pad } as CSSProperties} />}
            </td>
        )
    }

    // A compact row cuts its words cells short, so its details list their whole text.
    const wordsList = (row: R, context: CellContext) => {
        const wordsColumns = visible.filter((column) => (column.type === "text" || column.type === "enum") && column.align !== "end" && !column.whole)
        if (!compact || wordsColumns.length === 0) return null
        return (
            <dl className="record-table-detail-words">
                {wordsColumns.map((column) => (
                    <div key={column.id}>
                        <dt>{column.header}</dt>
                        <dd>{column.cell(row, context)}</dd>
                    </div>
                ))}
            </dl>
        )
    }

    const detailRow = (key: string, row: R, members: readonly R[]) => detail && openRow === key && (
        <tr className="record-table-detail">
            <td id={`${domId}-${key}`} colSpan={visible.length}>
                <div className="record-table-detail-body">{wordsList(row, contextFor(key))}{detail(row, members, { compact })}</div>
            </td>
        </tr>
    )

    const renderRow = (row: R, member = false) => {
        const id = rowId(row)
        const context = contextFor(id)
        return (
            <Fragment key={id}>
                <tr id={id} className={member ? "record-table-member" : undefined}>
                    {visible.map((column) => (column.rowHeader
                        ? <th scope="row" key={column.id} className={column.align === "end" ? "record-table-sticky record-table-num" : "record-table-sticky"}>{withSelect(selectBox?.([id], selection?.label(row) ?? id), column.cell(row, context))}</th>
                        : dataCell(column, row, context)))}
                </tr>
                {detailRow(id, row, [])}
            </Fragment>
        )
    }

    const renderSame = (members: readonly R[]) => {
        const first = members[0]
        const key = rowId(first)
        const isOpen = opened.has(key)
        const context = { ...contextFor(`${key}~same`), collapsed: members.length }
        const text = collapsedRecord?.(members, { compact })
        return (
            <Fragment key={`${key}~same`}>
                <tr className="record-table-same">
                    {visible.map((column) => (column.rowHeader
                        ? (
                            <th scope="row" key={column.id} className="record-table-sticky">
                                {withSelect(selectBox?.(members.map(rowId), identicalName(members, text?.names)), (
                                    <>
                                        <button
                                            type="button"
                                            className="record-table-same-toggle"
                                            aria-expanded={isOpen}
                                            aria-controls={isOpen ? members.map(rowId).join(" ") : undefined}
                                            onClick={() => setOpened((current) => {
                                                const next = new Set(current)
                                                if (!next.delete(key)) next.add(key)
                                                return next
                                            })}
                                        >
                                            <span className="record-table-group-mark" aria-hidden="true">{isOpen ? "▾" : "▸"}</span>{" "}
                                            {members.length} identical {noun.many}
                                        </button>
                                        {text?.shared}
                                        {text && <span className="record-table-same-names">{text.names}</span>}
                                    </>
                                ))}
                            </th>
                        )
                        : dataCell(column, first, context)))}
                </tr>
                {detailRow(`${key}~same`, first, members)}
                {isOpen && members.map((member) => renderRow(member, true))}
            </Fragment>
        )
    }

    const hintId = `${domId}-hint`
    const tall = rows.length > TALL_ROWS
    const groupingChoices = groupings.map((candidate) => ({ id: candidate.id, label: candidate.label }))
    const columnChoices = hideable.map((column) => ({ id: column.id, label: column.header, visible: isShown(column) }))
    const columnsChanged = state.cols.show.length > 0 || state.cols.hide.length > 0

    const toggleColumn = (id: string, show: boolean) => {
        const column = hideable.find((candidate) => candidate.id === id)
        if (!column) return
        const base = defaultShown(column)
        const without = (list: string[]) => list.filter((entry) => entry !== id)
        const next = { show: without(state.cols.show), hide: without(state.cols.hide) }
        if (show !== base) (show ? next.show : next.hide).push(id)
        url.setColumns(next)
    }

    // The ranges and coverage of the "More filters" panel, with the extent of the data as placeholders.
    const filterable = resolved.filter((column) => filterOf(column) === "range")
    const moreContent: ReactNode = (filterable.length > 0 || coverColumn) ? (
        <>
            {coverColumn && (
                <CoverFilter
                    label={coverColumn.header}
                    covers={state.covers}
                    extent={{
                        min: columnRange(rows.map((row) => coverColumn.range?.(row) ?? null), (span) => (span ? span[0] : null)).min,
                        max: columnRange(rows.map((row) => coverColumn.range?.(row) ?? null), (span) => (span ? span[1] : null)).max,
                    }}
                    onChange={url.setCovers}
                />
            )}
            {filterable.map((column) => {
                const found = columnRange(rows, (row) => { const value = column.value?.(row); return typeof value === "number" ? value : null })
                return (
                    <RangeFilter
                        key={column.id}
                        columnId={column.id}
                        label={column.header}
                        unit={column.unit ?? null}
                        bounds={state.ranges[column.id]}
                        extent={found}
                        scale={column.scale ?? 1}
                        onChange={(bounds) => url.setRange(column.id, bounds)}
                    />
                )
            })}
        </>
    ) : undefined
    const moreCount = Object.keys(state.ranges).filter((id) => boundIds.has(id)).length + (coverColumn && state.covers ? 1 : 0)
        + facetViews.filter((facet) => facet.more).reduce((sum, facet) => sum + facet.selected, 0)
    const hasMore = moreContent !== undefined || facetViews.some((facet) => facet.more)
    const bounded = chips.some((chip) => chip.key.startsWith("range:") || chip.key === "covers")

    // The select lists the sortable columns the list shows, and the one it is sorted by even when a link hid that column.
    const sortChoices = useMemo(
        () => (interactive ? resolved.filter((column) => column.value && (visible.includes(column) || column.id === state.sort?.id)).map((column) => ({ id: column.id, header: column.header })) : []),
        [interactive, resolved, visible, state.sort?.id],
    )
    const viewControls = (phone: boolean) => (
        <ViewControls
            groupings={groupingChoices}
            group={grouping ? grouping.id : null}
            onGroup={url.setGroup}
            collapsible={identity !== undefined}
            collapsed={state.identical}
            onCollapse={url.setIdentical}
            units={units}
            unit={unitId}
            onUnit={(id) => url.setUnit(id === units[0]?.id ? null : id)}
            columns={columnChoices}
            columnsChanged={columnsChanged}
            onColumn={toggleColumn}
            onColumnsReset={() => url.setColumns({ show: [], hide: [] })}
            density={phone ? undefined : density}
            onDensity={phone ? undefined : setDensity}
            noun={noun.many}
        />
    )

    const showToolbar = asList ? (interactive || views) : ((interactive && (activeFacets.length > 0 || filtered)) || views)
    return (
        <>
            {showToolbar && (
                <div className="record-table-toolbar" ref={toolbarRef}>
                    {asList && interactive && (
                        <FilterSheet
                            facets={facetViews}
                            onToggle={toggleOption}
                            more={moreContent}
                            moreCount={moreCount}
                            views={views ? viewControls(true) : undefined}
                            count={chips.length}
                            sortChoices={sortChoices}
                            sort={sortActive ? state.sort : null}
                            onSort={url.setSort}
                            sortId={`${domId}-sort-select`}
                        />
                    )}
                    {asList && !interactive && views && viewControls(true)}
                    {!asList && interactive && activeFacets.length > 0 && (
                        <FilterBar facets={facetViews} onToggle={toggleOption} more={hasMore ? (moreContent ?? null) : undefined} moreCount={moreCount} />
                    )}
                    {!asList && views && viewControls(false)}
                    {interactive && (
                        <FilterSummary
                            shown={shownRows.length}
                            total={rows.length}
                            chips={chips}
                            dropped={dropped}
                            noun={noun}
                            note={bounded ? BOUND_NOTE : undefined}
                            empty={filtered && shownRows.length === 0}
                            onClear={() => { url.clearAll(); focusToolbar() }}
                        />
                    )}
                </div>
            )}
            {interactive && server && (
                <p className="note record-table-server">{serverNote(server, activeFacets)}</p>
            )}
            {compact && legend && shownRows.length > 0 && <p className="note record-table-legend">{legend(shownRows)}</p>}
            {grouping && <p className="note record-table-group-note">{notRankedNote(noun)}</p>}
            {selection && atLimit && <p className="note">{selection.selected.size} selected, the most a comparison holds.</p>}
            {hiddenTicked > 0 && <p className="note">{hiddenTicked} selected {hiddenTicked === 1 ? "record is" : "records are"} hidden by the filter.</p>}
            {sortText && (
                <p className="note record-table-sorted">
                    {sortText}{" "}
                    <button type="button" className="record-table-back" onClick={backToArchiveOrder}>Back to the archive's order</button>
                </p>
            )}
            {asList ? (
                <>
                    {filtered && shownRows.length === 0 && (
                        <div className="record-list-empty">
                            <p className="record-table-empty-words">No {noun.one} matches these filters.</p>
                            <div className="record-table-empty-chips"><FilterChips chips={chips} onClear={() => { url.clearAll(); focusToolbar() }} /></div>
                        </div>
                    )}
                    {shownRows.length > 0 && (
                        <div id={tableDomId}>
                        <RecordList<R>
                            layout={layout}
                            columns={visible}
                            grouping={grouping}
                            rowId={rowId}
                            nameOf={nameOf ?? rowId}
                            select={selectBox && selection ? { box: selectBox, rowName: selection.label, sameName: identicalName } : undefined}
                            detail={detail}
                            collapsedRecord={collapsedRecord}
                            domId={domId}
                            headingLevel={listHeading}
                            noun={noun}
                            openRow={openRow}
                            onOpenRow={setOpenRow}
                            opened={opened}
                            onToggleSame={(key) => setOpened((current) => {
                                const next = new Set(current)
                                if (!next.delete(key)) next.add(key)
                                return next
                            })}
                            closedGroups={closedGroups}
                            onToggleGroup={(key) => setClosedGroups((current) => {
                                const next = new Set(current)
                                if (!next.delete(key)) next.add(key)
                                return next
                            })}
                        />
                        </div>
                    )}
                </>
            ) : (
                <>
                {overflows && <p id={hintId} className="note entry-numbers-scroll-hint">Scroll sideways inside the box to see every column.</p>}
                <div
                    className={`table-scroll entry-numbers-table-box record-table-box${tall ? " record-table-box--tall" : ""}`}
                    ref={boxRef}
                    tabIndex={0}
                    role="region"
                    aria-label={label}
                    aria-describedby={overflows ? hintId : undefined}
                    onKeyDown={(event) => {
                        if (event.key === "Escape" && openRow !== null) { event.stopPropagation(); closeDetail() }
                    }}
                >
                    <table id={tableDomId} className="data-table entry-numbers-table record-table" data-density={density}>
                        <caption className="entry-numbers-caption">{caption}</caption>
                        <thead>
                            <tr>
                                {visible.map((column) => {
                                    const sorted = sortActive && state.sort?.id === column.id
                                    const header = (
                                        <>
                                            {column.header}
                                            {column.unit && <span className="entry-numbers-unit t-preserve-case"> ({column.unit})</span>}
                                        </>
                                    )
                                    return (
                                        <th
                                            scope="col"
                                            key={column.id}
                                            className={[column.rowHeader ? "record-table-sticky" : "", column.align === "end" || ((column.type === "quantity" || column.type === "range") && column.align !== "start") ? "record-table-num" : ""].filter(Boolean).join(" ") || undefined}
                                            aria-sort={interactive && column.value ? (sorted ? (state.sort?.desc ? "descending" : "ascending") : "none") : undefined}
                                        >
                                            {interactive && column.value
                                                ? (
                                                    <button type="button" id={`${domId}-sort-${column.id}`} className="record-table-sort" onClick={() => cycleSort(column)}>
                                                        {header}
                                                        <span className="record-table-sort-mark" aria-hidden="true">{sorted ? (state.sort?.desc ? "▼" : "▲") : ""}</span>
                                                    </button>
                                                )
                                                : header}
                                        </th>
                                    )
                                })}
                            </tr>
                        </thead>
                        {filtered && shownRows.length === 0 && (
                            <tbody>
                                <tr className="record-table-empty">
                                    <td colSpan={visible.length}>
                                        <div className="record-table-empty-body" style={boxInline > 0 ? { inlineSize: boxInline } : undefined}>
                                            <p className="record-table-empty-words">No {noun.one} matches these filters.</p>
                                            <div className="record-table-empty-chips"><FilterChips chips={chips} onClear={() => { url.clearAll(); focusToolbar() }} /></div>
                                        </div>
                                    </td>
                                </tr>
                            </tbody>
                        )}
                        {layout.map((group, index) => {
                            const bodyId = `${domId}-group-${index}`
                            const isOpen = group.key === null || !closedGroups.has(group.key)
                            const items = group.items.map((item) => (item.kind === "same" ? renderSame(item.rows) : renderRow(item.row)))
                            if (group.key === null || !grouping) return <tbody key="all">{items}</tbody>
                            const groupKey = group.key
                            return (
                                <tbody key={groupKey} id={bodyId} className="record-table-group-body">
                                    <GroupHeader
                                        columns={visible.length}
                                        label={grouping.heading(group.rows)}
                                        summary={grouping.summary?.(group.rows)}
                                        count={group.rows.length}
                                        open={isOpen}
                                        bodyId={bodyId}
                                        noun={noun}
                                        onToggle={() => setClosedGroups((current) => {
                                            const next = new Set(current)
                                            if (!next.delete(groupKey)) next.add(groupKey)
                                            return next
                                        })}
                                    />
                                    {group.rows.length >= 2 && visible.some(hasGroupRange) && <GroupRange columns={visible} rows={group.rows} padOf={rangePad} />}
                                    {isOpen && items}
                                </tbody>
                            )
                        })}
                    </table>
                </div>
                </>
            )}
            {unitNotes?.[unitId] && <p className="note record-table-unit-note">{unitNotes[unitId]}</p>}
            {layout.some((group) => group.items.some((item) => item.kind === "same")) && (
                <p className="note record-table-identical-note">Identical {noun.many} have the same values, status and method; each is one click away.</p>
            )}
            {footnote?.(shownRows, new Set(visible.map((column) => column.id)))}
        </>
    )
}
