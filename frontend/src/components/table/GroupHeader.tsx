import type { CSSProperties, ReactNode } from "react"
import { columnRange } from "./rowLayout"
import type { RecordColumn, Shown } from "./columns"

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

type Pad = { pad: number; point: boolean }

/** The extent of one column among a group's rows, as `min to max`; the numbers end where the column's own numbers end. */
function rangeText<R>(column: RecordColumn<R>, rows: readonly R[], padOf: (column: RecordColumn<R>, last: Shown) => Pad): ReactNode {
    const dash = <><span className="record-table-absent-dash" aria-hidden="true">–</span><span className="record-table-visually-hidden">Not recorded</span></>
    const absentNote = (count: number) => count > 0 && <span className="record-table-range-absent"><span className="record-table-visually-hidden">; </span>{count} not recorded</span>
    if (column.range) {
        const spans = rows.map((row) => column.range?.(row) ?? null)
        const lows = columnRange(spans, (span) => (span ? span[0] : null))
        const highs = columnRange(spans, (span) => (span ? span[1] : null))
        if (lows.min === null || highs.max === null) return dash
        const say = column.bound ?? String
        return <><span className="record-table-range-values">{lows.min === highs.max ? say(lows.min) : `${say(lows.min)} to ${say(highs.max)}`}</span>{absentNote(lows.absent)}</>
    }
    const found = columnRange(rows, (row) => (typeof column.value?.(row) === "number" ? (column.value?.(row) as number) : null))
    if (found.min === null || found.max === null) return dash
    const at = (target: number): { node: ReactNode; shown: Shown | null } => {
        const row = rows.find((candidate) => column.value?.(candidate) === target)
        const shown = row ? column.shown?.(row) ?? null : null
        if (!shown) return { node: String(target), shown: null }
        const main = shown.text.split(" ± ")[0]
        const number = shown.exponent ? <>{main} × 10<sup>{shown.exponent}</sup></> : main
        return { node: <span className="value-link-number">{number}</span>, shown: { text: main, ...(shown.exponent !== undefined && { exponent: shown.exponent }) } }
    }
    const low = at(found.min)
    const high = at(found.max)
    const { pad, point } = high.shown ? padOf(column, high.shown) : { pad: 0, point: false }
    return (
        <>
            <span className="record-table-range-values">
                {found.min === found.max ? low.node : <>{low.node} to {high.node}</>}
                {pad > 0 && <span className="record-table-num-pad" aria-hidden="true" data-point={point ? "" : undefined} style={{ "--pad": pad } as CSSProperties} />}
            </span>
            {absentNote(found.absent)}
        </>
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
                const numeric = column.type === "quantity" || column.type === "range"
                if (index === 0) return <th scope="row" key={column.id} className="record-table-sticky">Range in this group</th>
                return <td key={column.id} className={numeric ? "record-table-num" : undefined}>{numeric ? rangeText(column, rows, padOf) : null}</td>
            })}
        </tr>
    )
}
