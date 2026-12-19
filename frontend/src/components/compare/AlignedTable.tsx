import { Fragment, useId, useMemo, useState } from "react"
import "../../compare.css"
import type { LetteredSubjects } from "../../domain/compareModel"
import { inlineForSummaries, shortLine } from "../../domain/methodSummary"
import { displayLabel, foldIdenticalRows, rowDiffers, type CompareRow, type Difference, type Guard } from "../../domain/speciesCompare"
import { CompareCellView } from "./CompareCell"
import { MIXED_ROUNDED_NOTE } from "../QuantityValue"
import { ReviewChip } from "../ReviewChip"
import { TableScroll } from "../TableScroll"
import { LetterMark } from "./SelectedStrip"

const REFERENCE_WORDS = "reference (your choice)"

function DifferenceText({ difference, reference }: { difference: Difference; reference: string }) {
    return (
        <span className="compare-difference" title={`Unrounded: ${difference.full}`}>
            <span className="compare-visually-hidden">{difference.ratio ? `Ratio to ${reference}: ` : `Difference from ${reference}: `}</span>
            {difference.ratio ? "× " : difference.sign}{difference.text}{difference.exponent !== undefined && <> × 10<sup>{difference.exponent}</sup></>}
        </span>
    )
}

/**
 * The records side by side: one narrow column per letter, one row per quantity, the unit under the quantity. With a
 * reference chosen, every other column also shows its comparison with it under each number (a signed difference, or
 * a ratio where the page forms one), except where a record cannot be set against the reference (said once above the
 * table). The rows, the comparisons and the reasons are the page's: this draws them. Quantities equal in every record
 * are folded behind a count. A setting that is not the same in every record is marked; the mark is not a verdict.
 */
export function AlignedTable({ columns, rows, grid, guards, reference, label, formed = "differences" }: {
    columns: LetteredSubjects
    rows: readonly CompareRow[]
    /** For each row, in the order of `rows`, and each column, the comparison with the reference; null where there is none. */
    grid: readonly (readonly (Difference | null)[])[]
    /** For each column, why it cannot be set against the reference, or null. */
    guards: readonly (Guard | null)[]
    /** The letter of the reference record, or null for none. */
    reference: string | null
    label: string
    /** What the guard sentence says is not formed: "differences", or "ratios or differences" on a page that forms both. */
    formed?: string
}) {
    const [showSame, setShowSame] = useState(false)
    const foldId = useId()
    const { differing, same } = useMemo(() => foldIdenticalRows(rows), [rows])
    const referenceIndex = reference === null ? -1 : columns.findIndex((entry) => entry.letter === reference)
    const resolvedReference = referenceIndex < 0 ? null : referenceIndex
    const gridOf = (row: CompareRow) => grid[rows.indexOf(row)]
    const inline = useMemo(() => inlineForSummaries(columns.map((entry) => entry.column.method)), [columns])
    const hasSettings = rows.some((row) => rowDiffers(row, [columns.length]))
    const referenceLetter = resolvedReference === null ? null : columns[resolvedReference].letter

    const bodyRow = (row: CompareRow) => {
        const marked = rowDiffers(row, [columns.length])
        const row_ = gridOf(row)
        return (
            <tr key={row.key}>
                <th scope="row" className="compare-aligned-quantity">
                    {displayLabel(row.label)}
                    {row.unit && <span className="compare-aligned-unit t-preserve-case">{row.unit}</span>}
                    {marked && <span className="compare-differs"><span aria-hidden="true">≠</span> Not the same in every record</span>}
                </th>
                {columns.map((entry, index) => {
                    const { column } = entry
                    const difference = row_?.[index] ?? null
                    return (
                        <td key={column.key} className={`compare-aligned-cell${row.wrap ? " compare-cell-wrap" : ""}`}>
                            <CompareCellView cell={row.cells[index]} to={column.to} showUnit={row.unit === null} />
                            {difference && referenceLetter && <DifferenceText difference={difference} reference={referenceLetter} />}
                        </td>
                    )
                })}
            </tr>
        )
    }

    return (
        <>
            {resolvedReference !== null && (
                <ul className="compare-guards">
                    {guards.flatMap((reason, index) => (reason ? [(
                        <li key={columns[index].letter}>
                            {columns[index].letter} ({reason.other}) and {columns[resolvedReference].letter}, the reference ({reason.reference}): {reason.because ?? `different ${reason.name}`}; no {formed} are formed for {columns[index].letter}.
                        </li>
                    )] : []))}
                </ul>
            )}
            <TableScroll always label={label} className="compare-aligned-scroll">
                <table className="data-table compare-aligned">
                    <caption className="compare-aligned-caption">{label}, one column per record</caption>
                    <thead>
                        <tr>
                            <th scope="col" className="compare-aligned-quantity">Quantity</th>
                            {columns.map((entry) => (
                                <th key={entry.column.key} scope="col" className="compare-aligned-head">
                                    <LetterMark letter={entry.letter} />
                                    <span className="compare-aligned-method">{shortLine(entry.column.method, inline)}</span>
                                    <ReviewChip status={entry.column.review} explain={false} />
                                    {entry.letter === referenceLetter && <span className="compare-reference-mark">{REFERENCE_WORDS}</span>}
                                </th>
                            ))}
                        </tr>
                    </thead>
                    <tbody>
                        {differing.map(bodyRow)}
                        {same.length > 0 && (
                            <tr className="compare-aligned-fold">
                                <td colSpan={columns.length + 1}>
                                    {same.length} {same.length === 1 ? "quantity is" : "quantities are"} identical in all selected records
                                    {" · "}
                                    <button type="button" className="compare-link-button" aria-expanded={showSame} aria-controls={foldId} onClick={() => setShowSame(!showSame)}>
                                        {showSame ? "Hide" : "Show"}
                                    </button>
                                </td>
                            </tr>
                        )}
                    </tbody>
                    {showSame && same.length > 0 && <tbody id={foldId}>{same.map((row) => <Fragment key={row.key}>{bodyRow(row)}</Fragment>)}</tbody>}
                </table>
            </TableScroll>
            {rows.some((row) => row.cells.some((cell) => cell.kind === "value" && cell.value.full !== undefined)) && <p className="note">{MIXED_ROUNDED_NOTE}</p>}
            {hasSettings && <p className="compare-legend"><span aria-hidden="true">≠</span> a setting that is not the same in every selected record; not a verdict.</p>}
        </>
    )
}

/**
 * The phone's two-record view: "A vs B" with a select and previous and next buttons to change the second record. The
 * first record is the reference when one is chosen, else the first letter.
 */
export function PairChooser({ columns, left, right, onRight }: {
    columns: LetteredSubjects
    left: string
    right: string
    onRight: (letter: string) => void
}) {
    const id = useId()
    const others = columns.filter((entry) => entry.letter !== left)
    const at = others.findIndex((entry) => entry.letter === right)
    return (
        <div className="compare-pair">
            <p className="compare-pair-title">
                <strong>{left}</strong> vs{" "}
                <label htmlFor={id} className="compare-visually-hidden">Record compared with {left}</label>
                <select id={id} className="compare-pair-select" value={right} onChange={(event) => onRight(event.target.value)}>
                    {others.map((entry) => <option key={entry.letter} value={entry.letter}>{entry.letter}</option>)}
                </select>
            </p>
            <div className="compare-pair-buttons">
                <button type="button" className="compare-link-button" disabled={at <= 0} onClick={() => onRight(others[at - 1].letter)}>Previous record</button>
                <button type="button" className="compare-link-button" disabled={at < 0 || at >= others.length - 1} onClick={() => onRight(others[at + 1].letter)}>Next record</button>
            </div>
        </div>
    )
}
