import { Fragment, useId, useState } from "react"
import { Link } from "react-router-dom"
import "../../compare.css"
import type { LetteredSubjects } from "../../domain/compareModel"
import type { ProvenanceCell, ProvenanceRow } from "../../domain/speciesCompare"
import { TableScroll } from "../TableScroll"
import { LetterMark } from "./SelectedStrip"

function Cell({ cell }: { cell: ProvenanceCell }) {
    const words = cell.to ? <Link to={cell.to} className="t-preserve-case">{cell.text}</Link> : <span className={cell.absent ? "compare-absent" : "t-preserve-case"}>{cell.text}</span>
    return (
        <>
            {words}
            {cell.depositedAs && <span className="compare-cell-note">deposited as <span className="t-preserve-case">{cell.depositedAs}</span></span>}
        </>
    )
}

/**
 * Why the numbers differ: the levels, programs, settings, status and licence of each selected record in the same
 * columns as the aligned table. Only the rows where the records differ are shown; the rows that are the same are one
 * click away. On a phone the rows are a list of "row: A value / B value" entries. The rows are the page's, one cell
 * per column.
 */
export function ProvenanceDiff({ columns, rows, asList = false }: { columns: LetteredSubjects; rows: readonly ProvenanceRow[]; asList?: boolean }) {
    const [showSame, setShowSame] = useState(false)
    const sameId = useId()
    const differing = rows.filter((row) => row.differs)
    const same = rows.filter((row) => !row.differs)
    const shown: readonly ProvenanceRow[] = showSame ? rows : differing
    const toggle = same.length > 0 && (
        <p className="compare-diff-toggle">
            <button type="button" className="compare-link-button" aria-expanded={showSame} aria-controls={sameId} onClick={() => setShowSame(!showSame)}>
                {showSame ? `Hide the ${same.length} ${same.length === 1 ? "row" : "rows"} that are the same` : `Show the ${same.length} ${same.length === 1 ? "row" : "rows"} that ${same.length === 1 ? "is" : "are"} the same`}
            </button>
        </p>
    )
    return (
        <>
            {differing.length === 0 && <p className="note">These records are the same in every row listed here.</p>}
            {shown.length === 0 ? null : asList ? (
                <ul id={sameId} className="compare-diff-list" aria-label="What differs between the selected records">
                    {shown.map((row) => (
                        <li key={row.key} className="compare-diff-item">
                            <span className="compare-diff-label">{row.label}</span>
                            {columns.map((entry, index) => (
                                <span key={entry.column.key} className="compare-diff-pair">
                                    <LetterMark letter={entry.letter} />
                                    <span className="compare-diff-value"><Cell cell={row.cells[index]} /></span>
                                </span>
                            ))}
                        </li>
                    ))}
                </ul>
            ) : (
                <TableScroll always label="What differs between the selected records" className="compare-aligned-scroll">
                    <table id={sameId} className="data-table compare-aligned compare-diff-table">
                        <caption className="compare-aligned-caption">What differs between the selected records, one column per record</caption>
                        <thead>
                            <tr>
                                <th scope="col" className="compare-aligned-quantity">Row</th>
                                {columns.map((entry) => (
                                    <th key={entry.column.key} scope="col" className="compare-aligned-head"><LetterMark letter={entry.letter} /></th>
                                ))}
                            </tr>
                        </thead>
                        <tbody>
                            {shown.map((row) => (
                                <Fragment key={row.key}>
                                    <tr>
                                        <th scope="row" className="compare-aligned-quantity">{row.label}</th>
                                        {columns.map((entry, index) => <td key={entry.column.key} className="compare-aligned-cell compare-cell-wrap"><Cell cell={row.cells[index]} /></td>)}
                                    </tr>
                                </Fragment>
                            ))}
                        </tbody>
                    </table>
                </TableScroll>
            )}
            {toggle}
        </>
    )
}
