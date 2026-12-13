import type { ReactNode } from "react"
import type { ColumnDef, Row } from "@tanstack/react-table"

/** The kinds of column a record table draws; the kind says how its values sort. */
export type ColumnType = "record" | "status" | "method" | "program" | "tool" | "quantity" | "range" | "enum" | "text"

/** What a sort reads: a number, or words; null when the record has no value, which always sorts last. */
export type SortValue = number | string | null

/** What a cell can do with the detail row under its record. */
export type CellContext = { detailOpen: boolean; detailId: string; toggleDetail: () => void; compact: boolean }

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
    /** Numbers line up on their right edge. */
    align?: "end"
    /** The record's span [min, max] in the stored unit, for a column whose value is a range (a temperature range covered). */
    range?: (row: R) => [number, number] | null
    /** `range`: a min and max filter on `value`. `covers`: a temperature or span a `range` must contain. `false`: none. Default: `range` for a number column. */
    filter?: "range" | "covers" | false
    /** Display units per stored unit: a bound typed in kcal/mol is divided out of the stored kJ/mol. Default 1. */
    scale?: number
    /** What the number reads as, without its unit: for aligning decimals and for a group's range. Null when the row has none. */
    shown?: (row: R) => Shown | null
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

export type FacetRole = { id: string; label: string }

export type FacetDef<R> = {
    id: string
    /** The button's name. */
    label: string
    /** A facet whose values depend on the role a stage played; absent for the others. */
    roles?: readonly FacetRole[]
    defaultRole?: string
    /** What the filter chip says in front of its value, per role. */
    chipLabel: (role: string) => string
    /** The values of one row under a role; none when the row has none. */
    values: (row: R, role: string) => string[]
    /** The words for each value present among `rows` under a role. */
    labels: (rows: readonly R[], role: string) => Map<string, string>
    /** Words for a facet with nothing to filter on. */
    emptyNote?: string
    /** Offered inside "More filters" rather than as a button of its own. */
    more?: boolean
}

export const facetColumnId = (facetId: string, role: string): string => `${facetId}:${role}`

export function facetRole<R>(facet: FacetDef<R>): string {
    return facet.defaultRole ?? facet.roles?.[0]?.id ?? ""
}

/** A hidden column whose values are the facet's, so the table library filters and counts them. */
export function facetColumns<R>(facets: readonly FacetDef<R>[]): ColumnDef<R>[] {
    return facets.flatMap((facet) => (facet.roles && facet.roles.length > 0 ? facet.roles.map((role) => role.id) : [""]).map((role) => ({
        id: facetColumnId(facet.id, role),
        accessorFn: (row: R) => facet.values(row, role),
        getUniqueValues: (row: R) => facet.values(row, role),
        filterFn: "arrIncludesSome" as const,
        enableSorting: false,
    })))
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
