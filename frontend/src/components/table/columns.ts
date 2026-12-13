import type { ReactNode } from "react"
import type { ColumnDef, Row } from "@tanstack/react-table"

/** The kinds of column a record table draws; the kind says how its values sort. */
export type ColumnType = "record" | "status" | "method" | "program" | "tool" | "quantity" | "text"

/** What a sort reads: a number, or words; null when the record has no value, which always sorts last. */
export type SortValue = number | string | null

/** What a cell can do with the detail row under its record. */
export type CellContext = { detailOpen: boolean; detailId: string; toggleDetail: () => void }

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
}

export function recordColumn<R>(column: Omit<RecordColumn<R>, "type" | "rowHeader" | "id"> & { id?: string }): RecordColumn<R> {
    return { id: "record", ...column, type: "record", rowHeader: true }
}

export function methodColumn<R>(column: Omit<RecordColumn<R>, "type" | "id"> & { id?: string }): RecordColumn<R> {
    return { id: "method", ...column, type: "method" }
}

export function valueColumn<R>(column: Omit<RecordColumn<R>, "type"> & { numeric: boolean }): RecordColumn<R> {
    const { numeric, ...rest } = column
    return { ...rest, type: numeric ? "quantity" : "text" }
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
