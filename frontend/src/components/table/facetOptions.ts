import type { FacetOptionDef } from "./columns"

/** A value (a level, a program) and the step it ran in. */
export type Pair = { value: string; step: string }

/** The steps every record has, in the order they are listed; any other step follows in the order it first appears. */
const STEP_ORDER = ["geometry", "frequency", "energy", "fitting"] as const
const STEP_WORDS: Readonly<Record<string, string>> = { frequency: "frequencies" }

/** What the URL keeps for one pair: the value's ref, a dot, the step. */
export const pairToken = (value: string, step: string): string => `${value}.${step}`

export const stepWord = (step: string): string => STEP_WORDS[step] ?? step.replaceAll("-", " ")

/**
 * The options of a value-and-step facet. A pair is listed only when a record has it. Steps of one value that occur
 * on exactly the same records are one option naming those steps; any other step is an option of its own. Options are
 * sorted by the value's words, then by step.
 */
export function buildPairOptions<R>(
    rows: readonly R[],
    pairsOf: (row: R) => readonly Pair[],
    names: { value: (id: string) => string; step?: (step: string) => string },
): FacetOptionDef[] {
    const stepName = names.step ?? stepWord
    const recordsOf = new Map<string, Map<string, number[]>>()
    const appearance: string[] = []
    rows.forEach((row, index) => {
        for (const { value, step } of pairsOf(row)) {
            if (!appearance.includes(step)) appearance.push(step)
            const steps = recordsOf.get(value) ?? new Map<string, number[]>()
            recordsOf.set(value, steps)
            const records = steps.get(step) ?? []
            steps.set(step, records)
            if (records[records.length - 1] !== index) records.push(index)
        }
    })
    const rank = (step: string): number => {
        const known = (STEP_ORDER as readonly string[]).indexOf(step)
        return known >= 0 ? known : STEP_ORDER.length + appearance.indexOf(step)
    }
    const options: { option: FacetOptionDef; title: string; rank: number }[] = []
    for (const [value, steps] of recordsOf) {
        const title = names.value(value)
        const together = new Map<string, string[]>()
        for (const [step, records] of steps) together.set(records.join(","), [...(together.get(records.join(",")) ?? []), step])
        for (const group of together.values()) {
            const ordered = group.sort((a, b) => rank(a) - rank(b))
            const tokens = ordered.map((step) => pairToken(value, step))
            const tokenLabels = Object.fromEntries(ordered.map((step) => [pairToken(value, step), `${title} · ${stepName(step)}`]))
            options.push({ option: { id: tokens.join(" "), tokens, label: `${title} · ${ordered.map(stepName).join(", ")}`, tokenLabels }, title, rank: rank(ordered[0]) })
        }
    }
    return options
        .sort((a, b) => a.title.localeCompare(b.title, "en") || a.rank - b.rank)
        .map((entry) => entry.option)
}

/** The options of a plain list: each token once, with its words, sorted by them. */
export function listOptions(entries: Iterable<readonly [token: string, label: string]>): FacetOptionDef[] {
    const labels = new Map<string, string>()
    for (const [token, label] of entries) if (!labels.has(token)) labels.set(token, label)
    return [...labels]
        .sort((a, b) => a[1].localeCompare(b[1], "en"))
        .map(([token, label]) => ({ id: token, tokens: [token], label }))
}
