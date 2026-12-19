import type { ReactNode } from "react"
import { recordColumn, valueColumn, type RecordColumn, type SortValue } from "./columns"

/** A stable column id from a header: lower case words joined by hyphens. */
export const columnIdOf = (header: string): string => header.toLowerCase().replaceAll(/[^a-z0-9]+/g, "-").replaceAll(/^-|-$/g, "")

type Options<R> = {
    id?: string
    unit?: string | null
    /** What a sort reads; a column without it has no sort button. */
    value?: (row: R) => SortValue
}

/**
 * Columns of the short tables of reference pages. Every column is `priority` 1, so a phone's list of records shows
 * every value in the record's own block, with nothing behind a More button.
 */

/** The record's name: the first column, which a list of records uses as the record's heading. */
export function nameColumn<R>(header: string, cell: (row: R) => ReactNode, options: Options<R> = {}): RecordColumn<R> {
    return recordColumn<R>({ id: options.id ?? columnIdOf(header), header, priority: 1, cell, ...(options.value && { value: options.value }) })
}

/** A column of words, or of anything that is not a number. */
export function wordsColumn<R>(header: string, cell: (row: R) => ReactNode, options: Options<R> & { kind?: "enum" } = {}): RecordColumn<R> {
    return valueColumn<R>({
        id: options.id ?? columnIdOf(header), header, priority: 1, numeric: false, kind: options.kind, unit: options.unit, cell,
        ...(options.value && { value: options.value }),
    })
}

/** A column of numbers, lined up on their right edge. */
export function numberColumn<R>(header: string, cell: (row: R) => ReactNode, options: Options<R> & { filter?: false } = {}): RecordColumn<R> {
    return valueColumn<R>({
        id: options.id ?? columnIdOf(header), header, priority: 1, numeric: true, unit: options.unit, cell,
        ...(options.value && { value: options.value }), ...(options.filter === false && { filter: false as const }),
    })
}
