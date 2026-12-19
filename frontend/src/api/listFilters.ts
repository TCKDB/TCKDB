/**
 * Filters a table asks the server to apply to a list it cannot walk whole. They travel inside the list's ref
 * (`ref?key=value&...`, before the `#offset:limit` window), so the walk and the request cache, which key on the ref,
 * keep a filtered list apart from the plain one with no change of their own. A ref never holds a `?`.
 */

/** The provenance and review filters a list endpoint may take, by query key. */
export type ServerFilterParams = Readonly<Record<string, string>>

/** A list ref that carries `filters`, keys in a fixed order so equal filters make equal refs. */
export function withServerFilters(ref: string, filters: ServerFilterParams): string {
    const keys = Object.keys(filters).sort()
    if (keys.length === 0) return ref
    return `${ref}?${new URLSearchParams(keys.map((key) => [key, filters[key]])).toString()}`
}

/** The plain ref and the filters of a ref made by `withServerFilters`; the filters are empty for a plain ref. */
export function splitServerFilters(value: string): { ref: string; filters: Record<string, string> } {
    const at = value.indexOf("?")
    if (at < 0) return { ref: value, filters: {} }
    return { ref: value.slice(0, at), filters: Object.fromEntries(new URLSearchParams(value.slice(at + 1))) }
}

/** Adds to `query` the filters the endpoint takes (`accepts`); a filter it does not take is left out, never sent. */
export function applyServerFilters(query: URLSearchParams, filters: ServerFilterParams, accepts: ReadonlySet<string>): void {
    for (const key of Object.keys(filters).sort()) {
        if (accepts.has(key)) query.set(key, filters[key])
    }
}

/** What the thermo and kinetics lists take: a level, a program, a workflow tool and a review floor. */
export const FILTERS_OF_PROVENANCE_LISTS: ReadonlySet<string> = new Set(["level_of_theory_ref", "software", "workflow_tool", "min_review_status"])
/** What the statmech search takes: no level. */
export const FILTERS_OF_STATMECH_SEARCH: ReadonlySet<string> = new Set(["software", "workflow_tool", "min_review_status"])
/** What a species entry's own transport list (and its own statmech endpoint) takes: only the floor. */
export const FILTERS_OF_ENTRY_LISTS: ReadonlySet<string> = new Set(["min_review_status"])
/**
 * What a table over a species entry's statmech list may ask for. The entry's own endpoint takes only the floor, but
 * `loadEntryStatmech` reads the statmech search, with the entry as a filter, when it is sent a program or a workflow
 * tool; so the table passes this set, the same as the search takes.
 */
export const FILTERS_OF_ENTRY_STATMECH: ReadonlySet<string> = FILTERS_OF_STATMECH_SEARCH
