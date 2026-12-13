import type { FacetOptionDef } from "./columns"

/** A value (a level, a program) and the step it ran in. */
export type Pair = { value: string; step: string }

/** The steps every record has, in the order they are listed; any other step follows in the order it first appears. */
const STEP_ORDER = ["geometry", "frequency", "energy", "fitting"] as const
const STEP_WORDS: Readonly<Record<string, string>> = { frequency: "frequencies" }

/** What the URL keeps for one pair: the value's ref, a dot, the step. */
export const pairToken = (value: string, step: string): string => `${value}.${step}`

/** A token read at its last dot, when what follows is one of `steps`; null for a value that only contains dots. */
export function splitToken(token: string, steps: Iterable<string>): Pair | null {
    const at = token.lastIndexOf(".")
    if (at <= 0) return null
    const step = token.slice(at + 1)
    return new Set(steps).has(step) ? { value: token.slice(0, at), step } : null
}

export const stepWord = (step: string): string => STEP_WORDS[step] ?? step.replaceAll("-", " ")

/**
 * The options of a value-and-step facet. A pair is listed only when a record has it. A value used in exactly the
 * same steps on every record that uses it, and in more than one step, is one option naming those steps; any other
 * value has one option per step. Options are sorted by the value's words, then by step.
 */
export function buildPairOptions<R>(
    rows: readonly R[],
    pairsOf: (row: R) => readonly Pair[],
    names: { value: (id: string) => string; step?: (step: string) => string },
): FacetOptionDef[] {
    const stepName = names.step ?? stepWord
    const stepsByValue = new Map<string, Set<string>[]>()
    const appearance: string[] = []
    for (const row of rows) {
        const own = new Map<string, Set<string>>()
        for (const { value, step } of pairsOf(row)) {
            if (!appearance.includes(step)) appearance.push(step)
            own.set(value, (own.get(value) ?? new Set()).add(step))
        }
        for (const [value, steps] of own) stepsByValue.set(value, [...(stepsByValue.get(value) ?? []), steps])
    }
    const rank = (step: string): number => {
        const known = (STEP_ORDER as readonly string[]).indexOf(step)
        return known >= 0 ? known : STEP_ORDER.length + appearance.indexOf(step)
    }
    const ordered = (steps: Iterable<string>) => [...steps].sort((a, b) => rank(a) - rank(b))
    const options: { option: FacetOptionDef; title: string; rank: number }[] = []
    for (const [value, perRecord] of stepsByValue) {
        const title = names.value(value)
        const signatures = new Set(perRecord.map((steps) => ordered(steps).join("\u0000")))
        const used = ordered(new Set(perRecord.flatMap((steps) => [...steps])))
        const groups = signatures.size === 1 && used.length > 1 ? [used] : used.map((step) => [step])
        for (const steps of groups) {
            const tokens = steps.map((step) => pairToken(value, step))
            const tokenLabels = Object.fromEntries(steps.map((step) => [pairToken(value, step), `${title} · ${stepName(step)}`]))
            options.push({ option: { id: tokens.join(" "), tokens, label: `${title} · ${steps.map(stepName).join(", ")}`, tokenLabels }, title, rank: rank(steps[0]) })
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
