import { useMemo } from "react"
import { RecordLink } from "./RecordLink"
import { observationWords } from "../domain/recordWords"
import "../conformer-group.css"
import "../entry-science.css"
import "../energy-display.css"
import type { ConformerProjection } from "../api/speciesEntryApi"
import type { SinglePointsState } from "../hooks/useSpeciesSinglePoints"
import { conformerLabel } from "../domain/conformerEvidence"
import {
    ENERGY_DISPLAY_UNITS,
    energyUnitLabel,
    formatEnergyValue,
    type EnergyDisplayUnit,
} from "../domain/energyUnits"
import { calculationMethodFromWire, programLabeler } from "../domain/methodSummary"
import { toolReleaseLabel } from "../domain/provenanceFormat"
import { LevelLabelScope } from "./LevelLabel"
import { SectionHeading } from "./PageSections"
import { ReviewChip } from "./ReviewChip"
import { ReviewMark } from "./ReviewMark"
import { Dash } from "./table/Absent"
import { MethodCell } from "./table/MethodCell"
import { MethodDetails } from "./table/MethodDetails"
import { methodColumn, recordColumn, valueColumn, type RecordColumn } from "./table/columns"
import { RecordTable } from "./table/RecordTable"
import "../record-table.css"
import "../entry-numbers.css"

type Calculation = NonNullable<NonNullable<ConformerProjection["observations"]>[number]["calculations"]>[number]

// One row per single-point CALCULATION, never per observation: an
// observation that deposited two independent sp calculations (a real,
// fixture-covered case) gets two rows, not one row hiding a second value.
// An observation with no sp calculation at all still gets exactly one row
// -- absent evidence is a row that says so, never a row that disappears.
type Row = { key: string; observationRef: string; calculation: Calculation | null }

const UNITS = ENERGY_DISPLAY_UNITS.map((id) => ({ id, label: energyUnitLabel(id) }))
const isUnit = (id: string): id is EnergyDisplayUnit => (ENERGY_DISPLAY_UNITS as readonly string[]).includes(id)
const reviewOf = (calculation: Calculation): string | null => {
    const status = (calculation as { review?: { status?: unknown } }).review?.status
    return typeof status === "string" ? status : null
}

function buildRows(observations: NonNullable<ConformerProjection["observations"]>): Row[] {
    const rows: Row[] = []
    for (const observation of observations) {
        const ref = observation.conformer_observation.conformer_observation_ref
        const spCalculations = (observation.calculations ?? []).filter((calculation) => calculation.type === "sp")
        if (spCalculations.length === 0) {
            rows.push({ key: ref, observationRef: ref, calculation: null })
            continue
        }
        for (const calculation of spCalculations) {
            rows.push({ key: `${ref}-${calculation.calculation_ref}`, observationRef: ref, calculation })
        }
    }
    return rows
}

/**
 * A record table, not a card per observation: one row per single-point CALCULATION, never per observation. The energy
 * unit is one choice for the whole table, named in the column header, and every cell is converted from the stored
 * hartree value, so switching units never compounds rounding.
 *
 * `valueHartree` is joined from `spEnergies` (`api/speciesCalculationsApi.ts`) by `calculation_ref`, since the
 * calculation summaries this tab already had (`conformer.observations[].calculations`) do not carry a result value at
 * all. A calculation ref with no matching energy record (the enrichment fetch failed, or genuinely has no parsed
 * energy) still renders its row; the energy cell alone says "not recorded". An observation with no single-point
 * calculation at all ALSO keeps its row (`buildRows` above), so an 11-observation entry never looks like it only
 * deposited 7 sightings of single-point evidence.
 */
export function ConformerSinglePointTab({ conformer, spEnergies }: {
    conformer: ConformerProjection
    spEnergies: SinglePointsState
}) {
    const observations = conformer.observations ?? []
    const rows = useMemo(() => buildRows(observations), [observations])
    const observationNumbers = new Map(observations.map((observation, index) => [observation.conformer_observation.conformer_observation_ref, index + 1] as const))
    const energyByCalculationRef = useMemo(() => new Map(
        (spEnergies.status === "ready" ? spEnergies.records : []).map((record) => [record.calculation.calculation_ref, record.energy?.energy_hartree ?? null]),
    ), [spEnergies])
    const methods = useMemo(() => new Map(rows.map((row) => [row, row.calculation ? calculationMethodFromWire({ ...row.calculation, calculation_type: row.calculation.type }) : null] as const)), [rows])
    const labelOf = useMemo(() => programLabeler([...methods.values()].flatMap((summary) => (summary ? [summary] : []))), [methods])
    const names = useMemo(() => new Map(rows.map((row, index) => [row, row.calculation ? `Calculation ${index + 1}` : observationWords(observationNumbers.get(row.observationRef))] as const)),
        // eslint-disable-next-line react-hooks/exhaustive-deps
        [rows, observations])
    const calculationNumber = new Map(rows.map((row, index) => [row, index + 1] as const))

    const columns = ({ unit }: { unit: string }): RecordColumn<Row>[] => {
        const shownUnit: EnergyDisplayUnit = isUnit(unit) ? unit : "hartree"
        const hartreeOf = (row: Row): number | null => (row.calculation ? energyByCalculationRef.get(row.calculation.calculation_ref) ?? null : null)
        return [
            recordColumn<Row>({
                id: "observation", header: "Observation", priority: 1,
                cell: (row) => <RecordLink kind="conformer-observation" to={`/conformer-observations/${row.observationRef}`} label={observationWords(observationNumbers.get(row.observationRef))} />,
            }),
            valueColumn<Row>({
                id: "calculation", header: "Calculation", numeric: false, priority: 1,
                cell: (row) => (row.calculation
                    ? <RecordLink kind="calculation" to={`/calculations/${row.calculation.calculation_ref}`} label={`Calculation ${calculationNumber.get(row) ?? 0}`} />
                    : "not recorded"),
            }),
            valueColumn<Row>({
                id: "energy", header: "Energy", unit: energyUnitLabel(shownUnit), numeric: true, priority: 1, filter: false, groupRange: false,
                value: hartreeOf,
                shown: (row) => { const hartree = hartreeOf(row); return hartree === null ? null : { text: formatEnergyValue(hartree, shownUnit) } },
                cell: (row) => {
                    if (!row.calculation) return <span className="energy-display-absent">no single-point calculation recorded</span>
                    if (spEnergies.status === "failed") return <span className="energy-display-absent">could not be read</span>
                    const hartree = hartreeOf(row)
                    if (hartree === null) return <span className="energy-display-absent">not recorded</span>
                    return <span className="energy-display-value" data-testid="energy-display-value">{formatEnergyValue(hartree, shownUnit)}</span>
                },
            }),
            methodColumn<Row>({
                header: "Method", priority: 1,
                cell: (row, context) => {
                    const summary = methods.get(row)
                    if (!summary) return <Dash />
                    return <MethodCell summary={summary} recordName={names.get(row) ?? "Calculation"} label={labelOf} open={context.detailOpen} detailId={context.detailId} onToggle={context.toggleDetail} compact={context.compact} plain={context.list} />
                },
            }),
            {
                id: "tool", header: "Tool", type: "tool", priority: 2,
                cell: (row) => {
                    const tool = row.calculation ? toolReleaseLabel(row.calculation.workflow_tool_release) : null
                    return tool ? <span className="t-preserve-case">{tool}</span> : <Dash />
                },
            },
            {
                id: "review", header: "Review", type: "status", priority: 2,
                cell: (row, context) => {
                    const status = row.calculation ? reviewOf(row.calculation) : null
                    if (!status) return <Dash />
                    return context.compact ? <ReviewMark status={status} /> : <ReviewChip status={status} explain={false} />
                },
            },
        ]
    }

    return (
        <section className="ledger-section" aria-labelledby="sp-heading">
            <div className="ledger-heading">
                <p className="eyebrow">Evidence for this conformer</p>
                <SectionHeading id="sp-heading">Single-point energy</SectionHeading>
                <p>Single-point energy evidence for {conformerLabel(conformer)}, one row per deposited observation.</p>
            </div>
            {spEnergies.status === "failed" && (
                <p className="note" role="alert">The single-point energies could not be read.</p>
            )}
            {(spEnergies.status === "loading" || spEnergies.status === "idle") && (
                <p className="note" role="status">
                    The energies are still being read from the archive; an energy shown as not recorded may simply not have arrived yet.
                </p>
            )}
            {spEnergies.status === "ready" && spEnergies.capped && (
                <p className="note" role="note">
                    This entry has more single-point energies than this page reads ({spEnergies.records.length} were read). An energy
                    shown as not recorded may be one that was not read, not one that is missing from the archive.
                </p>
            )}
            {rows.length === 0 ? (
                <p className="empty-projection">No deposited observations are projected for this conformer.</p>
            ) : (
                <LevelLabelScope>
                    <RecordTable<Row>
                        rows={rows}
                        columns={columns}
                        rowId={(row) => `sp-${row.key}`}
                        caption="Single-point energies"
                        label="Single-point energies"
                        units={UNITS}
                        views
                        nameOf={(row) => names.get(row) ?? row.key}
                        listHeading={3}
                        noun={{ one: "calculation", many: "calculations" }}
                        detail={(row) => {
                            const summary = methods.get(row)
                            return summary ? <MethodDetails summary={summary} recordName={names.get(row) ?? "Calculation"} /> : null
                        }}
                    />
                </LevelLabelScope>
            )}
        </section>
    )
}
