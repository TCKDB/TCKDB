import type { RecordLicense } from "../api/licenseSchema"
import { MAX_SELECTED } from "./compareState"
import type { MethodSummary } from "./methodSummary"

/**
 * What the compare shell needs to know of one record, whatever kind of record it is: how to name it, where its
 * method and status are, and where its own page is. The species and reaction pages each build one per record.
 */
export type CompareSubject = {
    key: string
    ref: string
    method: MethodSummary
    review: string
    license: RecordLicense | null
    /** Where the record is evidenced, or null when the archive names no page for it. */
    to: string | null
}

/** A selected record with the letter it holds on the page. */
export type Lettered<C extends { ref: string }> = { letter: string; column: C }

/** With no records picked, a list this short is compared whole; a longer one waits for a pick. */
export const IMPLICIT_MAX = 6

export const letterOf = (index: number): string => String.fromCharCode(65 + index)

/**
 * The records to compare, each with its letter. Letters follow the order the reader picked, A first; they say nothing
 * about the records. With `ids` null (the reader has picked nothing yet) and `IMPLICIT_MAX` or fewer records the whole
 * list is compared, letters in the archive's order; an empty list of ids is a reader who emptied the selection.
 * An id no column has is skipped.
 */
export function lettered<C extends { ref: string }>(columns: readonly C[], ids: readonly string[] | null): Lettered<C>[] {
    const picked = ids !== null
        ? ids.flatMap((id) => columns.find((column) => column.ref === id) ?? [])
        : (columns.length <= IMPLICIT_MAX ? [...columns] : [])
    return picked.slice(0, MAX_SELECTED).map((column, index) => ({ letter: letterOf(index), column }))
}

/** The shell's view of lettered records: what each needs to be named, headed and linked. */
export type LetteredSubjects = Lettered<CompareSubject>[]
