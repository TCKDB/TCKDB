import type { ReactNode } from "react"
import { columnRange } from "./rowLayout"
import type { RecordColumn } from "./columns"

/** The "6 records" of a heading: always a count of records, never of rows. */
const recordCount = (count: number): string => `${count} ${count === 1 ? "record" : "records"}`

/**
 * The header row of one group: a button that hides or shows its rows, the group's name and how many records it holds.
 * The row is a `rowgroup` header in the same `tbody` as the group's rows, so a screen reader ties each row to its group.
 * `bodyId` names that `tbody`; the button points at it only while the rows are shown.
 */
export function GroupHeader({ columns, label, count, open, onToggle, bodyId }: {
    columns: number
    label: ReactNode
    count: number
    open: boolean
    onToggle: () => void
    bodyId: string
}) {
    return (
        <tr className="record-table-group">
            <th scope="rowgroup" colSpan={columns}>
                <button type="button" className="record-table-group-toggle" aria-expanded={open} aria-controls={open ? bodyId : undefined} onClick={onToggle}>
                    <span className="record-table-group-mark" aria-hidden="true">{open ? "▾" : "▸"}</span>
                    <span className="record-table-group-label">{label}</span>
                    <span className="record-table-group-count"> · {recordCount(count)}</span>
                </button>
            </th>
        </tr>
    )
}

function rangeText<R>(column: RecordColumn<R>, rows: readonly R[]): ReactNode {
    const dash = <><span className="record-table-absent-dash" aria-hidden="true">–</span><span className="record-table-visually-hidden">Not recorded</span></>
    if (column.range) {
        const spans = rows.map((row) => column.range?.(row) ?? null)
        const lows = columnRange(spans, (span) => (span ? span[0] : null))
        const highs = columnRange(spans, (span) => (span ? span[1] : null))
        if (lows.min === null || highs.max === null) return dash
        const say = column.bound ?? String
        return <>{lows.min === highs.max ? say(lows.min) : `${say(lows.min)} to ${say(highs.max)}`}{lows.absent > 0 && `; ${lows.absent} not recorded`}</>
    }
    const found = columnRange(rows, (row) => (typeof column.value?.(row) === "number" ? (column.value?.(row) as number) : null))
    if (found.min === null || found.max === null) return dash
    const at = (target: number): ReactNode => {
        const row = rows.find((candidate) => column.value?.(candidate) === target)
        const shown = row ? column.shown?.(row) : null
        if (!shown) return String(target)
        const main = shown.text.split(" ± ")[0]
        return shown.exponent ? <>{main} × 10<sup>{shown.exponent}</sup></> : main
    }
    const low = at(found.min)
    const high = at(found.max)
    return <>{found.min === found.max ? low : <>{low} to {high}</>}{found.absent > 0 && `; ${found.absent} not recorded`}</>
}

/**
 * Under a group of two or more records, each numeric column's smallest and largest value among them, as `min to max`
 * (one value when they are equal). Never a mean or a pick: the row says what the group spans, not what it is.
 */
export function GroupRange<R>({ columns, rows }: { columns: readonly RecordColumn<R>[]; rows: readonly R[] }) {
    return (
        <tr className="record-table-group-range">
            {columns.map((column, index) => {
                const numeric = column.type === "quantity" || column.type === "range"
                if (index === 0) return <th scope="row" key={column.id} className="record-table-sticky">Range in this group</th>
                return <td key={column.id} className={numeric ? "record-table-num" : undefined}>{numeric ? rangeText(column, rows) : null}</td>
            })}
        </tr>
    )
}
