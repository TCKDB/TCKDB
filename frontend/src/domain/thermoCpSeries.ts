import type { ConformerProjection } from "../api/speciesEntryApi"
import type { ThermoRecord } from "../api/thermoApi"
import { conformerLabel, thermoConformerGroupRef } from "./conformerEvidence"
import {
    type CpUnit,
    type NasaBlock,
    convertCpForDisplay,
    isNasaFitUsable,
    nasaCpCurve,
} from "./thermoNasa"

/** What a chart draws against temperature: heat capacity, enthalpy relative to 298 K, or entropy. */
export type ThermoQuantity = "cp" | "dh" | "s"

/** The quantity's value in the unit the archive stores it in. */
export type ThermoQuantityPoint = { temperatureK: number; value: number }

export const THERMO_QUANTITY_WORDS: Readonly<Record<ThermoQuantity, string>> = {
    cp: "Cp", dh: "H(T) − H(298 K)", s: "S",
}

/** The stored unit of each quantity; heat capacity and entropy are in J/mol·K, the enthalpy change in kJ/mol. */
export const THERMO_QUANTITY_STORED_UNIT: Readonly<Record<ThermoQuantity, string>> = {
    cp: "J/mol·K", dh: "kJ/mol", s: "J/mol·K",
}

/** The unit a quantity is shown in; the calorie units are a display conversion at 1 cal = 4.184 J. */
export function thermoQuantityUnitLabel(quantity: ThermoQuantity, unit: CpUnit): string {
    if (unit === "j_mol_k") return THERMO_QUANTITY_STORED_UNIT[quantity]
    return quantity === "dh" ? "kcal/mol" : "cal/mol·K"
}

export type CpDisplayPoint = { temperatureK: number; cpDisplay: number }

export type CpChartSeries = {
    thermoRef: string
    /** The conformer's own display label when this record traces to one
     * (`thermoConformerGroupRef`); the record's own ref otherwise -- never
     * a generic "Series N", so a reader can tell WHICH conformer (or which
     * unlinked record) a line belongs to without cross-referencing anything. */
    label: string
    /** True only when this record traces to the entry page's currently
     * selected conformer -- drives the highlight, never drives inclusion:
     * every record still gets its own series regardless of selection. */
    isSelected: boolean
    hasUsableFit: boolean
    hasMeasuredPoints: boolean
    measured: CpDisplayPoint[]
    fitted: { low: CpDisplayPoint[]; high: CpDisplayPoint[] } | null
    /** Why the record has no curve for the quantity drawn, in words; null when it has one or the quantity is Cp. */
    absent?: string | null
}

/** The temperatures a record's own range covers: its stated coverage, else the span of its points; null when it has neither. */
export function thermoRange(record: ThermoRecord): [number, number] | null {
    const coverage = record.temperature_coverage
    if (coverage?.record_min_k != null && coverage?.record_max_k != null) return [coverage.record_min_k, coverage.record_max_k]
    const temperatures = (record.points ?? []).map((point) => point.temperature_k)
    return temperatures.length > 0 ? [Math.min(...temperatures), Math.max(...temperatures)] : null
}

/** Why a record has no enthalpy-change points, or null when it has them. */
export function enthalpyAbsence(record: ThermoRecord): string | null {
    if (record.h298_kj_mol == null) return "no enthalpy at 298 K on this record, so no change from it can be drawn"
    if ((record.points ?? []).some((point) => point.h_kj_mol == null)) return "some deposited points state no enthalpy, so no change from 298 K is drawn"
    return null
}

/**
 * The quantity's deposited points that lie inside the record's own range, in the unit the archive stores. Nothing is
 * interpolated or taken from another record. `dh` is the point's own enthalpy minus the record's own enthalpy at 298 K;
 * a record that states no enthalpy at 298 K, or has a point without one, has none.
 */
export function thermoQuantityPoints(record: ThermoRecord, quantity: ThermoQuantity): ThermoQuantityPoint[] {
    const range = thermoRange(record)
    if (!range) return []
    if (quantity === "dh" && enthalpyAbsence(record) !== null) return []
    const base = record.h298_kj_mol ?? 0
    return (record.points ?? []).flatMap((point) => {
        if (point.temperature_k < range[0] || point.temperature_k > range[1]) return []
        const value = quantity === "cp" ? point.cp_j_mol_k : quantity === "s" ? point.s_j_mol_k : point.h_kj_mol == null ? null : point.h_kj_mol - base
        return value == null ? [] : [{ temperatureK: point.temperature_k, value }]
    })
}

/** Other minus reference, at each temperature where both state a deposited point; none outside either range. */
export function thermoDifferencePoints(series: readonly ThermoQuantityPoint[], reference: readonly ThermoQuantityPoint[]): ThermoQuantityPoint[] {
    const base = new Map(reference.map((point) => [point.temperatureK, point.value]))
    return series.flatMap((point) => (base.has(point.temperatureK) ? [{ temperatureK: point.temperatureK, value: point.value - (base.get(point.temperatureK) as number) }] : []))
}

/**
 * One chart series per DEPOSITED thermo record on this entry -- never
 * combined, never Boltzmann-averaged (see the module docstring on
 * `ThermoCpChart.tsx` for why). Order matches `records`' own order
 * one-to-one, so `series[i]` is always `records[i]`'s own series; nothing
 * here re-sorts or re-groups by conformer.
 */
export function buildCpChartSeries(
    records: readonly ThermoRecord[],
    conformers: readonly ConformerProjection[],
    selectedConformerGroupRef: string | null,
    unit: CpUnit,
    options: { quantity?: ThermoQuantity; /** Draw only inside each record's own range (a comparison); the default draws every point. */ clip?: boolean } = {},
): CpChartSeries[] {
    return records.map((record) => buildOneSeries(record, conformers, selectedConformerGroupRef, unit, options.quantity ?? "cp", options.clip ?? false))
}

/** The display conversion of a stored value: calories for the calorie unit, else as stored. */
function displayOf(value: number, unit: CpUnit): number {
    return convertCpForDisplay(value, unit)
}

function seriesLabel(record: ThermoRecord, conformers: readonly ConformerProjection[]): string {
    const ref = thermoConformerGroupRef(record)
    // A bare `record.thermo_ref` here would be visually and textually
    // IDENTICAL to the `<code>{record.thermo_ref}</code>` the record's own
    // card heading already renders elsewhere on this same tab
    // (`ThermoRecordCard` in `EntryThermoSection.tsx`) -- two elements with
    // the exact same accessible text on one page, which is exactly the
    // "stale value indistinguishable from a real one" shape of bug this
    // slice was warned to avoid. Prefixed so a reader (and a test) can
    // still find the record but the two are never string-identical.
    if (!ref) return `Unlinked record ${record.thermo_ref}`
    const match = conformers.find((candidate) => candidate.conformer_group.conformer_group_ref === ref)
    return match ? conformerLabel(match) : ref
}

function buildOneSeries(
    record: ThermoRecord,
    conformers: readonly ConformerProjection[],
    selectedConformerGroupRef: string | null,
    unit: CpUnit,
    quantity: ThermoQuantity,
    clip: boolean,
): CpChartSeries {
    const range = clip ? thermoRange(record) : null
    const inRange = (temperatureK: number) => !clip || (range !== null && temperatureK >= range[0] && temperatureK <= range[1])
    // Only heat capacity has a fitted curve here; enthalpy and entropy are drawn through the deposited points.
    const nasa = (quantity === "cp" ? (record.nasa ?? null) : null) as NasaBlock | null
    const hasUsableFit = isNasaFitUsable(nasa)
    const measuredSource = quantity === "cp" && !clip
        ? (record.points ?? []).filter((point) => point.cp_j_mol_k != null).map((point) => ({ temperatureK: point.temperature_k, value: point.cp_j_mol_k as number }))
        : thermoQuantityPoints(record, quantity)
    const hasMeasuredPoints = measuredSource.length > 0

    const measured: CpDisplayPoint[] = measuredSource.map((point) => ({ temperatureK: point.temperatureK, cpDisplay: displayOf(point.value, unit) }))

    const curve = nasaCpCurve(nasa)
    const clipped = (points: { temperatureK: number; cpJMolK: number }[]) => points.filter((pt) => inRange(pt.temperatureK))
    const fitted = curve && {
        low: clipped(curve.low).map((pt) => ({ temperatureK: pt.temperatureK, cpDisplay: displayOf(pt.cpJMolK, unit) })),
        high: clipped(curve.high).map((pt) => ({ temperatureK: pt.temperatureK, cpDisplay: displayOf(pt.cpJMolK, unit) })),
    }

    const linkedRef = thermoConformerGroupRef(record)
    return {
        thermoRef: record.thermo_ref,
        label: seriesLabel(record, conformers),
        isSelected: !!selectedConformerGroupRef && linkedRef === selectedConformerGroupRef,
        hasUsableFit,
        hasMeasuredPoints,
        measured,
        fitted,
        absent: quantity === "dh" ? enthalpyAbsence(record) : null,
    }
}
