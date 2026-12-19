/**
 * The state of a species compare page as it lives in the query string: which kind of record is compared, which
 * records the reader picked (in the order picked), which of them is the reference the differences are read against
 * and which one the phone view sets beside it. The selection of the kind not shown is kept under `ids.<kind>` and
 * `ref.<kind>`, so a switch of kind loses nothing. Every other key of the query string, the record table's own
 * `thermo.*` and `statmech.*` keys included, is left as it is.
 */
export type CompareKind = "thermo" | "statmech"

/** What was picked for a kind that is not on screen; `ids` is null when nothing had been picked yet. */
export type KeptSelection = { ids: string[] | null; ref: string | null }

export type CompareState = {
    /** The kind named in the link; null when it names none. */
    kind: CompareKind | null
    /** Record refs in the order they were picked. */
    ids: string[]
    /**
     * The link names the selection (`ids`, possibly empty), so an empty list means nothing is picked. Without it the
     * reader has picked nothing yet and a short list is compared whole.
     */
    explicit: boolean
    /** One of the selected records, or null: no reference. */
    ref: string | null
    /** The record the phone view sets beside the first; null for the default. */
    vs: string | null
    /** The selection of each kind that is not on screen. */
    kept: Partial<Record<CompareKind, KeptSelection>>
    /** The curve a thermochemistry comparison draws when it is not heat capacity (`dh`, `s`); null for the default. */
    curve: CompareCurve | null
}

/** The curves a species comparison offers besides heat capacity, which is the default and is not written. */
export type CompareCurve = "dh" | "s"

/** A state that names nothing: no kind, nothing picked, no reference. */
export const EMPTY_COMPARE_STATE: CompareState = { kind: null, ids: [], explicit: false, ref: null, vs: null, kept: {}, curve: null }

/** The most records one comparison holds, one letter each. */
export const MAX_SELECTED = 12

const KINDS: readonly CompareKind[] = ["thermo", "statmech"]

const isKind = (value: string | null): value is CompareKind => value !== null && (KINDS as readonly string[]).includes(value)

const isCurve = (value: string | null): value is CompareCurve => value === "dh" || value === "s"

const listOf = (text: string | null): string[] => [...new Set((text ?? "").split(",").map((id) => id.trim()).filter((id) => id !== ""))]

/**
 * The state a query string names. An unknown kind is ignored; a repeated id counts once. A reference or phone
 * partner that is not among a named list of ids is dropped; without named ids they stay, to be checked against the
 * records the page compares.
 */
export function parseCompareState(search: string): CompareState {
    const params = new URLSearchParams(search)
    const kind = params.get("kind")
    const explicit = params.has("ids")
    const ids = listOf(params.get("ids"))
    const among = (value: string | null) => (value !== null && value !== "" && (!explicit || ids.includes(value)) ? value : null)
    const kept: CompareState["kept"] = {}
    for (const other of KINDS) {
        if (!params.has(`ids.${other}`) && !params.has(`ref.${other}`)) continue
        const keptIds = params.has(`ids.${other}`) ? listOf(params.get(`ids.${other}`)) : null
        const keptRef = params.get(`ref.${other}`)
        kept[other] = { ids: keptIds, ref: keptRef && (keptIds === null || keptIds.includes(keptRef)) ? keptRef : null }
    }
    return { kind: isKind(kind) ? kind : null, ids, explicit, ref: among(params.get("ref")), vs: among(params.get("vs")), kept, curve: isCurve(params.get("curve")) ? (params.get("curve") as CompareCurve) : null }
}

/**
 * The query string with the compare keys replaced and every other key kept. A kind is written when it is not the
 * page's default or when the selection is named, because a record ref is only meaningful beside its kind. A
 * selection the reader has not touched (not explicit, no ids) writes no `ids`. A curve other than heat capacity is
 * written whatever the kind, so a visit to another kind does not lose it. Id lists keep their commas. With a
 * null default kind, no kind and no per-kind keys are written.
 */
export function writeCompareState(search: string, state: CompareState, defaultKind: CompareKind | null): string {
    const params = new URLSearchParams(search)
    for (const key of ["kind", "ids", "ref", "vs", "curve", ...KINDS.flatMap((kind) => [`ids.${kind}`, `ref.${kind}`])]) params.delete(key)
    // A page with no kinds (a reaction's rate records) passes null and no kind key is ever written.
    const kind = defaultKind === null ? null : (state.kind ?? defaultKind)
    const named = state.explicit || state.ids.length > 0
    if (kind !== null && (named || kind !== defaultKind)) params.set("kind", kind)
    if (named) params.set("ids", state.ids.join(","))
    if (state.ref !== null && (!named || state.ids.includes(state.ref))) params.set("ref", state.ref)
    if (state.vs !== null && (!named || state.ids.includes(state.vs))) params.set("vs", state.vs)
    if (kind !== null && state.curve !== null) params.set("curve", state.curve)
    for (const other of KINDS) {
        const keep = kind === null || other === kind ? undefined : state.kept[other]
        if (!keep) continue
        if (keep.ids !== null) params.set(`ids.${other}`, keep.ids.join(","))
        if (keep.ref !== null && (keep.ids === null || keep.ids.includes(keep.ref))) params.set(`ref.${other}`, keep.ref)
    }
    const text = params.toString().split("&").map((part) => (part.startsWith("ids") ? part.replace(/%2C/g, ",") : part)).join("&")
    return text ? `?${text}` : ""
}

/** The records ticked on a page that lists them (the entry page), by kind, in the order ticked; kept under `pick.<kind>`. */
export type PickedRecords = Record<CompareKind, string[]>

export const NOTHING_PICKED: PickedRecords = { thermo: [], statmech: [] }

export function parsePicked(search: string): PickedRecords {
    const params = new URLSearchParams(search)
    return { thermo: listOf(params.get("pick.thermo")), statmech: listOf(params.get("pick.statmech")) }
}

/** The query string with the ticked records replaced and every other key kept. */
export function writePicked(search: string, picked: PickedRecords): string {
    const params = new URLSearchParams(search)
    for (const kind of KINDS) {
        params.delete(`pick.${kind}`)
        if (picked[kind].length > 0) params.set(`pick.${kind}`, picked[kind].join(","))
    }
    const text = params.toString().split("&").map((part) => (part.startsWith("pick.") ? part.replace(/%2C/g, ",") : part)).join("&")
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
    const among = (value: string | null) => (value !== null && ids.includes(value) ? value : null)
    return { next: { ...state, ids, ref: among(state.ref), vs: among(state.vs) }, dropped, unverified: unverified.filter((id) => ids.includes(id)), overLimit }
}
