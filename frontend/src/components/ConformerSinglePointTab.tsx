import { useState } from "react"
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
    formatEnergyForDisplay,
    type EnergyDisplayUnit,
} from "../domain/energyUnits"
import { softwareLabel } from "../domain/provenanceFormat"
import { LevelLabel } from "./LevelLabel"
import { SectionHeading } from "./PageSections"
import { TableScroll } from "./TableScroll"

type Calculation = NonNullable<NonNullable<ConformerProjection["observations"]>[number]["calculations"]>[number]

// One row per single-point CALCULATION, never per observation: an
// observation that deposited two independent sp calculations (a real,
// fixture-covered case) gets two rows, not one row hiding a second value.
// An observation with no sp calculation at all still gets exactly one row
// -- absent evidence is a row that says so, never a row that disappears.
type Row = { key: string; observationRef: string; calculation: Calculation | null }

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
 * A table, not a card per observation: the energy unit is a single
 * control for the whole table (`unit` state below) -- one electronic
 * energy shown in one chosen unit at a time; every cell
 * carries its unit on the value itself (`formatEnergyForDisplay` has no
 * "value only" mode -- see `domain/energyUnits.ts` -- so switching away
 * from hartree can never leave a bare, ambiguous number in a cell).
 *
 * `valueHartree` is joined from `spEnergies` (`api/speciesCalculationsApi.ts`)
 * by `calculation_ref`, since the calculation summaries this tab already
 * had (`conformer.observations[].calculations`) do not carry a result
 * value at all (see that API module's own docstring for why). A
 * calculation ref with no matching energy record (the enrichment fetch
 * failed, or genuinely has no parsed energy) still renders its row -- the
 * energy cell alone says "not recorded", never a silently dropped row. An
 * observation with no sp calculation at all ALSO keeps its row (`buildRows`
 * above) -- dropping it would make an 11-observation entry look like it
 * only ever deposited 7 sightings of single-point evidence.
 */
export function ConformerSinglePointTab({ conformer, spEnergies }: {
    conformer: ConformerProjection
    spEnergies: SinglePointsState
}) {
    const [unit, setUnit] = useState<EnergyDisplayUnit>("hartree")
    const observations = conformer.observations ?? []
    const rows = buildRows(observations)
    const observationNumbers = new Map(observations.map((observation, index) => [observation.conformer_observation.conformer_observation_ref, index + 1] as const))
    const energyByCalculationRef = new Map(
        (spEnergies.status === "ready" ? spEnergies.records : []).map((record) => [record.calculation.calculation_ref, record.energy?.energy_hartree ?? null]),
    )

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
                <>
                    {/* ONE unit switcher for the whole table -- every row's
                        energy cell reads off this same `unit` state, rather
                        than each row owning its own toggle. */}
                    <fieldset className="energy-toggle" aria-label="Energy display unit for every row below">
                        <legend>Units</legend>
                        {ENERGY_DISPLAY_UNITS.map((candidate) => (
                            <button
                                key={candidate}
                                type="button"
                                aria-pressed={unit === candidate}
                                onClick={() => setUnit(candidate)}
                            >
                                {energyUnitLabel(candidate)}
                            </button>
                        ))}
                    </fieldset>
                    <TableScroll label="Single-point energies" className="table-scroll--compact">
                        <table className="data-table" aria-label="Single-point energies">
                            <thead>
                                <tr>
                                    <th scope="col">Observation</th>
                                    <th scope="col">Calculation</th>
                                    <th scope="col">Energy</th>
                                    <th scope="col">Level of theory</th>
                                    <th scope="col">Software</th>
                                </tr>
                            </thead>
                            <tbody>
                                {rows.map((row, index) => {
                                    const valueHartree = row.calculation
                                        ? energyByCalculationRef.get(row.calculation.calculation_ref) ?? null
                                        : null
                                    return (
                                        <tr key={row.key}>
                                            <td data-label="Observation">
                                                <RecordLink kind="conformer-observation" to={`/conformer-observations/${row.observationRef}`} label={observationWords(observationNumbers.get(row.observationRef))} />
                                            </td>
                                            <td data-label="Calculation">
                                                {row.calculation
                                                    ? <RecordLink kind="calculation" to={`/calculations/${row.calculation.calculation_ref}`} label={`Calculation ${index + 1}`} />
                                                    : "not recorded"}
                                            </td>
                                            <td className="num" data-label="Energy">
                                                {!row.calculation ? (
                                                    <span className="energy-display-absent">no single-point calculation recorded</span>
                                                ) : spEnergies.status === "failed" ? (
                                                    <span className="energy-display-absent">could not be read</span>
                                                ) : valueHartree === null ? (
                                                    <span className="energy-display-absent">not recorded</span>
                                                ) : (
                                                    <span className="energy-display-value" data-testid="energy-display-value">
                                                        {formatEnergyForDisplay(valueHartree, unit)}
                                                    </span>
                                                )}
                                            </td>
                                            <td data-label="Level of theory">
                                                {row.calculation?.level_of_theory ? <LevelLabel levelOfTheory={row.calculation.level_of_theory} /> : "not recorded"}
                                            </td>
                                            <td data-label="Software">
                                                {row.calculation ? (softwareLabel(row.calculation.software_release) ?? "not recorded") : "not recorded"}
                                            </td>
                                        </tr>
                                    )
                                })}
                            </tbody>
                        </table>
                    </TableScroll>
                </>
            )}
        </section>
    )
}
