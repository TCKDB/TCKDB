import { CALC_TYPE_LABELS } from "./calculationTypeFormat"

/** The record kinds a link can name, and the noun each is announced as. */
export const RECORD_KIND_NOUN = {
    species: "Molecule",
    "species-entry": "Species entry",
    reaction: "Reaction",
    "reaction-entry": "Reaction entry",
    kinetics: "Record",
    thermo: "Thermo record",
    statmech: "Statmech record",
    transport: "Transport record",
    calculation: "Calculation",
    "transition-state": "Transition state",
    "conformer-group": "Conformer group",
    "conformer-observation": "Conformer observation",
    geometry: "Geometry",
    "level-of-theory": "Level of theory",
    network: "Network",
    "network-kinetics": "Network rate record",
    scheme: "Scheme",
} as const

export type RecordKind = keyof typeof RECORD_KIND_NOUN

/** A public ref: a short lowercase prefix, an underscore and a long lowercase run. */
const PUBLIC_REF = /^[a-z]{2,5}_[a-z0-9]{16,}$/

export const looksLikeRef = (text: string): boolean => PUBLIC_REF.test(text)

/** "Version 2": the position of a reaction entry in the list the page shows (1-based). */
export const versionWords = (position: number): string => `Version ${position}`

/** "Record 2": the position of a rate record among the columns the page shows (1-based). */
export const recordWords = (position: number): string => `Record ${position}`

/**
 * A record named from a list that is not the one its own page numbers, so no page number is claimed:
 * "Thermo record (2 of 3 here)", or the plain words when it is the only one.
 */
export const usedByWords = (words: string, index: number, count: number): string => (count > 1 ? `${words} (${index + 1} of ${count} here)` : words)

/** A calculation by what it did: "Single-point energy", "Optimisation". */
const CALCULATION_WORDS: Readonly<Record<string, string>> = {
    sp: "Single-point energy",
    opt: "Optimisation",
    freq: "Frequency calculation",
    composite: "Composite calculation",
}

export function calculationWords(type: string | null | undefined): string {
    if (!type) return "Calculation"
    if (Object.hasOwn(CALCULATION_WORDS, type)) return CALCULATION_WORDS[type]
    return Object.hasOwn(CALC_TYPE_LABELS, type) ? `${CALC_TYPE_LABELS[type]} calculation` : "Calculation"
}

/** A calculation's stage in a stage column, by short words: "Optimisation", "Frequencies", "Single point", "IRC". */
const STAGE_WORDS: Readonly<Record<string, string>> = {
    opt: "Optimisation",
    freq: "Frequencies",
    sp: "Single point",
    irc: "IRC",
    guess: "Guess",
}

export const stageWords = (type: string | null | undefined): string => (type && Object.hasOwn(STAGE_WORDS, type) ? STAGE_WORDS[type] : calculationWords(type))

/** "Geometry, 12 atoms". */
export function geometryWords(atomCount: number | null | undefined): string {
    if (atomCount === null || atomCount === undefined) return "Geometry"
    return `Geometry, ${atomCount} ${atomCount === 1 ? "atom" : "atoms"}`
}

/** "Conformer group 2" by position, or "Conformer group" when no list gives one. */
export const conformerGroupWords = (position?: number): string => (position ? `Conformer group ${position}` : "Conformer group")

/** "Observation 2" by position, or "Conformer observation". */
export const observationWords = (position?: number): string => (position ? `Observation ${position}` : "Conformer observation")

/** "Transition state 2" by position, or "Transition state". */
export const transitionStateWords = (position?: number): string => (position ? `Transition state ${position}` : "Transition state")

/** "Thermo records 1 to 6", "Thermo records 1 to 3 and 5": the records' names, consecutive ones as a run. */
export function recordRuns(kind: RecordKind, positions: readonly number[]): string {
    const sorted = [...positions].sort((a, b) => a - b)
    const runs: [number, number][] = []
    for (const position of sorted) {
        const last = runs.at(-1)
        if (last && position === last[1] + 1) last[1] = position
        else runs.push([position, position])
    }
    const words = runs.map(([from, to]) => (from === to ? String(from) : to === from + 1 ? `${from} and ${to}` : `${from} to ${to}`))
    const joined = words.length > 1 ? `${words.slice(0, -1).join(", ")} and ${words.at(-1)}` : words[0]
    return `${RECORD_KIND_NOUN[kind]}s ${joined}`
}
