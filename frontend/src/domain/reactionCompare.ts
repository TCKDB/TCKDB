import type { EnergyProfileRecord } from "../api/reactionEnergyProfileApi"
import type { RecordLicense } from "../api/licenseSchema"
import type { ReactionKineticsEntry } from "../api/reactionKineticsApi"
import { lotLabel, type LevelOfTheory } from "../api/scientificSchemas"
import { programText } from "./energyProfile"
import { aUnitsWord, degeneracyWord, modelKindWord, originWord, pressureContextWord, tunnellingWord } from "./kineticsWords"
import { rateTreatmentText } from "./rateTreatment"
import { rateOrientationKey, rateOrientationText, reversibleWord } from "./rateOrientation"
import { kineticsAt, kineticsRows, pressureText } from "./kineticsTable"
import { arrheniusUnitConversionFactor } from "./arrheniusUnits"
import type { CompareSubject } from "./compareModel"
import { deposited, evaluated, formatQuantity, type QuantitySpecKey } from "./quantityFormat"
import {
    differenceInRow, flagged, formatRatio, methodRows, NOT_RECORDED, statusRows, textRow,
    type CompareCell, type CompareRow, type Difference, type Guard, type ProvenanceRow,
} from "./speciesCompare"
/** Reaction entries whose energy profile is read; the rest are named as not read. */
export const MAX_PROFILE_ENTRIES = 6
/** Temperatures k is offered at, each only where two or more records have it inside their own fitted range. */
export const K_TEMPERATURES = [300, 500, 1000, 1500, 2000] as const

export const OUTSIDE_FIT = "Outside this fit's range"
export const NO_RANGE = "Fitted range not recorded"
export const NOT_COMPUTED = "Not computed for this model kind"
export const NEEDS_PRESSURE = "Needs a pressure"
export const NO_UNITS = "Units not recorded"
export const PER_TERM = "Per term, see the record"
export const PER_PRESSURE = "Per pressure, see the record"

type Record_ = ReactionKineticsEntry["record"]
/** `rate` identifies what the record's rate consumes and produces, by species and by species entry; null when it states no direction. */
export type KineticsColumn = { key: string; ref: string; entryRef: string; record: Record_; rate: { species: string; entries: string } | null }

/**
 * Records that are rates of one direction and share an energy level of theory and a program with its version. A part
 * the record does not state is its own "Not recorded"; the level may be the one the depositor declared, which
 * `levelDeclared` says. Records that state no direction form a group of their own (`rateKey` null).
 */
export type KineticsGroup = {
    key: string
    /** The level and program part of `key`: groups that differ only in direction share it. */
    levelKey: string
    rateKey: string | null
    level: LevelOfTheory | null
    levelDeclared: boolean
    program: { name: string; version: string | null; text: string } | null
    columns: KineticsColumn[]
    entryRefs: string[]
}

/** A rate record as a column of the comparison: its own page, status, licence and method are what the shell names it by. */
export type KineticsCompareColumn = KineticsColumn & CompareSubject

/** The rate records as columns with the words the compare shell needs. Level names are the catalogue's spelling, never the stored string. */
export function kineticsCompareColumns(records: readonly ReactionKineticsEntry[], speciesOf: ReadonlyMap<string, string> = new Map()): KineticsCompareColumn[] {
    const columns = kineticsColumns(records, speciesOf)
    const rows = kineticsRows(columns.map((column) => column.record), { calculationsByRef: new Map(), dependencyEdgesByChildRef: new Map() })
    return columns.map((column, index) => ({
        ...column,
        method: rows[index].method,
        review: column.record.review.status,
        license: (column.record as { license?: RecordLicense | null }).license ?? null,
        to: `/reaction-entries/${column.entryRef}#kinetics-${column.ref}`,
    }))
}

/** `speciesOf` maps a species entry ref to its species; an entry it does not hold stands for itself. */
export function kineticsColumns(records: readonly ReactionKineticsEntry[], speciesOf: ReadonlyMap<string, string> = new Map()): KineticsColumn[] {
    return records.map(({ entryRef, record }) => {
        const entries = rateOrientationKey(record.rate_orientation)
        const species = rateOrientationKey(record.rate_orientation, (ref) => speciesOf.get(ref) ?? ref)
        return { key: `kinetics-${record.kinetics_ref}`, ref: record.kinetics_ref, entryRef, record, rate: entries && species ? { species, entries } : null }
    })
}

const levelKey = (level: LevelOfTheory | null) => (level ? (level.level_of_theory_ref ?? lotLabel(level)) : "")

/** Groups in the order their first record appears; records keep the archive's order inside a group. */
export function groupKinetics(columns: readonly KineticsColumn[]): KineticsGroup[] {
    const groups = new Map<string, KineticsGroup>()
    for (const column of columns) {
        const energy = column.record.levels?.energy ?? null
        const level = energy ?? column.record.levels?.declared_energy ?? null
        const levelDeclared = energy === null && level !== null
        const software = column.record.provenance.primary_software ?? null
        const rateKey = column.rate?.species ?? null
        const ofLevel = `${levelKey(level)}|${levelDeclared ? "declared" : "derived"}|${software?.software ?? ""}|${software?.version ?? ""}`
        const key = `${ofLevel}|${rateKey ?? "direction not stated"}`
        const group = groups.get(key) ?? {
            key,
            levelKey: ofLevel,
            rateKey,
            level,
            levelDeclared,
            program: software ? { name: software.software, version: software.version ?? null, text: programText({ program: software.software, version: software.version }) } : null,
            columns: [],
            entryRefs: [],
        }
        group.columns.push(column)
        if (!group.entryRefs.includes(column.entryRef)) group.entryRefs.push(column.entryRef)
        groups.set(key, group)
    }
    return [...groups.values()]
}

/** The groups merged by level and program, whatever the direction of their rates: one per energy profile to draw. */
export function levelGroups(groups: readonly KineticsGroup[]): KineticsGroup[] {
    const merged = new Map<string, KineticsGroup>()
    for (const group of groups) {
        const held = merged.get(group.levelKey)
        if (!held) {
            merged.set(group.levelKey, { ...group, key: group.levelKey, columns: [...group.columns], entryRefs: [...group.entryRefs] })
            continue
        }
        held.columns.push(...group.columns)
        for (const ref of group.entryRefs) if (!held.entryRefs.includes(ref)) held.entryRefs.push(ref)
    }
    return [...merged.values()]
}

/** True when the group's program is the primary source calculation's, not the energy calculation's. */
export const programFromSource = (group: KineticsGroup): boolean => !group.columns.every((column) => column.record.provenance.ts_sp_calculation_ref)

const sameLevel = (a: LevelOfTheory, b: LevelOfTheory) => (a.level_of_theory_ref && b.level_of_theory_ref ? a.level_of_theory_ref === b.level_of_theory_ref : lotLabel(a) === lotLabel(b))

const atGroupLevel = ({ level, program }: KineticsGroup, at: LevelOfTheory, versions: readonly (string | null)[], programName: string): boolean =>
    Boolean(level && program) && sameLevel(at, level as LevelOfTheory) && programName === program?.name && versions.includes(program?.version as string | null)

/** True when a profile is at the group's level itself, not only listed there as giving the same energies as the profile it carries. */
export const profileAtGroupLevel = (group: KineticsGroup, profile: EnergyProfileRecord): boolean =>
    atGroupLevel(group, profile.level_of_theory, profile.versions, profile.program)

/**
 * The profiles of a group: same level (by ref when both have one), same program and a version the group's own program states; never another's.
 * A profile that lists the group's level under `same_energies_from` also matches: it gives the same energies as the profile at that level.
 */
export function profilesOfGroup(group: KineticsGroup, profiles: readonly EnergyProfileRecord[]): EnergyProfileRecord[] {
    if (!group.level || !group.program) return []
    return profiles.filter((profile) =>
        profileAtGroupLevel(group, profile) || profile.same_energies_from.some((same) => atGroupLevel(group, same.level_of_theory, same.versions, profile.program)),
    )
}

const absent = (words: string = NOT_RECORDED): CompareCell => ({ kind: "absent", words })

function wordCell(label: string, code: string | null | undefined, word: (code: string) => string | null, missing: string = NOT_RECORDED): CompareCell {
    if (!code) return absent(missing)
    const text = word(code)
    return { kind: "value", value: text ? { label, kind: "text", value: text, unit: null } : { label, kind: "code", value: code, unit: null } }
}

function withFull(label: string, quantity: ReturnType<typeof formatQuantity>, value: number): CompareCell {
    if (!quantity) return absent()
    const shown = Number(quantity.exponent ? `${quantity.value}e${quantity.exponent.replace("−", "-")}` : quantity.value)
    return {
        kind: "value",
        value: { label, kind: "number", value: quantity.value.replace("-", "−"), unit: quantity.unit, exponent: quantity.exponent, raw: value, ...(shown !== value && { full: String(value) }) },
    }
}

/** A number through its `QUANTITY_SPECS` entry; the stored value rides along when the shown one is shorter. */
function numberCell(label: string, spec: QuantitySpecKey, value: number | null | undefined, unit?: string | null): CompareCell {
    return value == null ? absent() : withFull(label, formatQuantity(spec, value, unit), value)
}

/** A computed k at 6 significant figures; the served value rides along when the shown one is shorter. */
function evaluatedCell(label: string, value: number, unit: string | null): CompareCell {
    const quantity = evaluated(value, unit)
    if (!quantity) return absent()
    return { kind: "value", value: { label, kind: "number", value: quantity.value, unit: quantity.unit, exponent: quantity.exponent, raw: value, ...(quantity.full !== undefined && { full: quantity.full }) } }
}

type Form = "simple" | "multi" | "pressure" | "other"

function formOf(record: Record_): Form {
    if (record.model_kind === "arrhenius" || record.model_kind === "modified_arrhenius") return "simple"
    if (record.model_kind === "multi_arrhenius") return "multi"
    return Object.hasOwn({ plog: 1, chebyshev: 1, troe: 1, lindemann: 1, sri: 1 }, record.model_kind) || record.is_third_body ? "pressure" : "other"
}

/** The words for a parameter a record does not state as one number: per term or per pressure, by its model kind. */
function parameterGap(record: Record_): string {
    const form = formOf(record)
    return form === "multi" ? PER_TERM : form === "pressure" ? PER_PRESSURE : NOT_RECORDED
}

function parameterCell(label: string, spec: QuantitySpecKey, record: Record_, value: number | null | undefined, unit?: string | null): CompareCell {
    return value == null ? absent(parameterGap(record)) : numberCell(label, spec, value, unit)
}

const aUnits = (column: KineticsColumn) => column.record.parameters.A_units ?? column.record.multi_arrhenius?.[0]?.A_units ?? null

function range(column: KineticsColumn): [number, number] | null {
    const { record_min_k: low, record_max_k: high } = column.record.temperature_coverage ?? {}
    return low != null && high != null ? [low, high] : null
}

function kCell(column: KineticsColumn, temperature: number, label: string): CompareCell {
    const bounds = range(column)
    if (!bounds) return absent(NO_RANGE)
    if (temperature < bounds[0] || temperature > bounds[1]) return absent(OUTSIDE_FIT)
    const k = kineticsAt(column.record, temperature)
    if (k === null) return absent(formOf(column.record) === "pressure" ? NEEDS_PRESSURE : NOT_COMPUTED)
    const units = aUnits(column)
    if (!units) return absent(NO_UNITS)
    const cell = evaluatedCell(label, k, aUnitsWord(units))
    const degeneracy = column.record.reaction_path_degeneracy
    if (cell.kind === "value" && degeneracy) {
        const g = deposited(degeneracy.value)?.value ?? degeneracy.value
        if (degeneracy.convention === "not_applied") return { ...cell, note: `k excludes reaction-path degeneracy g = ${g}` }
        if (degeneracy.convention !== "already_applied") return { ...cell, note: `whether k includes reaction-path degeneracy g = ${g} is not stated` }
    }
    return cell
}

function kRows(columns: readonly KineticsColumn[]): CompareRow[] {
    return K_TEMPERATURES
        .filter((temperature) => columns.filter((column) => { const bounds = range(column); return bounds && temperature >= bounds[0] && temperature <= bounds[1] && kineticsAt(column.record, temperature) !== null }).length >= 2)
        .map((temperature) => {
            const label = `Rate coefficient k at ${temperature} K, from the record's own parameters`
            return { key: `k-${temperature}`, label, unit: null, compare: "continuous", cells: columns.map((column) => kCell(column, temperature, label)) }
        })
}

function plainNumber(label: string, value: number | null | undefined): CompareCell {
    return value == null ? absent() : withFull(label, deposited(value), value)
}

/**
 * One row per quantity, one cell per record, in the order the records are given. Settings (origin, what the rate
 * consumes and produces, model kind, pressure, degeneracy, tunnelling, reference temperature) are the `exact` rows; the
 * numbers carry their stored value. No comparison is formed here: that is `kineticsComparisons`, against a record the
 * reader chose.
 */
export function reactionRows(columns: readonly KineticsColumn[], speciesLabels: ReadonlyMap<string, string> = new Map()): CompareRow[] {
    const speciesLabel = (ref: string) => speciesLabels.get(ref) ?? ref
    const rateCell = (column: KineticsColumn): CompareCell => {
        const text = rateOrientationText(column.record, speciesLabel)
        return text ? { kind: "value", value: { label: "Rate of", kind: "text", value: text, unit: null } } : absent("Direction not stated")
    }
    const reversibleCell = (column: KineticsColumn): CompareCell => (column.record.reversible == null
        ? absent("Not stated")
        : { kind: "value", value: { label: "Reversible", kind: "text", value: reversibleWord(column.record.reversible), unit: null } })
    const cells = (make: (column: KineticsColumn) => CompareCell) => columns.map(make)
    const hasT0 = columns.some((column) => column.record.parameters.T0_k != null && column.record.parameters.T0_k !== 1)
    // Shown only when a record has no saddle point: a table of ordinary rates has no row of cells that all say nothing.
    const hasTreatment = columns.some((column) => column.record.barrierless)
    const treatmentCell = (column: KineticsColumn): CompareCell => {
        const text = rateTreatmentText(column.record)
        return text ? { kind: "value", value: { label: "Rate treatment", kind: "text", value: text.summary, unit: null } } : absent("No barrierless treatment stated")
    }
    const rangeCell = (column: KineticsColumn): CompareCell => {
        const bounds = range(column)
        if (!bounds) return absent(NO_RANGE)
        const low = formatQuantity("thermo_temperature_k", bounds[0])
        const high = formatQuantity("thermo_temperature_k", bounds[1])
        return low && high ? { kind: "value", value: { label: "Fitted temperature range", kind: "number", value: `${low.value}–${high.value}`, unit: "K" } } : absent(NO_RANGE)
    }
    const rows: CompareRow[] = [
        { key: "origin", label: "Origin", unit: null, compare: "exact", cells: cells((c) => wordCell("Origin", c.record.scientific_origin, originWord)) },
        { key: "rate-of", label: "Rate of", unit: null, compare: "exact", cells: cells(rateCell) },
        { key: "reversible", label: "Reversible", unit: null, compare: "exact", cells: cells(reversibleCell) },
        { key: "model", label: "Model kind", unit: null, compare: "exact", cells: cells((c) => wordCell("Model kind", c.record.model_kind, modelKindWord)) },
        ...(hasTreatment ? [{ key: "rate-treatment", label: "Rate treatment", unit: null, compare: "exact" as const, wrap: true, cells: cells(treatmentCell) }] : []),
        { key: "pressure-context", label: "Pressure context", unit: null, compare: "exact", cells: cells((c) => wordCell("Pressure context", c.record.pressure_context, pressureContextWord, "Not stated")) },
        { key: "pressure", label: "Pressure", unit: "bar", compare: "exact", cells: cells((c) => (c.record.pressure_bar == null ? absent("Not stated") : numberCell("Pressure", "thermo_reference_pressure_bar", c.record.pressure_bar))) },
        { key: "degeneracy", label: "Reaction-path degeneracy g", unit: null, compare: "exact", cells: cells((c) => (c.record.reaction_path_degeneracy ? plainNumber("g", c.record.reaction_path_degeneracy.value) : absent("Not stated"))) },
        { key: "degeneracy-in-k", label: "Degeneracy and the reported k", unit: null, compare: "exact", cells: cells((c) => wordCell("Degeneracy and the reported k", c.record.reaction_path_degeneracy?.convention, degeneracyWord, "Not stated")) },
        { key: "a", label: "Pre-exponential factor A, unit as deposited", unit: null, compare: "continuous", cells: cells((c) => parameterCell("A", "kinetics_a", c.record, c.record.parameters.A, aUnitsWord(aUnits(c)) || null)) },
        { key: "n", label: "Temperature exponent n", unit: null, compare: "continuous", cells: cells((c) => parameterCell("n", "kinetics_n", c.record, c.record.parameters.n)) },
        ...(hasT0 ? [{ key: "t0", label: "Reference temperature T0", unit: "K", compare: "exact" as const, cells: cells((c) => numberCell("T0", "thermo_temperature_k", c.record.parameters.T0_k)) }] : []),
        { key: "ea", label: "Activation energy Ea", unit: "kJ/mol", compare: "continuous", cells: cells((c) => parameterCell("Ea", "kinetics_ea_kj_mol", c.record, c.record.parameters.Ea_kj_mol)) },
        { key: "range", label: "Fitted temperature range", unit: "K", compare: "continuous", cells: cells(rangeCell) },
        { key: "tunnelling", label: "Tunnelling model", unit: null, compare: "exact", cells: cells((c) => wordCell("Tunnelling model", c.record.tunneling_model, tunnellingWord)) },
        ...kRows(columns),
    ]
    // A quantity no selected record states is left out, as on the species page; one some record states stays, with the others' words.
    return rows.filter((row) => !(OFTEN_UNSTATED.has(row.key) && row.cells.every((cell) => cell.kind === "absent")))
}

/** Rows that are left out when every selected record leaves them unstated. */
const OFTEN_UNSTATED: ReadonlySet<string> = new Set(["reversible", "pressure-context", "pressure", "degeneracy", "degeneracy-in-k"])


// ---------------------------------------------------------------------------
// Against a reference the reader chose
// ---------------------------------------------------------------------------

/** What a rate record's direction is, in words, or "not stated". */
function directionText(column: KineticsColumn, label: (ref: string) => string): string {
    return rateOrientationText(column.record, label) ?? "not stated"
}

/**
 * Why no ratio or difference is formed between a record and the reference, or null when they can be set against each
 * other. Checked in a fixed order and the first that fails is the one reason given: the direction of the rate (stated in
 * both, the same way round, between the same species entries), then the pressure it is for, then the unit of A (the
 * same order of unit, so that one converts to the other), then the reference temperature T0.
 */
export function kineticsGuard(reference: KineticsColumn, other: KineticsColumn, speciesLabels: ReadonlyMap<string, string> = new Map()): Guard | null {
    const label = (ref: string) => speciesLabels.get(ref) ?? ref
    if (!reference.rate || !other.rate) {
        return { name: "direction", reference: directionText(reference, label), other: directionText(other, label), because: "the direction must be stated in both records" }
    }
    if (reference.rate.species !== other.rate.species) {
        return { name: "direction", reference: directionText(reference, label), other: directionText(other, label), because: "rates of opposite directions" }
    }
    if (reference.rate.entries !== other.rate.entries) {
        return { name: "species entries", reference: "the same molecules", other: "the same molecules, other versions", because: "rates between different versions of the same molecules" }
    }
    const [a, b] = [reference.record, other.record]
    if ((a.pressure_context ?? null) !== (b.pressure_context ?? null) || (a.pressure_bar ?? null) !== (b.pressure_bar ?? null)) {
        return { name: "pressure", reference: pressureText(a), other: pressureText(b) }
    }
    // Only a record with no single A (a PLOG, Chebyshev or falloff rate) is spared the check: its cells say so and no
    // ratio is formed. A simple third-body rate has a real A, in a unit one order higher, so it is checked like any other.
    const singleA = (record: Record_) => typeof record.parameters.A === "number"
    if (singleA(a) && singleA(b) && aUnits(reference) !== aUnits(other) && (aUnits(reference) === null || aUnits(other) === null || arrheniusUnitConversionFactor(aUnits(other) as string, aUnits(reference) as string) === null)) {
        const word = (column: KineticsColumn) => aUnitsWord(aUnits(column)) || "not recorded"
        return { name: "unit of A", reference: word(reference), other: word(other), because: "the units of A are not of the same order" }
    }
    if ((a.parameters.T0_k ?? 1) !== (b.parameters.T0_k ?? 1)) {
        const kelvin = (record: Record_) => `${record.parameters.T0_k ?? 1} K`
        return { name: "reference temperature T0", reference: kelvin(a), other: kelvin(b) }
    }
    return null
}

/**
 * The factor that turns a value in `other`'s unit of A into `reference`'s unit: 1 when the units are the same or unstated
 * (the guards have ruled out an unstated unit that could differ), null when no conversion exists, so no ratio is formed.
 */
function unitFactor(reference: KineticsColumn, other: KineticsColumn): number | null {
    const [from, to] = [aUnits(other), aUnits(reference)]
    return from && to && from !== to ? arrheniusUnitConversionFactor(from, to) : 1
}

const RATIO_ROWS = (key: string) => key === "a" || key.startsWith("k-")
const DIFFERENCE_ROWS: ReadonlySet<string> = new Set(["n", "ea"])

const rawOf = (cell: CompareCell): number | null => (cell.kind === "value" && cell.value.kind === "number" && typeof cell.value.raw === "number" && Number.isFinite(cell.value.raw) ? cell.value.raw : null)

/**
 * For every row and every column, how the column's stored number sets against the reference's: a ratio for A and for k
 * (the other's value taken into the reference's unit of A first), a signed difference for n and for Ea; null for the
 * reference itself, for a column the guards rule out, for a cell either side leaves empty and for every row that is a
 * setting. It reads the stored numbers, never the rounded text. No reference gives nothing anywhere.
 */
export function kineticsComparisons(rows: readonly CompareRow[], columns: readonly KineticsColumn[], referenceIndex: number | null, guards: readonly (Guard | null)[]): (Difference | null)[][] {
    return rows.map((row) => row.cells.map((cell, index) => {
        if (referenceIndex === null || index === referenceIndex || guards[index]) return null
        const [base, own] = [rawOf(row.cells[referenceIndex]), rawOf(cell)]
        if (base === null || own === null) return null
        if (RATIO_ROWS(row.key)) {
            if (base === 0) return null
            const factor = unitFactor(columns[referenceIndex], columns[index])
            if (factor === null) return null
            const ratio = (own * factor) / base
            return Number.isFinite(ratio) && ratio > 0 ? formatRatio(ratio) : null
        }
        return DIFFERENCE_ROWS.has(row.key) ? differenceInRow(row, own - base) : null
    }))
}

/** When the record was deposited, as the archive stated it; null when it states none. */
function createdAt(record: Record_): string | null {
    const created = (record as { created_at?: unknown }).created_at
    return typeof created === "string" ? created : null
}

const words = (text: string | null | undefined) => (text ? text.replaceAll("_", " ") : null)

/**
 * The rows that say why two rates differ: each stage's level in the catalogue's spelling and the program that ran it,
 * the fitting program and the workflow tool, then what the rate is of, its model kind, pressure, tunnelling,
 * degeneracy, fitted range and origin, its review status, licence and deposit date. A row is flagged when its words are
 * not the same in every record.
 */
export function kineticsProvenanceRows(columns: readonly KineticsCompareColumn[], speciesLabels: ReadonlyMap<string, string> = new Map()): ProvenanceRow[] {
    if (columns.length === 0) return []
    const label = (ref: string) => speciesLabels.get(ref) ?? ref
    const named = (title: string, key: string, read: (column: KineticsColumn) => string | null, none = "not stated") => textRow(title, key, columns.map(read), none)
    const degeneracy = (column: KineticsColumn) => {
        const value = column.record.reaction_path_degeneracy
        return value ? `g = ${deposited(value.value)?.value ?? value.value}, ${words(degeneracyWord(value.convention)) ?? value.convention}` : null
    }
    const fitted = (column: KineticsColumn) => {
        const bounds = range(column)
        return bounds ? `${bounds[0]}–${bounds[1]} K` : null
    }
    return flagged([
        ...methodRows(columns.map((column) => column.method)),
        named("Program of the source calculation", "source-program", (column) => {
            const software = column.record.provenance.primary_software
            return software ? programText({ program: software.software, version: software.version }) : null
        }, "program not on this record"),
        named("Rate of", "rate-of", (column) => rateOrientationText(column.record, label), "direction not stated"),
        named("Model kind", "model", (column) => modelKindWord(column.record.model_kind) ?? words(column.record.model_kind)),
        named("Pressure context", "pressure-context", (column) => (column.record.pressure_context || column.record.pressure_bar != null ? pressureText(column.record) : null)),
        named("Tunnelling model", "tunnelling", (column) => (column.record.tunneling_model ? (tunnellingWord(column.record.tunneling_model) ?? words(column.record.tunneling_model)) : null)),
        named("Degeneracy", "degeneracy", degeneracy),
        named("Fitted temperature range", "range", fitted, NO_RANGE.toLowerCase()),
        named("Origin", "origin", (column) => originWord(column.record.scientific_origin) ?? words(column.record.scientific_origin)),
        ...statusRows(columns.map((column) => ({ review: column.review, license: column.license, depositedAt: createdAt(column.record) }))),
    ])
}
