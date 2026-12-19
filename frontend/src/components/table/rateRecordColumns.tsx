import { BarrierlessMarker } from "../BarrierlessMarker"
import { HardFailFlag } from "../TrustAssessment"
import { ReviewChip } from "../ReviewChip"
import { ReviewMark } from "../ReviewMark"
import { aUnitsWord, modelKindWord, originWord, rateTreatmentWord, startingUpper, tunnellingWord } from "../../domain/kineticsWords"
import { aCellText, formatArrheniusValue, pressureText, rateAbsence, sharedAUnits, type KineticsRow } from "../../domain/kineticsTable"
import { formatQuantity } from "../../domain/quantityFormat"
import type { ReactionKineticsRecord } from "../../api/reactionEntryApi"
import type { Program } from "../../domain/methodSummary"
import { AbsentDash } from "./AbsentDash"
import { methodColumn, recordColumn, valueColumn, type RecordColumn } from "./columns"
import { MethodCell } from "./MethodCell"
import { WordOrCode } from "./WordOrCode"

/**
 * The columns of the table of rate records: the record and its status, A, n, Ea, the fitted range, pressure,
 * tunnelling, model kind, origin, rate treatment (when some record has no saddle point) and the method cell. One list,
 * so the reaction entry and the compare page's picker show the same numbers the same way.
 */
export function rateRecordColumns(rows: readonly KineticsRow[], { nameOf, labelOf, trustOf }: {
    /** The record's name on this page. */
    nameOf: (row: KineticsRow) => string
    labelOf: (program: Program) => string
    /** What the page read of the record's trust, when it read any. */
    trustOf: (row: KineticsRow) => ReactionKineticsRecord["trust"] | null | undefined
}): RecordColumn<KineticsRow>[] {
    const unit = sharedAUnits(rows)
    const mixed = new Set(rows.filter((row) => row.record.parameters.A != null).map((row) => row.aUnits ?? "")).size > 1
    const hasN = rows.some((row) => row.record.parameters.n != null)
    const hasEa = rows.some((row) => row.record.parameters.Ea_kj_mol != null)
    const barrierless = rows.some((row) => row.record.barrierless)
    const number = (value: number | null | undefined) => (value == null ? <AbsentDash /> : <code className="data">{formatArrheniusValue(value)}</code>)
    const shownOf = (value: number | null | undefined) => {
        if (value == null) return null
        const text = formatArrheniusValue(value)
        return text.includes("×") ? null : { text }
    }
    const bound = (value: number) => formatQuantity("thermo_temperature_k", value)?.value ?? String(value)
    return [
        recordColumn<KineticsRow>({
            header: "Record",
            priority: 1,
            cell: (row, context) => (
                <>
                    <span className="entry-numbers-record">{nameOf(row)}</span>
                    <span className="entry-numbers-review">{context.compact ? <ReviewMark status={row.review} /> : <ReviewChip status={row.review} explain={false} />}</span>
                    <HardFailFlag trust={trustOf(row)} />
                    {row.record.barrierless && <BarrierlessMarker />}
                </>
            ),
        }),
        // The unit of A is printed in each cell when the records do not share one; then the column has no order or range.
        valueColumn<KineticsRow>({
            id: "a", header: "A", unit: unit ? aUnitsWord(unit) : null, unitInCell: mixed, numeric: unit !== null, priority: 1,
            ...(unit !== null && { value: (row: KineticsRow) => row.record.parameters.A ?? null }),
            shown: (row) => shownOf(row.record.parameters.A),
            cell: (row) => {
                const text = aCellText(row.record)
                if (text === null) {
                    const absence = rateAbsence(row.record)
                    return absence ? <span className="entry-numbers-absent">{absence}</span> : <AbsentDash />
                }
                return <code className="data">{text}{mixed && <> <span className="record-table-unit-line">{aUnitsWord(row.aUnits)}</span></>}</code>
            },
        }),
        ...(hasN ? [valueColumn<KineticsRow>({
            id: "n", header: "n", numeric: true, priority: 1, value: (row) => row.record.parameters.n ?? null,
            shown: (row) => shownOf(row.record.parameters.n), cell: (row) => number(row.record.parameters.n),
        })] : []),
        ...(hasEa ? [valueColumn<KineticsRow>({
            id: "ea", header: "Ea", unit: "kJ/mol", numeric: true, priority: 1, value: (row) => row.record.parameters.Ea_kj_mol ?? null,
            shown: (row) => shownOf(row.record.parameters.Ea_kj_mol), cell: (row) => number(row.record.parameters.Ea_kj_mol),
        })] : []),
        valueColumn<KineticsRow>({
            id: "trange", header: "T range", unit: "K", numeric: true, kind: "range", priority: 1,
            value: (row) => row.coverage?.[0] ?? null, range: (row) => row.coverage, filter: "covers", bound,
            cell: (row) => (row.coverage ? <code className="data">{bound(row.coverage[0])}–{bound(row.coverage[1])}</code> : <AbsentDash />),
        }),
        valueColumn<KineticsRow>({
            id: "pressure_bar", header: "Pressure", unit: "bar", numeric: true, align: "start", priority: 2, value: (row) => row.pressure.bar,
            bound: (value) => `${value} bar`, cell: (row) => pressureText(row.record).replace(/ bar$/, ""),
        }),
        valueColumn<KineticsRow>({
            id: "tunnelling_model", header: "Tunnelling", numeric: false, priority: 2,
            cell: (row) => (row.record.tunneling_model ? <WordOrCode word={startingUpper(tunnellingWord(row.record.tunneling_model))} code={row.record.tunneling_model} /> : <AbsentDash />),
        }),
        valueColumn<KineticsRow>({
            id: "model_kind", header: "Model kind", numeric: false, priority: 3,
            cell: (row) => <WordOrCode word={modelKindWord(row.record.model_kind)} code={row.record.model_kind} />,
        }),
        valueColumn<KineticsRow>({
            id: "origin", header: "Origin", numeric: false, priority: 3,
            cell: (row) => <WordOrCode word={startingUpper(originWord(row.record.scientific_origin))} code={row.record.scientific_origin} />,
        }),
        ...(barrierless ? [valueColumn<KineticsRow>({
            id: "rate_treatment", header: "Rate treatment", numeric: false, priority: 2,
            cell: (row) => (row.record.barrierless
                ? <WordOrCode word={startingUpper(rateTreatmentWord(row.record.barrierless.method))} code={row.record.barrierless.method} />
                : "Through a transition state"),
        })] : []),
        methodColumn<KineticsRow>({
            header: "Method",
            priority: 1,
            cell: (row, context) => (
                <MethodCell summary={row.method} recordName={nameOf(row)} label={labelOf} open={context.detailOpen} detailId={context.detailId} onToggle={context.toggleDetail} compact={context.compact} plain={context.list} />
            ),
        }),
    ]
}
