import {
    getCoreRowModel, getFacetedRowModel, getFacetedUniqueValues, getFilteredRowModel, getSortedRowModel, useReactTable,
    type ColumnDef, type ColumnFiltersState, type SortingState,
} from "@tanstack/react-table"
import { Fragment, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react"
import { useAnnounce } from "../../hooks/useAnnounce"
import { useOverflows } from "../../hooks/useOverflows"
import "../../record-table.css"
import { facetColumnId, facetColumns, facetRole, sortColumn, type CellContext, type FacetDef, type RecordColumn } from "./columns"
import { FilterBar, type FacetView } from "./FilterBar"
import { FilterSummary, type FilterChip } from "./FilterSummary"
import { useTableUrlState, type Dropped, type FacetShape } from "./useTableUrlState"

/** More rows than this and the box gets a height of its own, so the header can stay in view while the rows scroll. */
export const TALL_ROWS = 12

export type RecordGroups<R> = { key: (row: R) => string; heading: (rows: R[]) => ReactNode }

/**
 * The one table of the archive's record lists: a native table in a focusable scroll box, with a sticky header and
 * record column, sort buttons and, when it has an id, filters above it whose state lives in the URL. It is the only
 * file that talks to the table library; pages hand it rows and columns.
 */
const NO_FACETS: readonly FacetDef<never>[] = []

export function RecordTable<R>({ rows, columns, rowId, caption, label, tableId, facets = NO_FACETS as readonly FacetDef<R>[], groups = null, detail, complete = false }: {
    /** Every row of the list, in the archive's order. */
    rows: readonly R[]
    columns: readonly RecordColumn<R>[]
    rowId: (row: R) => string
    caption: string
    label: string
    /** Turns on sorting and the toolbar, and keeps their state in the URL under this id. */
    tableId?: string
    facets?: readonly FacetDef<R>[]
    groups?: RecordGroups<R> | null
    /** What a row's detail row holds; the row's method cell opens it. */
    detail?: (row: R) => ReactNode
    /** The list is every record there is, so a filter value from a link that matches none may be dropped. */
    complete?: boolean
}) {
    const domId = useId()
    const boxRef = useRef<HTMLDivElement | null>(null)
    const toolbarRef = useRef<HTMLDivElement | null>(null)
    const overflows = useOverflows(boxRef)
    const announce = useAnnounce()
    const [openRow, setOpenRow] = useState<string | null>(null)
    const [dropped, setDropped] = useState<Dropped>({ values: 0, sort: false })
    const interactive = Boolean(tableId)
    const activeFacets = useMemo(() => (tableId ? facets : (NO_FACETS as readonly FacetDef<R>[])), [tableId, facets])

    const shapes = useMemo<FacetShape[]>(() => activeFacets.map((facet) => ({ id: facet.id, roles: facet.roles?.map((role) => role.id), defaultRole: facetRole(facet) })), [activeFacets])
    const url = useTableUrlState(tableId ?? null, shapes)
    const { state } = url

    const sortableIds = useMemo(() => new Set(columns.filter((column) => column.value).map((column) => column.id)), [columns])
    const tableColumns = useMemo<ColumnDef<R>[]>(() => [...columns.filter((column) => column.value).map(sortColumn), ...facetColumns(activeFacets)], [columns, activeFacets])
    const columnFilters = useMemo<ColumnFiltersState>(() => activeFacets.flatMap((facet) => {
        const selection = state.filters[facet.id]
        return selection && selection.values.length > 0 ? [{ id: facetColumnId(facet.id, selection.role), value: selection.values }] : []
    }), [activeFacets, state.filters])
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

    // Values from a link that match no record are dropped once, when the whole list first arrives. Later changes are
    // the reader's own: a value that matches nothing under a new role stays ticked, at zero.
    const reconciled = useRef(false)
    useEffect(() => {
        if (!tableId || !complete || reconciled.current) return
        reconciled.current = true
        const present: Record<string, Set<string>> = {}
        for (const facet of activeFacets) {
            const selection = state.filters[facet.id]
            if (selection) present[facet.id] = new Set(rows.flatMap((row) => facet.values(row, selection.role)))
        }
        const gone = url.dropStale(present, sortableIds)
        if (gone.values > 0 || gone.sort) setDropped(gone)
    }, [tableId, complete, rows, activeFacets, state, url, sortableIds])

    const facetViews = useMemo<FacetView[]>(() => activeFacets.map((facet) => {
        const role = state.filters[facet.id]?.role ?? facetRole(facet)
        const selected = state.filters[facet.id]?.values ?? []
        const labels = facet.labels(rows, role)
        const counts = table.getColumn(facetColumnId(facet.id, role))?.getFacetedUniqueValues() ?? new Map<unknown, number>()
        const present = new Set(rows.flatMap((row) => facet.values(row, role)))
        const values = [...new Set([...present, ...selected])]
        const options = values
            .map((value) => ({ value, label: labels.get(value) ?? value, count: counts.get(value) ?? 0 }))
            .sort((a, b) => a.label.localeCompare(b.label, "en"))
        return { id: facet.id, label: facet.label, roles: facet.roles, role, options, selected, emptyNote: facet.emptyNote }
    // `table` is stable; the faceted counts follow the filters, which are in `columnFilters`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }), [activeFacets, rows, state.filters, columnFilters])

    const chips = useMemo<FilterChip[]>(() => activeFacets.flatMap((facet) => {
        const view = facetViews.find((candidate) => candidate.id === facet.id)
        if (!view) return []
        return view.selected.map((value) => {
            const option = view.options.find((candidate) => candidate.value === value)
            return {
                key: `${facet.id}:${value}`,
                text: `${facet.chipLabel(view.role)}: ${option?.label ?? value}`,
                onRemove: () => {
                    url.setValues(facet.id, view.selected.filter((candidate) => candidate !== value))
                    focusToolbar()
                },
            }
        })
    }), [activeFacets, facetViews, url])

    function focusToolbar() {
        window.setTimeout(() => toolbarRef.current?.querySelector<HTMLElement>(".record-table-facet-button")?.focus(), 0)
    }

    const filtered = chips.length > 0
    const wasFiltered = useRef(false)
    useEffect(() => {
        if (filtered) announce(`${shownRows.length} of ${rows.length} records shown`)
        else if (wasFiltered.current) announce(`All ${rows.length} records shown`)
        wasFiltered.current = filtered
    }, [filtered, shownRows.length, rows.length, announce])

    const sortHeader = state.sort ? columns.find((column) => column.id === state.sort?.id) : undefined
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
    }, [columns, rows.length])

    const cycleSort = (column: RecordColumn<R>) => {
        if (!sortActive || state.sort?.id !== column.id) url.setSort({ id: column.id, desc: false })
        else if (!state.sort.desc) url.setSort({ id: column.id, desc: true })
        else url.setSort(null)
    }
    const backToArchiveOrder = () => {
        const id = state.sort?.id
        url.setSort(null)
        if (id) document.getElementById(`${domId}-sort-${id}`)?.focus()
    }

    const closeDetail = () => {
        const id = openRow
        setOpenRow(null)
        if (id) document.getElementById(`${domId}-${id}-toggle`)?.focus()
    }

    const renderRow = (row: R) => {
        const id = rowId(row)
        const detailId = `${domId}-${id}`
        const context: CellContext = { detailOpen: openRow === id, detailId, toggleDetail: () => setOpenRow(openRow === id ? null : id) }
        return (
            <Fragment key={id}>
                <tr id={id}>
                    {columns.map((column) => (column.rowHeader
                        ? <th scope="row" key={column.id} className="record-table-sticky">{column.cell(row, context)}</th>
                        : <td key={column.id} className={column.type === "method" ? "record-table-method" : undefined}>{column.cell(row, context)}</td>))}
                </tr>
                {detail && openRow === id && (
                    <tr className="record-table-detail">
                        <td id={detailId} colSpan={columns.length}><div className="record-table-detail-body">{detail(row)}</div></td>
                    </tr>
                )}
            </Fragment>
        )
    }

    const grouped = useMemo(() => {
        if (!groups) return [{ key: null as string | null, rows: shownRows }]
        const byKey = new Map<string, R[]>()
        for (const row of shownRows) byKey.set(groups.key(row), [...(byKey.get(groups.key(row)) ?? []), row])
        return [...byKey].map(([key, members]) => ({ key, rows: members }))
    }, [groups, shownRows])

    const hintId = `${domId}-hint`
    const tall = rows.length > TALL_ROWS
    return (
        <>
            {interactive && activeFacets.length > 0 && (
                <div className="record-table-toolbar" ref={toolbarRef}>
                    <FilterBar facets={facetViews} onValues={url.setValues} onRole={url.setRole} />
                    <FilterSummary
                        shown={shownRows.length}
                        total={rows.length}
                        chips={chips}
                        dropped={dropped}
                        onClear={() => { url.clearAll(); focusToolbar() }}
                    />
                </div>
            )}
            {sortText && (
                <p className="note record-table-sorted">
                    {sortText}{" "}
                    <button type="button" className="record-table-back" onClick={backToArchiveOrder}>Back to the archive's order</button>
                </p>
            )}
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
                <table className="data-table entry-numbers-table record-table">
                    <caption className="entry-numbers-caption">{caption}</caption>
                    <thead>
                        <tr>
                            {columns.map((column) => {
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
                                        className={column.rowHeader ? "record-table-sticky" : undefined}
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
                    {grouped.map((group) => (
                        <tbody key={group.key ?? "all"}>
                            {group.key !== null && groups && (
                                <tr className="entry-numbers-group">
                                    <th scope="rowgroup" colSpan={columns.length}>{groups.heading(group.rows)}</th>
                                </tr>
                            )}
                            {group.rows.map(renderRow)}
                        </tbody>
                    ))}
                </table>
            </div>
        </>
    )
}
