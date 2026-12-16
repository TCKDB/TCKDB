import { Fragment } from "react"
import { methodLineParts, programLine, programSegments, shortLine, type MethodSummary, type Program } from "../../domain/methodSummary"
import { LevelLabel } from "../LevelLabel"

/**
 * The method of one record in two lines: the levels, then the programs. The whole cell is one button that opens the
 * details; nothing inside it is a link. Its name is the visible text between a hidden "Method of <record>:" and
 * ", details", so what a reader sees is part of what is announced. `detailId` names the details it controls while they are open.
 */
export function MethodCell({ summary, recordName, label, open, detailId, onToggle, compact = false, plain = false }: {
    summary: MethodSummary
    recordName: string
    label: (program: Program) => string
    open: boolean
    detailId: string
    onToggle: () => void
    /** One line: the levels may be cut short, so the title holds the whole method line and the programs (which stay in the name for a screen reader). */
    compact?: boolean
    /** The method as text, not a button: in a list of records, where the record's More button opens the details. */
    plain?: boolean
}) {
    const parts = methodLineParts(summary)
    const { structure, rest } = programSegments(summary, label)
    const programs = programLine(summary, label)
    const levels = (
        <span className="method-cell-levels">
            {parts.map((part, index) => (
                <Fragment key={index}>
                    {part.type === "text" ? part.text : <span className="method-cell-level"><LevelLabel levelOfTheory={part.shown} link={false} plain /></span>}
                </Fragment>
            ))}
        </span>
    )
    const programsLine = (structure.length > 0 || rest.length > 0) && (
        <span className="method-cell-programs t-preserve-case">
            {structure.join(" · ")}
            {rest.length > 0 && <>{structure.length > 0 && " "}<span className="method-cell-divider" aria-hidden="true">│</span> {rest.join(" · ")}</>}
        </span>
    )
    if (plain) return <div className="method-cell-plain">{levels}{programsLine}</div>
    return (
        <button
            type="button"
            id={`${detailId}-toggle`}
            className="method-cell"
            aria-expanded={open}
            aria-controls={open ? detailId : undefined}
            onClick={onToggle}
            title={compact ? [shortLine(summary), programs].filter(Boolean).join("\n") : undefined}
        >
            <span className="record-table-visually-hidden">Method of {recordName}: </span>
            {levels}
            {compact && programs && <span className="record-table-visually-hidden t-preserve-case">, programs {programs}</span>}
            {!compact && programsLine}
            <span className="record-table-visually-hidden">, details</span>
        </button>
    )
}
