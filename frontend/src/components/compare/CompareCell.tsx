import { PointGroup } from "../NumbersTable"
import { ValueLink } from "../ValueLink"
import type { CompareCell } from "../../domain/speciesCompare"

/** One cell as every table of values shows it: the same numbers, exponents and point-group subscripts. */
export function CompareCellView({ cell, to, showUnit = false }: { cell: CompareCell; to: string | null; showUnit?: boolean }) {
    if (cell.kind === "absent") return <span className="compare-absent">{cell.words}</span>
    const { value } = cell
    if (cell.note) return <><CompareValue value={value} to={to} showUnit={showUnit} /><span className="compare-cell-note">{cell.note}</span></>
    return <CompareValue value={value} to={to} showUnit={showUnit} />
}

function CompareValue({ value, to, showUnit }: { value: Extract<CompareCell, { kind: "value" }>["value"]; to: string | null; showUnit: boolean }) {
    if (value.kind === "pointGroup") return <PointGroup value={value.value as string} />
    if (value.kind === "code") return <code className="t-preserve-case">{value.value}</code>
    if (value.kind === "text") return <>{value.value}</>
    return <ValueLink value={value.exponent ? <>{value.value} × 10<sup>{value.exponent}</sup></> : value.value} unit={showUnit ? (value.unit ?? undefined) : undefined} to={to} full={value.full} />
}
