/**
 * The state of a species compare page as it lives in the query string: which kind of record is compared, which
 * records the reader picked (in the order picked) and which of them is the reference the differences are read
 * against. Every other key of the query string, the record table's own `thermo.*` and `statmech.*` keys included, is
 * left as it is.
 */
export type CompareKind = "thermo" | "statmech"

export type CompareState = {
    /** The kind named in the link; null when it names none. */
    kind: CompareKind | null
    /** Record refs in the order they were picked. */
    ids: string[]
    /** One of `ids`, or null: no reference. */
    ref: string | null
}

/** The most records one comparison holds, one letter each. */
export const MAX_SELECTED = 12

const KINDS: readonly CompareKind[] = ["thermo", "statmech"]

const isKind = (value: string | null): value is CompareKind => value !== null && (KINDS as readonly string[]).includes(value)

/** The state a query string names. An unknown kind is ignored; a repeated id counts once; a reference that is not among the ids is dropped. */
export function parseCompareState(search: string): CompareState {
    const params = new URLSearchParams(search)
    const kind = params.get("kind")
    const ids = [...new Set((params.get("ids") ?? "").split(",").map((id) => id.trim()).filter((id) => id !== ""))]
    const ref = params.get("ref")
    return { kind: isKind(kind) ? kind : null, ids, ref: ref !== null && ids.includes(ref) ? ref : null }
}

/**
 * The query string with the compare keys replaced and every other key kept. A kind is written when it is not the
 * page's default or when records are named, because a record ref is only meaningful beside its kind. Defaults
 * (no ids, no reference) are never written.
 */
export function writeCompareState(search: string, state: CompareState, defaultKind: CompareKind): string {
    const params = new URLSearchParams(search)
    params.delete("kind")
    params.delete("ids")
    params.delete("ref")
    const kind = state.kind ?? defaultKind
    if (state.ids.length > 0 || kind !== defaultKind) params.set("kind", kind)
    if (state.ids.length > 0) params.set("ids", state.ids.join(","))
    if (state.ref !== null && state.ids.includes(state.ref)) params.set("ref", state.ref)
    const text = params.toString()
    return text ? `?${text}` : ""
}

/** The kind a page opens on: thermochemistry when the molecule has any, else statistical mechanics. */
export function defaultCompareKind(counts: { thermo: number; statmech: number }): CompareKind {
    return counts.thermo > 0 || counts.statmech === 0 ? "thermo" : "statmech"
}

export type ReconciledState = {
    next: CompareState
    /** Ids no record of this molecule has; removed from the state. */
    dropped: string[]
    /** Ids the loaded list cannot confirm because it stopped at its cap; kept, and reported. */
    unverified: string[]
    /** Ids past `MAX_SELECTED`; removed from the state. */
    overLimit: string[]
}

/**
 * Checks the ids of a link against the records loaded. With a complete list an id no record has is dropped; with a
 * capped list it cannot be called unknown, so it stays and is reported as not among the records loaded. Ids past
 * the limit are dropped, and a reference whose id went goes with it.
 */
export function reconcileCompareState(state: CompareState, loaded: readonly string[], complete: boolean): ReconciledState {
    const known = new Set(loaded)
    const dropped: string[] = []
    const unverified: string[] = []
    const kept: string[] = []
    for (const id of state.ids) {
        if (known.has(id)) kept.push(id)
        else if (complete) dropped.push(id)
        else { unverified.push(id); kept.push(id) }
    }
    const overLimit = kept.slice(MAX_SELECTED)
    const ids = kept.slice(0, MAX_SELECTED)
    return { next: { kind: state.kind, ids, ref: state.ref !== null && ids.includes(state.ref) ? state.ref : null }, dropped, unverified: unverified.filter((id) => ids.includes(id)), overLimit }
}
