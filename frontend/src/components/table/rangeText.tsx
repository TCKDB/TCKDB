import type { CSSProperties, ReactNode } from "react"
import { columnRange } from "./rowLayout"
import type { RecordColumn, Shown } from "./columns"

export type Pad = { pad: number; point: boolean }

/** The extent of one column among a group's rows, as `min to max`; the numbers end where the column's own numbers end. */
export function rangeText<R>(column: RecordColumn<R>, rows: readonly R[], padOf: (column: RecordColumn<R>, last: Shown) => Pad): ReactNode {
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
