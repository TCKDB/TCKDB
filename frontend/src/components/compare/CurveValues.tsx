import "../../compare.css"
import "../../data-table.css"
import { Disclosure } from "../Disclosure"
import { TableScroll } from "../TableScroll"
import { LetterMark } from "./SelectedStrip"
import { AbsentDash } from "../table/AbsentDash"

/** One record's drawn points: its letter and the (x, y) of every mark or vertex, in the unit the axis shows. */
export type CurveColumn = { letter: string; points: readonly { x: number; y: number }[] }

/** A number at 5 significant figures, with no trailing zeros. */
const shown = (value: number) => String(Number(value.toPrecision(5)))

/**
 * The numbers a chart draws, as a table: one row per x at which any record has a point, one column per record and,
 * with a reference, one column per other record for its value minus the reference's. It is built from the same arrays
 * the chart is, so the two cannot disagree; it is the chart's text equivalent.
 */
export function CurveValues({ summary, label, xHeader, unit, columns, reference = null, differences = [] }: {
    summary: string
    /** Names the table and its scroll region. */
    label: string
    xHeader: string
    /** The unit of the values, for the column heads. */
    unit: string
    columns: readonly CurveColumn[]
    /** The letter of the reference record, or null for none. */
    reference?: string | null
    /** Each other record minus the reference, where both have a point. */
    differences?: readonly CurveColumn[]
}) {
    const xs = [...new Set([...columns, ...differences].flatMap((column) => column.points.map((point) => point.x)))].sort((a, b) => a - b)
    if (xs.length === 0) return null
    const at = (column: CurveColumn, x: number) => column.points.find((point) => point.x === x)?.y ?? null
    const cell = (column: CurveColumn, x: number) => {
        const value = at(column, x)
        return value === null ? <AbsentDash /> : <>{shown(value)}</>
    }
    return (
        <Disclosure summary={summary} count={xs.length}>
            <TableScroll label={label} className="compare-aligned-scroll">
                <table className="data-table compare-aligned">
                    <caption className="compare-aligned-caption">{label}</caption>
                    <thead>
                        <tr>
                            <th scope="col" className="compare-aligned-quantity">{xHeader}</th>
                            {columns.map((column) => (
                                <th key={column.letter} scope="col" className="compare-aligned-head"><LetterMark letter={column.letter} /> <span className="t-preserve-case">({unit})</span></th>
                            ))}
                            {reference !== null && differences.map((column) => (
                                <th key={`d-${column.letter}`} scope="col" className="compare-aligned-head">
                                    <span className="t-preserve-case">{column.letter} − {reference}</span> <span className="t-preserve-case">({unit})</span>
                                </th>
                            ))}
                        </tr>
                    </thead>
                    <tbody>
                        {xs.map((x) => (
                            <tr key={x}>
                                <th scope="row" className="num">{shown(x)}</th>
                                {columns.map((column) => <td key={column.letter} className="num">{cell(column, x)}</td>)}
                                {reference !== null && differences.map((column) => <td key={`d-${column.letter}`} className="num">{cell(column, x)}</td>)}
                            </tr>
                        ))}
                    </tbody>
                </table>
            </TableScroll>
        </Disclosure>
    )
}
