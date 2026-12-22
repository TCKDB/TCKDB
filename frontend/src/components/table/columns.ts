import type { ReactNode } from "react"
import type { ColumnDef, Row } from "@tanstack/react-table"

/** The kinds of column a record table draws; the kind says how its values sort. */
export type ColumnType = "record" | "status" | "method" | "program" | "tool" | "quantity" | "range" | "enum" | "text" | "links"

/** What a sort reads: a number, or words; null when the record has no value, which always sorts last. */
export type SortValue = number | string | null

/** What a cell can do with the detail row under its record. */
export type CellContext = {
    detailOpen: boolean; detailId: string; toggleDetail: () => void; compact: boolean
    /** The cell is drawn in a list of records, where the record has one More button and no cell opens the details itself. */
    list?: boolean
    /** The cell is drawn on the one row standing for this many identical rows, so it stands for all of them. */
    collapsed?: number
}

export type RecordColumn<R> = {
    id: string
    /** The header in words; the unit is shown beside it. */
    header: string
    unit?: string | null
    type: ColumnType
    /** The sortable value of a row. A column without one has no sort button. */
    value?: (row: R) => SortValue
    cell: (row: R, context: CellContext) => ReactNode
    /** The cell is the row's header (`th scope="row"`). */
    rowHeader?: boolean
    /** The unit is printed in each cell, because the rows do not share one. */
    unitInCell?: boolean
    /** 1 always shown, 2 shown by default, 3 hidden until the reader turns it on. Default 2. */
    priority?: 1 | 2 | 3
    /** Numbers line up on their right edge; `start` keeps a number column's words (a pressure stated in words) on the left. */
    align?: "end" | "start"
    /** The record's span [min, max] in the stored unit, for a column whose value is a range (a temperature range covered). */
    range?: (row: R) => [number, number] | null
    /** `range`: a min and max filter on `value`. `covers`: a temperature or span a `range` must contain. `false`: none. Default: `range` for a number column. */
    filter?: "range" | "covers" | false
    /** Display units per stored unit: a bound typed in kcal/mol is divided out of the stored kJ/mol. Default 1. */
    scale?: number
    /** What the number reads as, without its unit: for aligning decimals and for a group's range. Null when the row has none. */
    shown?: (row: R) => Shown | null
    /** `false`: no "Range in this group" is stated for this column, because its values do not share one scale across a group. */
    groupRange?: false
    /** A words column whose text a compact row wraps and shows whole, instead of cutting it short. */
    whole?: true
    /** A bound of this column in words (`range` columns). */
    bound?: (value: number) => string
}

/** A number as printed: its text (a ± spread included) and the exponent that follows `× 10`, when it has one. */
export type Shown = { text: string; exponent?: string }

export const columnPriority = <R,>(column: RecordColumn<R>): 1 | 2 | 3 => column.priority ?? 2

/** The filter a column offers: its own, else a min and max for a number column, else none. */
export function filterOf<R>(column: RecordColumn<R>): "range" | "covers" | null {
    if (column.filter === false) return null
    if (column.filter) return column.filter
    return column.type === "quantity" && column.value ? "range" : null
}

/** A group-by of the toolbar: how a row is keyed and what a group's heading says. */
export type GroupingDef<R> = {
    id: string
    label: string
    key: (row: R) => string
    heading: (rows: R[]) => ReactNode
    /** Lines under the heading, outside its button: what the rows of the group say together (a spread). */
    summary?: (rows: R[]) => ReactNode
}

export function recordColumn<R>(column: Omit<RecordColumn<R>, "type" | "rowHeader" | "id"> & { id?: string }): RecordColumn<R> {
    return { id: "record", ...column, type: "record", rowHeader: true }
}

export function methodColumn<R>(column: Omit<RecordColumn<R>, "type" | "id"> & { id?: string }): RecordColumn<R> {
    return { id: "method", ...column, type: "method" }
}

export function valueColumn<R>(column: Omit<RecordColumn<R>, "type"> & { numeric: boolean; kind?: "range" | "enum" }): RecordColumn<R> {
    const { numeric, kind, ...rest } = column
    return { ...rest, type: kind ?? (numeric ? "quantity" : "text") }
}

// ---------------------------------------------------------------------------
// Facets: the filters of the toolbar
// ---------------------------------------------------------------------------

/** A value standing for "the record names none", so the facet can filter on absence. */
export const NONE_VALUE = "~none"

/** One choice of a facet's list: the stored tokens it stands for (all ticked together) and its words. */
export type FacetOptionDef = {
    id: string
    tokens: string[]
    label: string
}

export type FacetDef<R> = {
    id: string
    /** The button's name. */
    label: string
    /** What the filter chip says in front of its option. */
    chipLabel: string
    /** The tokens of one row; none when the row has none. A token is what the URL keeps. */
    values: (row: R) => string[]
    /** The options present among `rows`, in the order they are listed. */
    options: (rows: readonly R[]) => FacetOptionDef[]
    /**
     * Tokens for a value from an older link: a bare value with the role it was read under, or a value and step joined
     * by a dot. `role` is null when the link named none. Absent for a facet whose old values were tokens already.
     */
    legacy?: (rows: readonly R[], value: string, role: string | null) => string[]
    /** Words for a facet with nothing to filter on. */
    emptyNote?: string
    /** Offered inside "More filters" rather than as a button of its own. */
    more?: boolean
    /** The id of a facet whose older link values this facet may take, when that facet's own `legacy` reads none of them. */
    adopts?: string
    /**
     * The tokens an unticked option may be listed under, given what is ticked in the other facets (by facet id); null
     * when every option may be. An option outside the set is listed only while ticked.
     */
    within?: (rows: readonly R[], filters: Readonly<Record<string, readonly string[]>>) => ReadonlySet<string> | null
    /** Words for a ticked token no row has, when the token itself would read badly (a ref). Default: the token. */
    orphan?: (token: string) => string
    /** The facet has no button while no record gives it an option and nothing is ticked. */
    hideEmpty?: boolean
}

export const facetColumnId = (facetId: string): string => `facet:${facetId}`

/** A hidden column whose values are the facet's tokens, so the table library filters and counts them. */
export function facetColumns<R>(facets: readonly FacetDef<R>[]): ColumnDef<R>[] {
    return facets.map((facet) => ({
        id: facetColumnId(facet.id),
        accessorFn: (row: R) => facet.values(row),
        getUniqueValues: (row: R) => facet.values(row),
        filterFn: "arrIncludesSome" as const,
        enableSorting: false,
    }))
}

// ---------------------------------------------------------------------------
// Sorting
// ---------------------------------------------------------------------------

/** Numbers by value, words by the English collation; a missing value is placed last by `sortUndefined`. */
export function compareValues<R>(a: Row<R>, b: Row<R>, columnId: string): number {
    const x = a.getValue<SortValue>(columnId)
    const y = b.getValue<SortValue>(columnId)
    if (typeof x === "number" && typeof y === "number") return x === y ? 0 : x < y ? -1 : 1
    return String(x).localeCompare(String(y), "en")
}

/** The table library's column for a sortable record column. */
export function sortColumn<R>(column: RecordColumn<R>): ColumnDef<R> {
    return {
        id: column.id,
        accessorFn: (row: R) => column.value?.(row) ?? undefined,
        sortingFn: compareValues,
        sortUndefined: "last",
        enableSorting: column.value !== undefined,
        enableColumnFilter: false,
    }
}

// ---------------------------------------------------------------------------
// Range and coverage filters
// ---------------------------------------------------------------------------

export const rangeColumnId = (columnId: string): string => `range:${columnId}`
export const coversColumnId = (columnId: string): string => `covers:${columnId}`

/** A record passes when its value is inside the bounds, edges included; one with no value passes only when no bound is set. */
export function inBounds(value: unknown, bounds: { min?: number; max?: number }): boolean {
    if (typeof value !== "number" || !Number.isFinite(value)) return bounds.min === undefined && bounds.max === undefined
    return (bounds.min === undefined || value >= bounds.min) && (bounds.max === undefined || value <= bounds.max)
}

/** A record passes when its span holds the temperature, or the whole span asked for; one with no span never does. */
export function covers(span: unknown, asked: { from: number; to?: number }): boolean {
    if (!Array.isArray(span) || span.length !== 2) return false
    const [low, high] = span as [number, number]
    return low <= asked.from && high >= (asked.to ?? asked.from)
}

/** Hidden columns whose values are a number column's or a span column's, so the library filters and counts them. */
export function boundColumns<R>(columns: readonly RecordColumn<R>[]): ColumnDef<R>[] {
    return columns.flatMap((column): ColumnDef<R>[] => {
        const kind = filterOf(column)
        if (kind === "range") {
            return [{
                id: rangeColumnId(column.id),
                accessorFn: (row: R) => column.value?.(row) ?? undefined,
                filterFn: (row, columnId, bounds: { min?: number; max?: number }) => inBounds(row.getValue(columnId), bounds),
                enableSorting: false,
            }]
        }
        if (kind === "covers" && column.range) {
            return [{
                id: coversColumnId(column.id),
                accessorFn: (row: R) => column.range?.(row) ?? undefined,
                filterFn: (row, columnId, asked: { from: number; to?: number }) => covers(row.getValue(columnId), asked),
                enableSorting: false,
            }]
        }
        return []
    })
}

/** A numeric column that offers a range under a group; the opt-out is for values that do not share one scale. */
export const hasGroupRange = <R,>(column: RecordColumn<R>): boolean => (column.type === "quantity" || column.type === "range") && column.groupRange !== false
