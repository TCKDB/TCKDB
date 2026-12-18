import { Link } from "react-router-dom"
import "../../compare.css"
import { seriesColor } from "../../domain/thermoCpChartLayout"
import { seriesDash } from "../../domain/arrheniusChartLayout"
import { inlineForSummaries, programLabeler, programLine, shortLine } from "../../domain/methodSummary"
import type { LetteredColumn } from "../../domain/speciesCompare"
import { valueRecordLinks } from "../../domain/speciesValues"
import { LicenceLabel } from "../LicenceLabel"
import { ReviewChip } from "../ReviewChip"

/** A letter's swatch: its colour and its dash, so no record is told apart by colour alone. */
export function LetterMark({ letter }: { letter: string }) {
    const index = letter.charCodeAt(0) - 65
    return (
        <span className="compare-letter">
            <svg className="compare-swatch" viewBox="0 0 24 6" width="24" height="6" aria-hidden="true" focusable="false">
                <line x1="0" y1="3" x2="24" y2="3" stroke={seriesColor(index)} strokeWidth="3" strokeDasharray={seriesDash(index) || undefined} />
            </svg>
            <span className="compare-letter-text">{letter}</span>
        </span>
    )
}

/**
 * The records being compared, one item each: its letter with a swatch, the first line of its method in the catalogue's
 * spelling, the programs, its review status and licence, a link to the record and a button that takes it out.
 * Letters follow the order the records were picked and say nothing about them.
 */
export function SelectedStrip({ columns, implicit, onRemove }: {
    columns: readonly LetteredColumn[]
    /** Nothing was picked: every record of a short list is shown, lettered in the archive's order. */
    implicit: boolean
    onRemove: (ref: string, index: number) => void
}) {
    const summaries = columns.map((entry) => entry.column.row.method)
    const inline = inlineForSummaries(summaries)
    const label = programLabeler(summaries)
    return (
        <div className="compare-strip">
            <ul className="compare-strip-list" aria-label="Records being compared">
                {columns.map((entry, index) => {
                    const { column, letter } = entry
                    const programs = programLine(column.row.method, label)
                    const { to } = valueRecordLinks({ ...column.row, entryRef: column.entryRef })
                    return (
                        <li key={column.key} className="compare-strip-item">
                            <LetterMark letter={letter} />
                            <span className="compare-strip-method">
                                <span className="compare-strip-level">{shortLine(column.row.method, inline)}</span>
                                {programs && <span className="compare-strip-programs t-preserve-case">{programs}</span>}
                            </span>
                            <ReviewChip status={column.row.review} explain={false} />
                            <LicenceLabel license={column.row.license} />
                            {to && <Link className="compare-strip-link" to={to} aria-label={`Open record ${letter}`}>Open record</Link>}
                            {!implicit && (
                                <button type="button" className="compare-strip-remove" aria-label={`Remove ${letter} from the comparison`} onClick={() => onRemove(column.ref, index)}>
                                    <span aria-hidden="true">✕</span>
                                </button>
                            )}
                        </li>
                    )
                })}
            </ul>
            <p className="note compare-strip-note">
                {implicit
                    ? "No records were picked, so all are shown, lettered in the archive's order. Letters are not a ranking."
                    : "Letters follow the order you picked; they are not a ranking."}
            </p>
        </div>
    )
}
