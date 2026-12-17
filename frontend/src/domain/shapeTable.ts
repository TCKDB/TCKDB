import { typeLabel } from "./calculationTypeFormat"
import { words } from "./provenanceFormat"
import { formatHartree, spreadOf, type EnergyKind, type ShapeCalculation, type ShapeEnergy, type ShapeRow, type SpreadLine } from "./conformerGallery"
import type { LevelOfTheory } from "../api/scientificSchemas"
import { inlineQualifiers, levelLine } from "./levelLabel"
import { calculationMethod, displayLevel, type MethodSummary } from "./methodSummary"
import { adminDate } from "./machineReviewWords"
import { reviewWord } from "./reviewWords"
import type { CalculationOrder } from "./shapeGrouping"

/** One calculation of a shape, once, with the energy it gave when it is an optimisation or a single point. */
export type ShapeItem = ShapeCalculation & { energy: ShapeEnergy | null }

const calculationOf = (source: ShapeCalculation): ShapeCalculation => ({
    ref: source.ref,
    type: source.type,
    levelRef: source.levelRef,
    levelLabel: source.levelLabel,
    level: source.level,
    program: source.program,
    programName: source.programName,
    programVersion: source.programVersion,
    workflowTool: source.workflowTool,
    review: source.review,
    createdAt: source.createdAt,
})

const KIND_WORDS: Readonly<Record<string, string>> = { opt: "Optimisation", freq: "Frequency", sp: "Single-point energy" }

/** The kind of calculation in words. */
export const kindWords = (type: string): string => KIND_WORDS[type] ?? typeLabel(type)

/** The kinds the table lists first, in this order; any other kind follows. */
export const KIND_ORDER: readonly string[] = Object.keys(KIND_WORDS)

const isEnergyKind = (type: string): type is EnergyKind => type === "opt" || type === "sp"

/**
 * Every calculation the rows name, once: the calculations that found the geometry and every energy read on it. An
 * optimisation that is both listed and has an energy is one item. The review is the energy record's, else the one the
 * observation lists for the calculation, so a review does not read as missing while the energies are still loading.
 */
export function shapeItems(rows: readonly ShapeRow[]): ShapeItem[] {
    const items = new Map<string, ShapeItem>()
    for (const row of rows) {
        for (const found of row.foundBy) {
            if (items.has(found.ref)) continue
            const energy = isEnergyKind(found.type) ? { ...found, kind: found.type, energyKind: null, hartree: null } : null
            items.set(found.ref, { ...calculationOf(found), energy })
        }
        for (const energy of row.energies) {
            const listed = items.get(energy.ref)
            items.set(energy.ref, { ...calculationOf(energy), review: energy.review ?? listed?.review ?? null, energy })
        }
    }
    return [...items.values()]
}

/** Where a calculation ran: level (by ref, else label), program and workflow tool. */
export const groupKey = (item: ShapeCalculation): string => `${item.levelRef ?? item.levelLabel ?? "-"}\n${item.program ?? "-"}\n${item.workflowTool ?? "-"}`

export type ShapeGroup = { key: string; first: ShapeItem; items: ShapeItem[] }

const orderOf = (order: CalculationOrder, item: ShapeCalculation): number => order.get(item.ref) ?? Number.MAX_SAFE_INTEGER

/** The calculations by where they ran, in the order of each group's first calculation. Nothing is ranked. */
export function groupShape(items: readonly ShapeItem[], order: CalculationOrder): ShapeGroup[] {
    const groups = new Map<string, ShapeGroup>()
    for (const item of [...items].sort((a, b) => orderOf(order, a) - orderOf(order, b))) {
        const key = groupKey(item)
        const group = groups.get(key) ?? { key, first: item, items: [] }
        group.items.push(item)
        groups.set(key, group)
    }
    return [...groups.values()]
}

/** The largest difference between energies of one kind among the group's calculations; never across levels, programs or tools. */
export const groupSpreads = (items: readonly ShapeItem[]): SpreadLine[] => spreadOf(items.flatMap((item) => (item.energy ? [item.energy] : [])))

export type ShapeTableRow = {
    type: string
    first: ShapeItem
    /** Calculations that say the same thing, in display order; each keeps its own link. */
    members: ShapeItem[]
    /** Decimals of the energy; more than six only where two values of one kind in the group would read alike, and then the same for every value of that kind in the group. */
    digits: number
}

const kindRank = (type: string): number => {
    const known = KIND_ORDER.indexOf(type)
    return known >= 0 ? known : KIND_ORDER.length
}

/** What a row says: kind, kind of energy, value and review. A calculation that gave no energy says only its kind and review. */
const rowKey = (item: ShapeItem): string => {
    const energy = item.energy
    return `${item.type}\n${energy ? `${energy.energyKind ?? "-"}\n${energy.hartree ?? "none"}` : "-\nn/a"}\n${item.review ?? "-"}`
}

/** Identical calculations share one row; rows go by kind, then by the first calculation of the row. */
export function shapeRowsOf(items: readonly ShapeItem[], order: CalculationOrder): ShapeTableRow[] {
    const byKey = new Map<string, ShapeTableRow>()
    for (const item of [...items].sort((a, b) => orderOf(order, a) - orderOf(order, b))) {
        const key = rowKey(item)
        const row = byKey.get(key) ?? { type: item.type, first: item, members: [], digits: 6 }
        row.members.push(item)
        byKey.set(key, row)
    }
    const rows = [...byKey.values()].sort((a, b) => kindRank(a.type) - kindRank(b.type) || orderOf(order, a.first) - orderOf(order, b.first))
    const ofKind = new Map<string, ShapeTableRow[]>()
    for (const row of rows) {
        if (row.first.energy?.hartree == null) continue
        const kind = `${row.type}\n${row.first.energy.energyKind ?? "-"}`
        ofKind.set(kind, [...(ofKind.get(kind) ?? []), row])
    }
    for (const same of ofKind.values()) {
        const digits = Math.max(...distinctDigits(same.map((row) => row.first.energy?.hartree ?? 0)))
        for (const row of same) row.digits = digits
    }
    return rows
}

/** A row of the calculations table: the calculation and energy, the decimals its energy prints with and its method. */
export type ShapeTableItem = ShapeItem & {
    /** Decimals of the energy; more than six only where two values of one kind in the table would read alike, and then the same for every value of that kind. */
    digits: number
    method: MethodSummary
}

/**
 * The rows of the calculations table: every calculation once, by where it ran (level, program and workflow tool, in the
 * order of each place's first calculation), then by kind, then in the archive's order. Nothing is ranked.
 */
export function shapeTableItems(items: readonly ShapeItem[], order: CalculationOrder): ShapeTableItem[] {
    const byOrder = [...items].sort((a, b) => orderOf(order, a) - orderOf(order, b))
    const placeRank = new Map<string, number>()
    for (const item of byOrder) if (!placeRank.has(groupKey(item))) placeRank.set(groupKey(item), placeRank.size)
    const sorted = byOrder
        .map((item, index) => ({ item, index }))
        .sort((a, b) => (placeRank.get(groupKey(a.item)) ?? 0) - (placeRank.get(groupKey(b.item)) ?? 0) || kindRank(a.item.type) - kindRank(b.item.type) || a.index - b.index)
        .map(({ item }) => item)
    const ofKind = new Map<string, number[]>()
    for (const item of sorted) {
        if (item.energy?.hartree == null) continue
        const kind = `${item.type}\n${item.energy.energyKind ?? "-"}`
        ofKind.set(kind, [...(ofKind.get(kind) ?? []), item.energy.hartree])
    }
    const digitsOfKind = new Map([...ofKind].map(([kind, values]) => [kind, Math.max(...distinctDigits(values))]))
    return sorted.map((item) => ({
        ...item,
        digits: item.energy?.hartree == null ? BASE_DIGITS : (digitsOfKind.get(`${item.type}\n${item.energy.energyKind ?? "-"}`) ?? BASE_DIGITS),
        method: calculationMethod({ ref: item.ref, type: item.type, level: item.level, programName: item.programName, programVersion: item.programVersion }),
    }))
}

/** What makes two calculations one row: where they ran, their kind, kind of energy, value and review. Their refs and deposit dates are left out. */
export const shapeIdentity = (item: ShapeItem): string => `${groupKey(item)}\n${rowKey(item)}`

const BASE_DIGITS = 6
const MAX_DIGITS = 12

/** For each value the decimals to print: six, unless another value of the list would read the same at six; then the fewest that tell those values apart. */
export function distinctDigits(values: readonly number[]): number[] {
    const reads = new Map<string, Set<number>>()
    for (const value of values) {
        const text = value.toFixed(BASE_DIGITS)
        reads.set(text, (reads.get(text) ?? new Set<number>()).add(value))
    }
    const digitsOf = new Map<number, number>()
    for (const alike of reads.values()) {
        if (alike.size < 2) continue
        let digits = BASE_DIGITS + 1
        while (digits < MAX_DIGITS && new Set([...alike].map((value) => value.toFixed(digits))).size < alike.size) digits += 1
        for (const value of alike) digitsOf.set(value, digits)
    }
    return values.map((value) => digitsOf.get(value) ?? BASE_DIGITS)
}

/** A hartree value with a true minus sign, to the given number of decimals. */
export const energyText = (hartree: number, digits: number): string => (digits === BASE_DIGITS ? formatHartree(hartree) : hartree.toFixed(digits).replace("-", "−"))

/** The kind of energy each calculation type gives by default; any other is named beside the kind. */
export const USUAL_ENERGY_KIND = { sp: "electronic_energy", opt: "final_energy" } as const

const NOT_RECORDED_DATE = "date not recorded"

/**
 * The deposit date of each member of a row, in member order, for a row whose members were deposited on different days.
 * Null for a row of one calculation or when every member has the same date, so a date is shown only where it tells them apart.
 */
export function memberDates(members: readonly ShapeCalculation[]): string[] | null {
    if (members.length < 2) return null
    const dates = members.map((member) => adminDate(member.createdAt) || NOT_RECORDED_DATE)
    return new Set(dates).size === 1 ? null : dates
}

const lowerFirst = (text: string): string => (/^[A-Z]{2}/.test(text) ? text : text.charAt(0).toLowerCase() + text.slice(1))

const energyWords = (item: ShapeItem, digits: number): string => {
    const energy = item.energy
    if (!energy) return "no energy"
    return energy.hartree === null ? "energy not recorded" : `${energyText(energy.hartree, digits)} hartree`
}

/** What a link to one calculation opens, as plain text: kind, level, program, tool and energy. Never a ref. */
function linkWords(item: ShapeItem, digits: number, inline: ReturnType<typeof inlineQualifiers>): string {
    const energy = item.energy
    const unusual = energy?.energyKind && energy.energyKind !== USUAL_ENERGY_KIND[energy.kind] ? ` (${words(energy.energyKind)})` : ""
    return [
        `${lowerFirst(kindWords(item.type))}${unusual}`,
        item.level ? levelLine(displayLevel(item.level), inline) : "level not recorded",
        item.program ?? "program not recorded",
        ...(item.workflowTool ? [`run by ${item.workflowTool}`] : []),
        energyWords(item, digits),
    ].join(", ")
}

/**
 * The accessible name of every calculation link, by calculation ref: "View calculation: ..." then what the calculation
 * is. Names start with the visible text. Where two would read alike they are told apart by review, then deposit date,
 * then position, so no two links share a name. Calculations of one identity are "1 of 2", "2 of 2".
 */
export function calculationLinkNames(items: readonly ShapeTableItem[], levels: readonly LevelOfTheory[]): Map<string, string> {
    const inline = inlineQualifiers(levels.map(displayLevel))
    type Entry = { ref: string; review: string | null; createdAt: string | null; text: string }
    const identical = new Map<string, ShapeTableItem[]>()
    for (const item of items) identical.set(shapeIdentity(item), [...(identical.get(shapeIdentity(item)) ?? []), item])
    const entries: Entry[] = items.map((item) => {
        const members = identical.get(shapeIdentity(item)) ?? [item]
        return {
            ref: item.ref,
            review: item.review,
            createdAt: item.createdAt,
            text: `${linkWords(item, item.digits, inline)}${members.length > 1 ? `, ${members.indexOf(item) + 1} of ${members.length}` : ""}`,
        }
    })
    const collisions = (list: readonly Entry[]): Entry[] => {
        const seen = new Map<string, number>()
        for (const entry of list) seen.set(entry.text, (seen.get(entry.text) ?? 0) + 1)
        return list.filter((entry) => (seen.get(entry.text) ?? 0) > 1)
    }
    const refine = (suffix: (entry: Entry) => string) => {
        for (const entry of collisions(entries)) entry.text = `${entry.text}${suffix(entry)}`
    }
    refine((entry) => `, ${entry.review ? reviewWord(entry.review) : "review not recorded"}`)
    refine((entry) => `, deposited ${adminDate(entry.createdAt) || NOT_RECORDED_DATE}`)
    const alike = new Map<string, number>()
    const total = new Map<string, number>()
    for (const entry of entries) total.set(entry.text, (total.get(entry.text) ?? 0) + 1)
    return new Map(entries.map((entry) => {
        if ((total.get(entry.text) ?? 0) < 2) return [entry.ref, `View calculation: ${entry.text}`]
        const place = (alike.get(entry.text) ?? 0) + 1
        alike.set(entry.text, place)
        return [entry.ref, `View calculation: ${entry.text}, ${place} of ${total.get(entry.text)} alike`]
    }))
}
