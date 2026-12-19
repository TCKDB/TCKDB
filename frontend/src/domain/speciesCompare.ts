import type { ThermoRecord } from "../api/thermoApi"
import type { SpeciesValues } from "../api/speciesValuesApi"
import { statmechRow, thermoRow, type NumberRow, type NumberValue } from "./entryNumbers"
import { MAX_SELECTED } from "./compareState"
import { levelLine } from "./levelLabel"
import { licenceWords } from "./licenceWords"
import { levelOfTheoryPath } from "./methodsLinks"
import { depositedAs, displayLevel, fullProgram, inlineForSummaries, type MethodSummary } from "./methodSummary"
import { formatQuantity } from "./quantityFormat"
import { reviewWord } from "./reviewWords"

/** A cell is a recorded value, or the words saying why there is none. Nothing is ever filled in from another record. */
export type CompareCell = { kind: "value"; value: NumberValue; /** A line under the value, for what it does not include. */ note?: string } | { kind: "absent"; words: string }

/** An `exact` row is a setting that is either the same or not; a `continuous` row is a measured or computed number, never marked. */
export type CompareRow = {
    key: string
    label: string
    unit: string | null
    compare: "exact" | "continuous"
    /** Cells hold a sentence, so they wrap instead of keeping one line. */
    wrap?: boolean
    cells: CompareCell[]
    /** Per group, the difference its own two records give for this row; used only where a group closes with a difference column. */
    deltas?: (CompareCell | null)[]
}

/** One record of the molecule as a column: its own row of values, and the record behind it for heat capacity. */
export type CompareColumn = {
    key: string
    kind: "thermo" | "statmech"
    ref: string
    entryRef: string | null
    row: NumberRow
    thermo: ThermoRecord | null
    /** When the record was deposited, as the archive stated it; null or absent when it states none. */
    depositedAt?: string | null
}

export const NOT_RECORDED = "Not recorded"
export const OUTSIDE_RANGE = "Outside its range"

/** Rows whose value is a sentence; their cells wrap instead of keeping one line. */
const SENTENCE_LABELS: ReadonlySet<string> = new Set(["Treatment", "Rigid-rotor kind"])

const EXACT_LABELS: ReadonlySet<string> = new Set([
    "Treatment", "Rigid-rotor kind", "Point group", "External symmetry number", "Optical isomers", "Linear molecule",
    "Projected frequencies used", "Frequency scale factor", "Phase", "Reference pressure",
])

/** The thermo rows shown, in order. Other thermo values are on the record's own page. */
const THERMO_LABELS = [
    "Enthalpy of formation, 298 K", "Enthalpy, 298 K", "Entropy, 298 K", "Enthalpy of formation, 0 K",
    "Temperature range covered", "Phase", "Reference pressure",
]

export function compareColumns(values: SpeciesValues): { thermo: CompareColumn[]; statmech: CompareColumn[] } {
    return {
        thermo: values.thermo.records.map(({ entryRef, record }) => {
            const row = thermoRow(record)
            const created = (record as { created_at?: unknown }).created_at
            return { key: `thermo-${row.ref}`, kind: "thermo" as const, ref: row.ref, entryRef, row, thermo: record, depositedAt: typeof created === "string" ? created : null }
        }),
        statmech: values.statmech.records.map(({ entryRef, record }) => {
            const row = statmechRow(record)
            return { key: `statmech-${row.ref}`, kind: "statmech" as const, ref: row.ref, entryRef, row, thermo: null, depositedAt: record.statmech.created_at ?? null }
        }),
    }
}

function valueCell(value: NumberValue | undefined): CompareCell {
    if (!value) return { kind: "absent", words: NOT_RECORDED }
    if (value.value === null) return { kind: "absent", words: value.absent ?? NOT_RECORDED }
    return { kind: "value", value }
}

/** One row per label some column records, in the order of `labels` first, then first seen. */
export function valueRows(columns: readonly CompareColumn[], labels: readonly string[] = []): CompareRow[] {
    const order = [...labels]
    for (const column of columns) for (const value of column.row.values) if (!order.includes(value.label)) order.push(value.label)
    return order
        .filter((label) => columns.some((column) => column.row.values.some((value) => value.label === label && value.value !== null)))
        .map((label) => {
            const cells = columns.map((column) => valueCell(column.row.values.find((value) => value.label === label)))
            const unit = cells.flatMap((cell) => (cell.kind === "value" && cell.value.unit ? [cell.value.unit] : []))[0] ?? null
            return { key: label, label, unit, compare: EXACT_LABELS.has(label) ? "exact" : "continuous", ...(SENTENCE_LABELS.has(label) && { wrap: true }), cells }
        })
}

export function thermoValueRows(columns: readonly CompareColumn[]): CompareRow[] {
    return valueRows(columns, THERMO_LABELS).filter((row) => THERMO_LABELS.includes(row.label))
}

/** The temperatures a record's own range covers: its stated coverage, else the span of its points. */
function rangeOf(record: ThermoRecord): [number, number] | null {
    const coverage = record.temperature_coverage
    if (coverage?.record_min_k != null && coverage?.record_max_k != null) return [coverage.record_min_k, coverage.record_max_k]
    const temperatures = (record.points ?? []).map((point) => point.temperature_k)
    return temperatures.length > 0 ? [Math.min(...temperatures), Math.max(...temperatures)] : null
}

/** The record's deposited heat capacity points that lie inside its own stated range. */
function pointsInRange(record: ThermoRecord | null): { temperature_k: number; cp_j_mol_k: number }[] {
    if (!record) return []
    const range = rangeOf(record)
    return (record.points ?? []).flatMap((point) => (point.cp_j_mol_k != null && range && point.temperature_k >= range[0] && point.temperature_k <= range[1]
        ? [{ temperature_k: point.temperature_k, cp_j_mol_k: point.cp_j_mol_k }]
        : []))
}

/**
 * Heat capacity at each temperature at which two or more records have a deposited point inside their own range. A record
 * with no such point there says "Outside its range" when the temperature lies beyond its own range and "Not recorded"
 * otherwise; no value is interpolated, fitted or taken from another record.
 */
export function cpRows(columns: readonly CompareColumn[]): CompareRow[] {
    const counts = new Map<number, number>()
    for (const column of columns) {
        for (const temperature of new Set(pointsInRange(column.thermo).map((point) => point.temperature_k))) counts.set(temperature, (counts.get(temperature) ?? 0) + 1)
    }
    return [...counts]
        .filter(([, count]) => count >= 2)
        .map(([temperature]) => temperature)
        .sort((a, b) => a - b)
        .map((temperature) => {
            const label = `Heat capacity at ${formatQuantity("thermo_temperature_k", temperature)?.value} K`
            const cells = columns.map((column): CompareCell => {
                const point = pointsInRange(column.thermo).find((candidate) => candidate.temperature_k === temperature)
                const quantity = formatQuantity("thermo_cp_j_mol_k", point?.cp_j_mol_k)
                if (quantity) return { kind: "value", value: { label, kind: "number", value: quantity.value.replace("-", "−"), unit: quantity.unit, raw: point?.cp_j_mol_k ?? null, exponent: quantity.exponent, full: quantity.full } }
                const range = column.thermo ? rangeOf(column.thermo) : null
                return { kind: "absent", words: range && (temperature < range[0] || temperature > range[1]) ? OUTSIDE_RANGE : NOT_RECORDED }
            })
            return { key: `cp-${temperature}`, label, unit: "J/mol·K", compare: "continuous", cells }
        })
}

function cellText(cell: CompareCell): string | null {
    return cell.kind === "value" ? (cell.value.full ?? `${cell.value.value}|${cell.value.exponent ?? ""}`) : null
}

/**
 * Whether a setting is not the same in every record of some version group. `spans` are the group sizes in column order.
 * Only an `exact` row can differ; a group with fewer than two recorded cells says nothing. This is not a verdict.
 */
export function rowDiffers(row: CompareRow, spans: readonly number[]): boolean {
    if (row.compare !== "exact") return false
    let start = 0
    for (const span of spans) {
        const texts = row.cells.slice(start, start + span).map(cellText).filter((text) => text !== null)
        if (texts.length >= 2 && new Set(texts).size > 1) return true
        start += span
    }
    return false
}

/** A row label with a no-break space before the K, so "298 K" never splits across lines. */
export function displayLabel(label: string): string {
    return label.replace(/(?<=\d) K$/, " K")
}

/** The number a cell sorts by, exponent included; null for words and absent cells. */
export function sortNumber(cell: CompareCell): number | null {
    if (cell.kind !== "value" || cell.value.kind !== "number" || cell.value.value === null) return null
    if (cell.value.full !== undefined && Number.isFinite(Number(cell.value.full))) return Number(cell.value.full)
    const mantissa = cell.value.value.replace("−", "-").replace(/\s*±.*$/, "")
    const exponent = (cell.value.exponent ?? "").replace("−", "-")
    const parsed = exponent ? Number(`${mantissa}e${exponent}`) : Number.parseFloat(mantissa)
    return Number.isFinite(parsed) ? parsed : null
}

// ---------------------------------------------------------------------------
// Choosing and aligning records
// ---------------------------------------------------------------------------

/** With no records picked, a list this short is compared whole; a longer one waits for a pick. */
export const IMPLICIT_MAX = 6

/** A selected record with the letter it holds on the page. */
export type LetteredColumn = { letter: string; column: CompareColumn }

export const letterOf = (index: number): string => String.fromCharCode(65 + index)

/**
 * The records to compare, each with its letter. Letters follow the order the reader picked, A first; they say nothing
 * about the records. With `ids` null (the reader has picked nothing yet) and `IMPLICIT_MAX` or fewer records the whole
 * list is compared, letters in the archive's order; an empty list of ids is a reader who emptied the selection.
 * An id no column has is skipped.
 */
export function lettered(columns: readonly CompareColumn[], ids: readonly string[] | null): LetteredColumn[] {
    const picked = ids !== null
        ? ids.flatMap((id) => columns.find((column) => column.ref === id) ?? [])
        : (columns.length <= IMPLICIT_MAX ? [...columns] : [])
    return picked.slice(0, MAX_SELECTED).map((column, index) => ({ letter: letterOf(index), column }))
}

/** The rows of the aligned table for the records selected: thermo values and heat capacity, or the statmech values. */
export function alignedRows(kind: "thermo" | "statmech", columns: readonly CompareColumn[]): CompareRow[] {
    return kind === "thermo" ? [...thermoValueRows(columns), ...cpRows(columns)] : valueRows(columns)
}

/** A row is the same when every selected record states it and the stored values are equal. */
function isIdentical(row: CompareRow): boolean {
    if (row.cells.length < 2) return false
    const texts = row.cells.map(cellText)
    return texts.every((text) => text !== null) && new Set(texts).size === 1
}

/** The rows that are not the same in every selected record, and the rows that are, each in its own order. */
export function foldIdenticalRows(rows: readonly CompareRow[]): { differing: CompareRow[]; same: CompareRow[] } {
    const differing: CompareRow[] = []
    const same: CompareRow[] = []
    for (const row of rows) (isIdentical(row) ? same : differing).push(row)
    return { differing, same }
}

// ---------------------------------------------------------------------------
// Differences against a reference the reader chose
// ---------------------------------------------------------------------------

const NOT_STATED = "not stated"
const ENTHALPY_REFERENCE_WORDS: Readonly<Record<string, string>> = { formation_298k: "formation from the elements, 298 K" }

const phaseText = (record: ThermoRecord | null): string => record?.phase ?? NOT_STATED
const pressureText = (record: ThermoRecord | null): string => (record?.reference_pressure_bar == null ? NOT_STATED : `${record.reference_pressure_bar} bar`)
const enthalpyReferenceText = (record: ThermoRecord | null): string => {
    const kind = record?.enthalpy_reference_kind
    return kind ? (Object.hasOwn(ENTHALPY_REFERENCE_WORDS, kind) ? ENTHALPY_REFERENCE_WORDS[kind] : kind) : NOT_STATED
}

/** Why no difference is formed between two records: what differs, and the value each of the two states. */
export type Guard = { name: string; reference: string; other: string }

/**
 * Why no difference is formed between two records, or null when they can be set against each other. Checked in a fixed
 * order, the first that fails is the one reason given: phase, reference pressure, then the reference every enthalpy
 * carries (formation from the elements or not stated). Statistical mechanics has no such guard.
 */
export function pairGuard(reference: CompareColumn, other: CompareColumn): Guard | null {
    if (reference.kind !== "thermo" || other.kind !== "thermo") return null
    const checks: [string, (record: ThermoRecord | null) => string][] = [
        ["phase", phaseText], ["reference pressure", pressureText], ["enthalpy reference", enthalpyReferenceText],
    ]
    for (const [name, read] of checks) {
        const a = read(reference.thermo)
        const b = read(other.thermo)
        if (a !== b) return { name, reference: a, other: b }
    }
    return null
}

/** For each column, the reason it cannot be set against the reference, or null; the reference itself has none. */
export function guardsFor(columns: readonly CompareColumn[], referenceIndex: number | null): (Guard | null)[] {
    if (referenceIndex === null) return columns.map(() => null)
    return columns.map((column, index) => (index === referenceIndex ? null : pairGuard(columns[referenceIndex], column)))
}

/** A signed difference as printed: the sign (empty for zero), the number and the exponent that follows `× 10`. */
export type Difference = { sign: "+" | "−" | ""; text: string; exponent?: string; /** The unrounded number, for a title. */ full: string }

/** Rows whose number is a span or a count of settings, which has no meaningful difference. */
const NO_DIFFERENCE: ReadonlySet<string> = new Set(["Temperature range covered"])

/** The stored number behind a cell, or null for words, absent cells and rows that are settings or spans. */
function storedNumber(row: CompareRow, cell: CompareCell): number | null {
    if (row.compare !== "continuous" || NO_DIFFERENCE.has(row.label)) return null
    if (cell.kind !== "value" || cell.value.kind !== "number") return null
    return typeof cell.value.raw === "number" && Number.isFinite(cell.value.raw) ? cell.value.raw : null
}

/** Quantities that print the same digits in every row of their unit, so a difference reads alike down the column. */
const UNIT_DECIMALS: Readonly<Record<string, number>> = { "kJ/mol": 2, "J/mol·K": 2 }

/** The digits after the decimal point a row's differences print: fixed for its unit, else the row's own values' digits; and whether any value carries an exponent. */
function rowPrecision(row: CompareRow): { decimals: number; exponent: boolean } {
    let decimals = 0
    let exponent = false
    for (const cell of row.cells) {
        if (cell.kind !== "value" || cell.value.kind !== "number" || cell.value.value === null) continue
        if (cell.value.exponent !== undefined) exponent = true
        const mantissa = cell.value.value.replace(/\s*±.*$/, "")
        decimals = Math.max(decimals, mantissa.split(".")[1]?.length ?? 0)
    }
    if (!exponent && row.unit !== null && Object.hasOwn(UNIT_DECIMALS, row.unit)) decimals = UNIT_DECIMALS[row.unit]
    return { decimals, exponent }
}

function formatDifference(delta: number, precision: { decimals: number; exponent: boolean }): Difference {
    const size = Math.abs(delta)
    let text: string
    let exponent: string | undefined
    if (!precision.exponent) {
        text = size.toFixed(precision.decimals)
    } else if (size === 0) {
        text = "0"
    } else if (size >= 0.01 && size < 1e5) {
        text = String(Number(size.toPrecision(3)))
    } else {
        const [mantissa, power] = size.toExponential(2).split("e")
        text = mantissa
        exponent = power.replace("+", "").replace("-", "−")
    }
    const zero = !/[1-9]/.test(text)
    return { sign: zero ? "" : delta < 0 ? "−" : "+", text, ...(exponent !== undefined && { exponent }), full: String(delta) }
}

/**
 * For every row and every column, the signed difference of the column's stored number from the reference's, in the
 * row's own unit and printed to the digits the row prints; null for the reference, for a cell either side leaves
 * empty, for a column the guards rule out and for a row that is a setting. It reads the stored numbers, never the
 * rounded text. No reference gives no difference anywhere.
 */
export function differences(rows: readonly CompareRow[], referenceIndex: number | null, guards: readonly (Guard | null)[]): (Difference | null)[][] {
    return rows.map((row) => {
        const precision = rowPrecision(row)
        const base = referenceIndex === null ? null : storedNumber(row, row.cells[referenceIndex])
        return row.cells.map((cell, index) => {
            if (referenceIndex === null || index === referenceIndex || base === null || guards[index]) return null
            const own = storedNumber(row, cell)
            return own === null ? null : formatDifference(own - base, precision)
        })
    })
}

// ---------------------------------------------------------------------------
// What differs: provenance
// ---------------------------------------------------------------------------

/** One record's entry in a provenance row: the words, where they link, the spelling the level was deposited under, and whether the record states it at all. */
export type ProvenanceCell = { text: string; to: string | null; depositedAs: string | null; absent: boolean }

export type ProvenanceRow = {
    key: string
    label: string
    cells: ProvenanceCell[]
    /** The words are not the same in every selected record. */
    differs: boolean
}

export const NO_PROGRAM_TEXT = "program not on this record"
const STAGES = ["energy", "geometry", "frequency"] as const

const plain = (text: string): ProvenanceCell => ({ text, to: null, depositedAs: null, absent: false })
const absentCell = (text: string): ProvenanceCell => ({ text, to: null, depositedAs: null, absent: true })

function valueText(column: CompareColumn, id: string): string | null {
    const value = column.row.values.find((candidate) => (candidate.id ?? candidate.label) === id)
    if (!value || value.value === null) return null
    const number = value.exponent ? `${value.value} × 10^${value.exponent}` : value.value
    return value.unit ? `${number} ${value.unit}` : number
}

const capitalised = (word: string) => `${word.charAt(0).toUpperCase()}${word.slice(1)}`

/**
 * The rows that say why two records' numbers differ: each stage's level in the catalogue's spelling (with the
 * qualifiers that tell two levels of this selection apart), the program that ran each stage with its full version
 * (never one program for all three), the program that fitted the record and the workflow tool, then the settings of the
 * kind, the review status, the licence and the deposit date. A row is flagged when its words are not the same in every
 * selected record. Nothing is taken from another record or another stage.
 */
export function provenanceRows(columns: readonly CompareColumn[]): ProvenanceRow[] {
    if (columns.length === 0) return []
    const summaries: MethodSummary[] = columns.map((column) => column.row.method)
    const inline = inlineForSummaries(summaries)
    const cellsOf = (read: (column: CompareColumn) => ProvenanceCell): ProvenanceCell[] => columns.map(read)
    const levelRow = (stage: (typeof STAGES)[number]): ProvenanceRow => ({
        key: `${stage}-level`, label: `${capitalised(stage)} level`, differs: false,
        cells: cellsOf((column) => {
            const item = column.row.method.roles.find((candidate) => candidate.role === stage)
            if (!item) return absentCell("level not on this record")
            const ref = item.level.level_of_theory_ref
            return { text: levelLine(displayLevel(item.level), inline), to: ref ? levelOfTheoryPath(ref) : null, depositedAs: depositedAs(item.level), absent: false }
        }),
    })
    const programRow = (stage: (typeof STAGES)[number]): ProvenanceRow => ({
        key: `${stage}-program`, label: `${capitalised(stage)} program`, differs: false,
        cells: cellsOf((column) => {
            const item = column.row.method.roles.find((candidate) => candidate.role === stage)
            return item?.program ? plain(fullProgram(item.program)) : absentCell(NO_PROGRAM_TEXT)
        }),
    })
    const named = (label: string, key: string, read: (column: CompareColumn) => string | null, none: string): ProvenanceRow => ({
        key, label, differs: false,
        cells: cellsOf((column) => { const text = read(column); return text === null ? absentCell(none) : plain(text) }),
    })
    const rows: ProvenanceRow[] = [
        ...STAGES.map(levelRow),
        ...STAGES.map(programRow),
        named("Fitting program", "fitting", (column) => (column.row.method.fitting ? fullProgram(column.row.method.fitting) : null), "not recorded"),
        named("Workflow tool", "tool", (column) => (column.row.method.tool ? fullProgram(column.row.method.tool) : null), "not recorded"),
    ]
    if (columns[0].kind === "statmech") {
        rows.push(
            named("Frequency scale factor", "fsf", (column) => valueText(column, "fsf"), "not recorded"),
            named("Treatment", "treatment", (column) => valueText(column, "treatment"), "not recorded"),
            named("Rigid-rotor kind", "rotor", (column) => valueText(column, "rotor"), "not recorded"),
            named("External symmetry number", "sym", (column) => valueText(column, "sym"), "not recorded"),
        )
    } else {
        rows.push(
            named("Form of the model", "model", (column) => valueText(column, "model"), "not recorded"),
            named("Temperature range covered", "trange", (column) => valueText(column, "trange"), "not recorded"),
        )
    }
    rows.push(
        named("Review status", "review", (column) => reviewWord(column.row.review), "not recorded"),
        named("Licence", "licence", (column) => (column.row.license ? (licenceWords(column.row.license.identifier)?.label ?? column.row.license.identifier) : null), "not stated"),
        named("Deposit date", "deposited", (column) => (column.depositedAt ? column.depositedAt.slice(0, 10) : null), "not sent by the archive"),
    )
    return rows.map((row) => ({ ...row, differs: new Set(row.cells.map((cell) => `${cell.text}\u0000${cell.depositedAs ?? ""}`)).size > 1 }))
}
