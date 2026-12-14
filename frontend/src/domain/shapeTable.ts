import { typeLabel } from "./calculationTypeFormat"
import { formatHartree, spreadOf, type EnergyKind, type ShapeCalculation, type ShapeEnergy, type ShapeRow, type SpreadLine } from "./conformerGallery"
import type { CalculationNumbers } from "./shapeGrouping"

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
const groupKey = (item: ShapeCalculation): string => `${item.levelRef ?? item.levelLabel ?? "-"}\n${item.program ?? "-"}\n${item.workflowTool ?? "-"}`

export type ShapeGroup = { key: string; first: ShapeItem; items: ShapeItem[] }

const numberOf = (numbers: CalculationNumbers, item: ShapeCalculation): number => numbers.get(item.ref) ?? Number.MAX_SAFE_INTEGER

/** The calculations by where they ran, in the order of each group's first calculation. Nothing is ranked. */
export function groupShape(items: readonly ShapeItem[], numbers: CalculationNumbers): ShapeGroup[] {
    const groups = new Map<string, ShapeGroup>()
    for (const item of [...items].sort((a, b) => numberOf(numbers, a) - numberOf(numbers, b))) {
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
    /** Calculations that say the same thing, in number order; each keeps its own link. */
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
export function shapeRowsOf(items: readonly ShapeItem[], numbers: CalculationNumbers): ShapeTableRow[] {
    const byKey = new Map<string, ShapeTableRow>()
    for (const item of [...items].sort((a, b) => numberOf(numbers, a) - numberOf(numbers, b))) {
        const key = rowKey(item)
        const row = byKey.get(key) ?? { type: item.type, first: item, members: [], digits: 6 }
        row.members.push(item)
        byKey.set(key, row)
    }
    const rows = [...byKey.values()].sort((a, b) => kindRank(a.type) - kindRank(b.type) || numberOf(numbers, a.first) - numberOf(numbers, b.first))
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
