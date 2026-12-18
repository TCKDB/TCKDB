import type { ReactionFullCalculationEvidence, ReactionKineticsRecord } from "../api/reactionEntryApi"
import { aUnitsWord, pressureContextWord } from "./kineticsWords"
import { kineticsMethod, methodFingerprint, type MethodSummary } from "./methodSummary"
import { formatQuantity } from "./quantityFormat"
import { resolveKineticsLevels, type DependencyEdgeInfo } from "./reactionKineticsLevels"

/** R in kJ mol⁻¹ K⁻¹. */
export const GAS_CONSTANT_KJ_MOL_K = 8.314462618e-3

/**
 * k(T) = A·(T/T0)^n·exp(−Ea/(R·T)) for one (modified-)Arrhenius term.
 *
 * `T0_k` is the record's reference temperature and defaults to 1 K, the plain
 * A·T^n form (and what a record served before the field existed meant).
 * Leaving it out for a record that has one is wrong by a factor of T0^n.
 */
export function arrheniusTermK(A: number, n: number | null | undefined, Ea_kj_mol: number | null | undefined, temperatureK: number, T0_k: number | null | undefined = 1): number {
    const exponent = n ?? 0
    const ea = Ea_kj_mol ?? 0
    return A * Math.pow(temperatureK / (T0_k ?? 1), exponent) * Math.exp(-ea / (GAS_CONSTANT_KJ_MOL_K * temperatureK))
}

export const TABLE_POINT_COUNT = 12

export interface KineticsTableRow {
    temperatureK: number
    k: number
}

/**
 * k(T) sampled at `TABLE_POINT_COUNT` evenly spaced temperatures over the
 * record's own fitted range -- the table equivalent of the Arrhenius
 * chart.
 * Only computed for a plain `arrhenius`/`modified_arrhenius` record (a
 * single `A`) or `multi_arrhenius` (summed over its own terms) -- a
 * pressure-dependent form (PLOG/Chebyshev/falloff) has no single k(T)
 * curve without a pressure, and is excluded (`null`) rather than plotted
 * against an unstated pressure.
 *
 * Pinned against hand-computed values (`kineticsTable.test.ts`): for
 * `kin_spkzatwjlvmmnja3i5im4fl7hq` (A=3025.44 cm³ mol⁻¹ s⁻¹, n=3.11242,
 * Ea=39.9711 kJ/mol, 300–3000 K), k(300 K) = 1.7029×10⁴, k(3000 K) =
 * 4.0467×10¹³.
 *
 * A third-body record is gated out here too: its
 * rate depends on bath-gas concentration, not on temperature alone, so
 * `arrheniusTermK`'s T-only formula is not this record's actual k(T)
 * either. `ArrheniusChart.tsx` already excludes a third-body record from
 * the CHART with that exact reason -- this table is that same record's
 * one remaining surface, and it must refuse the same numbers for the same
 * reason rather than hand them out.
 */
export function computeKineticsTable(record: Pick<ReactionKineticsRecord, "plog_entries" | "chebyshev" | "falloff" | "is_third_body" | "temperature_coverage" | "multi_arrhenius" | "parameters">): KineticsTableRow[] | null {
    const terms = arrheniusTerms(record)
    const min = record.temperature_coverage?.record_min_k
    const max = record.temperature_coverage?.record_max_k
    if (!terms || min == null || max == null || !(max > min)) return null

    const rows: KineticsTableRow[] = []
    for (let i = 0; i < TABLE_POINT_COUNT; i++) {
        const temperatureK = min + (i * (max - min)) / (TABLE_POINT_COUNT - 1)
        rows.push({ temperatureK, k: termsK(terms, temperatureK) })
    }
    return rows
}

type ArrheniusTerm = { A: number; n?: number | null; Ea_kj_mol?: number | null; T0_k?: number }
type TermSource = Pick<ReactionKineticsRecord, "plog_entries" | "chebyshev" | "falloff" | "is_third_body" | "multi_arrhenius" | "parameters">

/** The model kinds whose k depends on temperature alone. */
const TEMPERATURE_ONLY_KINDS: ReadonlySet<string> = new Set(["arrhenius", "modified_arrhenius", "multi_arrhenius"])

/**
 * The (modified-)Arrhenius terms of a record whose k depends on temperature alone; null for a pressure-dependent or
 * third-body form. A sum-of-Arrhenius term carries no T0 of its own (always 1 K); the scalar record's T0_k applies to
 * its own A, n and Ea.
 */
function arrheniusTerms(record: TermSource): ArrheniusTerm[] | null {
    if (record.plog_entries || record.chebyshev || record.falloff || record.is_third_body) return null
    if (record.multi_arrhenius && record.multi_arrhenius.length > 0) return record.multi_arrhenius
    return record.parameters.A != null
        ? [{ A: record.parameters.A, n: record.parameters.n, Ea_kj_mol: record.parameters.Ea_kj_mol, T0_k: record.parameters.T0_k }]
        : null
}

const termsK = (terms: readonly ArrheniusTerm[], temperatureK: number) => terms.reduce((sum, term) => sum + arrheniusTermK(term.A, term.n, term.Ea_kj_mol, temperatureK, term.T0_k), 0)

/** k at one temperature from the record's own parameters, or null when the form has no single k(T). The caller checks the fitted range. */
export function kineticsAt(record: TermSource & Pick<ReactionKineticsRecord, "model_kind">, temperatureK: number): number | null {
    if (!TEMPERATURE_ONLY_KINDS.has(record.model_kind)) return null
    const terms = arrheniusTerms(record)
    return terms ? termsK(terms, temperatureK) : null
}

/**
 * `rows`, with every `k` multiplied by `factor` -- the table's own half of
 * "the k(T) table must follow the same [unit] selection" as the chart
 * (`ArrheniusChart.tsx`). `factor` is computed ONCE by the caller via
 * `arrheniusUnitConversionFactor` (`domain/arrheniusUnits.ts`) -- this
 * function only applies an already-chosen, already-legal factor; it holds
 * no unit knowledge of its own; the SAME factor is what
 * `arrheniusChartLayout.ts`'s `convertArrheniusSeriesUnits` applies to the
 * plotted curve, so the chart and this table can never disagree about which
 * unit is shown. `factor === 1` (the identity -- no conversion requested,
 * or converting a unit to itself) returns `rows` UNCHANGED rather than
 * mapping a same-valued copy, so displaying a record in its own deposited
 * unit is an exact, zero-float-noise identity, never a `k * 1` round trip.
 */
export function convertKineticsTableRows(rows: readonly KineticsTableRow[], factor: number): KineticsTableRow[] {
    if (factor === 1) return rows as KineticsTableRow[]
    return rows.map((row) => ({ ...row, k: row.k * factor }))
}

export function log10Text(value: number): string {
    if (value <= 0) return "n/a"
    return Math.log10(value).toFixed(4)
}

const SUPERSCRIPT_DIGITS: Record<string, string> = {
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹", "-": "⁻",
}

function superscript(value: number): string {
    return String(value).split("").map((ch) => SUPERSCRIPT_DIGITS[ch] ?? ch).join("")
}

export function scientificText(value: number): string {
    if (value === 0) return "0"
    const exponent = Math.floor(Math.log10(Math.abs(value)))
    const mantissa = value / Math.pow(10, exponent)
    return `${mantissa.toFixed(4)}×10${superscript(exponent)}`
}

/** Same magnitude threshold `domain/quantityFormat.ts`'s own `scientific()` uses ([1e-2, 1e4)). */
const PLAIN_MAGNITUDE_MIN = 1e-2
const PLAIN_MAGNITUDE_MAX = 1e4

/**
 * A/n/Ea render as the RAW served number, string-for-string, EXCEPT when
 * the magnitude falls outside `[1e-2, 1e4)` -- a live `A` on the
 * `per_s`-order unimolecular route rendered as a bare 10-digit integer
 * ("9444750000"), unreadable next to k(T) values the SAME record's own
 * table already renders in scientific notation (`scientificText` above).
 *
 * Deliberately NOT `domain/quantityFormat.ts`'s `scientific()`/`fixed()`:
 * those round every value to N significant figures even inside the plain
 * range (`toPrecision(digits)` unconditionally), which would break this
 * page's own "every served number renders string-equal to the payload"
 * contract for the ordinary case (`ReactionEntryPage.test.tsx`'s DOM-vs-
 * payload identity tests) -- a moderate A like 3025.44 must keep
 * rendering as exactly "3025.44", never rounded to "3030". Only the
 * OUTSIDE-the-plain-range case reaches `scientificText`, matching how the
 * k(T) column already formats an extreme value.
 */
export function formatArrheniusValue(value: number): string {
    const magnitude = Math.abs(value)
    if (magnitude !== 0 && (magnitude >= PLAIN_MAGNITUDE_MAX || magnitude < PLAIN_MAGNITUDE_MIN)) {
        return scientificText(value)
    }
    return String(value)
}

// ---------------------------------------------------------------------------
// The rows of the rate table on the reaction entry
// ---------------------------------------------------------------------------

/** One rate record as the table's columns, filters and groups read it. */
export type KineticsRow = {
    ref: string
    record: ReactionKineticsRecord
    review: string
    method: MethodSummary
    /** The fitted temperature range [min, max] in K; null when the record states none. */
    coverage: [number, number] | null
    aUnits: string | null
    pressure: { context: string | null; bar: number | null }
    /** `ts` for a rate through a transition state, else the code of the barrierless method. */
    treatment: string
    /** Equal for two records with the same values, review status and method; the table collapses records that share it. */
    identity: string
}

/** A and its text as the card printed it; null when the record states no A. */
export function aCellText(record: Pick<ReactionKineticsRecord, "parameters">): string | null {
    const value = record.parameters.A
    return value == null ? null : formatArrheniusValue(value)
}

/** Why a record has no single A, n and Ea, in a word or two; null for a record with one set of them. */
export function rateAbsence(record: Pick<ReactionKineticsRecord, "multi_arrhenius" | "plog_entries" | "chebyshev" | "falloff" | "parameters">): string | null {
    if (record.multi_arrhenius && record.multi_arrhenius.length > 0) return `${record.multi_arrhenius.length} ${record.multi_arrhenius.length === 1 ? "term" : "terms"}`
    if (record.plog_entries && record.plog_entries.length > 0) return `PLOG, ${record.plog_entries.length} ${record.plog_entries.length === 1 ? "pressure" : "pressures"}`
    if (record.chebyshev) return "Chebyshev"
    if (record.falloff) return "Falloff"
    return null
}

/** The unit of A every record with an A shares; null when two differ, or when no record has an A. */
export function sharedAUnits(rows: readonly Pick<KineticsRow, "aUnits" | "record">[]): string | null {
    const units = new Set(rows.filter((row) => row.record.parameters.A != null).map((row) => row.aUnits ?? ""))
    if (units.size !== 1) return null
    const [only] = units
    return only === "" ? null : only
}

/** What the record says about pressure, in words; a stated pressure in bar. */
export function pressureText(record: Pick<ReactionKineticsRecord, "pressure_context" | "pressure_bar">): string {
    const bar = record.pressure_bar == null ? null : formatQuantity("thermo_reference_pressure_bar", record.pressure_bar)
    const context = record.pressure_context
    if (context === "apparent_at_pressure" && bar) return `${bar.value} bar`
    if (context) return pressureContextWord(context) ?? context.replaceAll("_", " ")
    return bar ? `${bar.value} bar` : "Not stated"
}

export const treatmentToken = (record: Pick<ReactionKineticsRecord, "barrierless">): string => record.barrierless?.method ?? "ts"

export type KineticsRowContext = {
    calculationsByRef: Map<string, ReactionFullCalculationEvidence>
    dependencyEdgesByChildRef: Map<string, DependencyEdgeInfo>
}

/** Every field a reader can see or tell two rate records apart by; two records equal in all of them are the same record shown twice. */
function recordFingerprint(record: ReactionKineticsRecord): string {
    return JSON.stringify([
        record.model_kind, record.scientific_origin, record.parameters, record.uncertainty, record.multi_arrhenius ?? null, record.plog_entries ?? null,
        record.chebyshev ?? null, record.falloff ?? null, record.is_third_body, record.tunneling_model ?? null, record.pressure_context ?? null,
        record.pressure_bar ?? null, record.temperature_coverage ? [record.temperature_coverage.record_min_k ?? null, record.temperature_coverage.record_max_k ?? null] : null,
        record.direction ?? null, record.reversible ?? null, record.reaction_path_degeneracy ?? null, record.barrierless ?? null,
    ])
}

export function kineticsRows(records: readonly ReactionKineticsRecord[], context: KineticsRowContext): KineticsRow[] {
    return records.map((record) => {
        const { levels, energyFallbackNote } = resolveKineticsLevels(record, context.calculationsByRef, context.dependencyEdgesByChildRef)
        const method = kineticsMethod(record, levels, context.calculationsByRef, context.dependencyEdgesByChildRef, energyFallbackNote !== null)
        const min = record.temperature_coverage?.record_min_k
        const max = record.temperature_coverage?.record_max_k
        return {
            ref: record.kinetics_ref,
            record,
            review: record.review.status,
            method,
            coverage: min != null && max != null ? [min, max] : null,
            aUnits: record.parameters.A_units ?? null,
            pressure: { context: record.pressure_context ?? null, bar: record.pressure_bar ?? null },
            treatment: treatmentToken(record),
            identity: JSON.stringify([recordFingerprint(record), record.review.status, methodFingerprint(method)]),
        }
    })
}

/** The unit of a record's A, typeset; empty when it has none. */
export const aUnitsOf = (row: Pick<KineticsRow, "aUnits">): string => aUnitsWord(row.aUnits)
