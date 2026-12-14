import type { FacetOptionDef } from "./columns"

/** The options of a plain list: each token once, with its words, sorted by them. */
export function listOptions(entries: Iterable<readonly [token: string, label: string]>): FacetOptionDef[] {
    const labels = new Map<string, string>()
    for (const [token, label] of entries) if (!labels.has(token)) labels.set(token, label)
    return [...labels]
        .sort((a, b) => a[1].localeCompare(b[1], "en"))
        .map(([token, label]) => ({ id: token, tokens: [token], label }))
}
