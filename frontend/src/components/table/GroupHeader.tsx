import type { ReactNode } from "react"
import { rangeText, type Pad } from "./rangeText"
import type { RecordColumn, Shown } from "./columns"
import { RECORDS, type Noun } from "./FilterSummary"

/** The "6 records" of a heading: always a count of records, never of rows. */
const recordCount = (count: number, noun: Noun): string => `${count} ${count === 1 ? noun.one : noun.many}`

/** A numeric column that offers a range under a group; the opt-out is for values that do not share one scale. */
export const hasGroupRange = <R,>(column: RecordColumn<R>): boolean => (column.type === "quantity" || column.type === "range") && column.groupRange !== false

/** The button of a group's heading: its mark, name and count of records. `bodyId` names what it hides; it is pointed at only while shown. */
export function GroupToggle({ label, count, open, onToggle, bodyId, noun = RECORDS }: {
    label: ReactNode
    count: number
    noun?: Noun
    open: boolean
    onToggle: () => void
    bodyId: string
}) {
    return (
        <button type="button" className="record-table-group-toggle" aria-expanded={open} aria-controls={open ? bodyId : undefined} onClick={onToggle}>
            <span className="record-table-group-mark" aria-hidden="true">{open ? "▾" : "▸"}</span>
            <span className="record-table-group-label">{label}</span>
            <span className="record-table-group-count"> · {recordCount(count, noun)}</span>
        </button>
    )
}

/**
 * The header row of one group: a button that hides or shows its rows, the group's name and how many records it holds.
 * The row is a `rowgroup` header in the same `tbody` as the group's rows, so a screen reader ties each row to its group.
 * `bodyId` names that `tbody`; the button points at it only while the rows are shown.
 */
export function GroupHeader({ columns, label, count, open, onToggle, bodyId, noun = RECORDS, summary }: {
    /** Under the button, inside the heading cell. */
    summary?: ReactNode
    columns: number
    label: ReactNode
    count: number
    noun?: Noun
    open: boolean
    onToggle: () => void
    bodyId: string
}) {
    return (
        <tr className="record-table-group">
            <th scope="rowgroup" colSpan={columns}>
                <GroupToggle label={label} count={count} open={open} onToggle={onToggle} bodyId={bodyId} noun={noun} />
                {summary && <div className="record-table-group-summary">{summary}</div>}
            </th>
        </tr>
    )
}

/**
 * Under a group of two or more records, each numeric column's smallest and largest value among them, as `min to max`
 * (one value when they are equal). Never a mean or a pick: the row says what the group spans, not what it is.
 */
export function GroupRange<R>({ columns, rows, padOf }: {
    columns: readonly RecordColumn<R>[]
    rows: readonly R[]
    /** The pad that lines up a number with the column's own, as the data rows have it. */
    padOf: (column: RecordColumn<R>, last: Shown) => Pad
}) {
    return (
        <tr className="record-table-group-range">
            {columns.map((column, index) => {
                const numeric = hasGroupRange(column)
                if (index === 0) return <th scope="row" key={column.id} className="record-table-sticky">Range in this group</th>
                return <td key={column.id} className={numeric ? "record-table-num" : undefined}>{numeric ? rangeText(column, rows, padOf) : null}</td>
            })}
        </tr>
    )
}
