import { useCallback, useEffect, useMemo, useState } from "react"
import { useLocation, useNavigate } from "react-router-dom"
import { baseSearch, recordSearch, settleSearch } from "./pendingSearch"

/** The tokens ticked in one facet; `legacyRole` is the role an older link read them under, kept only until the link is checked. */
export type FacetSelection = { values: string[]; legacyRole?: string }
export type SortState = { id: string; desc: boolean }
/** Either bound may be missing; both missing is no filter. */
export type RangeBounds = { min?: number; max?: number }
/** A temperature the record must cover, or a span it must cover whole. */
export type CoverState = { from: number; to?: number }
/** Columns the reader turned on or off, against each column's default. */
export type ColumnChoices = { show: string[]; hide: string[] }

export type TableState = {
    filters: Record<string, FacetSelection>
    sort: SortState | null
    /** Bounds per column id, always in the stored unit. */
    ranges: Record<string, RangeBounds>
    covers: CoverState | null
    group: string | null
    /** Identical records shown as one row; the default. */
    identical: boolean
    cols: ColumnChoices
    unit: string | null
    /** Values the link carried that could not be read at all; reported once by `reconcileLink`. */
    ignored: number
}

/** What the URL needs to know about a facet: its id. */
export type FacetShape = { id: string }

export const EMPTY_STATE: TableState = {
    filters: {}, sort: null, ranges: {}, covers: null, group: null, identical: true, cols: { show: [], hide: [] }, unit: null, ignored: 0,
}

/** Names a table's own keys take, so no column or facet may share one. */
export const RESERVED_KEYS = ["status", "level", "program", "fitting", "version", "tool", "sort", "group", "identical", "cols", "unit", "t"] as const

const key = (tableId: string, ...parts: string[]) => [tableId, ...parts].join(".")

const NUMBER = "-?\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?"
const BOUNDS = new RegExp(`^(${NUMBER})?\\.\\.(${NUMBER})?$`)

function parseBounds(text: string): RangeBounds | null {
    const match = BOUNDS.exec(text)
    if (!match || (match[1] === undefined && match[2] === undefined)) return null
    return { ...(match[1] !== undefined && { min: Number(match[1]) }), ...(match[2] !== undefined && { max: Number(match[2]) }) }
}

function parseCovers(text: string): CoverState | null {
    if (new RegExp(`^${NUMBER}$`).test(text)) return { from: Number(text) }
    const span = BOUNDS.exec(text)
    return span && span[1] !== undefined && span[2] !== undefined ? { from: Number(span[1]), to: Number(span[2]) } : null
}

const boundsText = (bounds: RangeBounds) => `${bounds.min ?? ""}..${bounds.max ?? ""}`
const hasBounds = (bounds: RangeBounds) => bounds.min !== undefined || bounds.max !== undefined

/** The table's state from a query string. A sort with no direction or a bound that is not a number is ignored; an older link's `<facet>.role` is kept to translate its values, and counts as ignored when it has none. */
export function readTableState(search: string, tableId: string, facets: readonly FacetShape[]): TableState {
    const params = new URLSearchParams(search)
    const filters: Record<string, FacetSelection> = {}
    let ignored = 0
    for (const facet of facets) {
        const values = [...new Set(params.getAll(key(tableId, facet.id)).filter((value) => value !== ""))]
        const legacyRole = params.get(key(tableId, facet.id, "role"))
        if (values.length > 0) filters[facet.id] = { values, ...(legacyRole && { legacyRole }) }
        else if (legacyRole !== null) ignored += 1
    }
    const sort = /^(.+)\.(asc|desc)$/.exec(params.get(key(tableId, "sort")) ?? "")

    const own = new Set<string>([...RESERVED_KEYS, ...facets.map((facet) => facet.id), ...facets.map((facet) => `${facet.id}.role`)])
    const prefix = `${tableId}.`
    const ranges: Record<string, RangeBounds> = {}
    for (const [name, value] of params) {
        if (!name.startsWith(prefix) || own.has(name.slice(prefix.length))) continue
        const bounds = parseBounds(value)
        if (bounds) ranges[name.slice(prefix.length)] = bounds
        else ignored += 1
    }
    const coverText = params.get(key(tableId, "t"))
    const covers = coverText !== null ? parseCovers(coverText) : null
    if (coverText !== null && !covers) ignored += 1

    const show: string[] = []
    const hide: string[] = []
    for (const token of (params.get(key(tableId, "cols")) ?? "").split(",")) {
        const id = token.slice(1).trim()
        if (id && token.startsWith("+")) show.push(id)
        else if (id && token.startsWith("-")) hide.push(id)
    }
    return {
        filters, sort: sort ? { id: sort[1], desc: sort[2] === "desc" } : null, ranges, covers,
        group: params.get(key(tableId, "group")) || null,
        identical: params.get(key(tableId, "identical")) !== "show",
        cols: { show, hide }, unit: params.get(key(tableId, "unit")) || null, ignored,
    }
}

/**
 * The query string with this table's keys replaced and every other key kept. Defaults are never written, so an
 * untouched table leaves the URL as it was.
 */
export function writeTableState(search: string, tableId: string, facets: readonly FacetShape[], state: TableState): string {
    const params = new URLSearchParams(search)
    const prefix = `${tableId}.`
    for (const name of [...params.keys()]) if (name.startsWith(prefix)) params.delete(name)
    for (const facet of facets) {
        const selection = state.filters[facet.id]
        if (!selection) continue
        for (const value of selection.values) params.append(key(tableId, facet.id), value)
        if (selection.legacyRole) params.set(key(tableId, facet.id, "role"), selection.legacyRole)
    }
    for (const [id, bounds] of Object.entries(state.ranges)) if (hasBounds(bounds)) params.set(key(tableId, id), boundsText(bounds))
    if (state.covers) params.set(key(tableId, "t"), state.covers.to === undefined ? String(state.covers.from) : `${state.covers.from}..${state.covers.to}`)
    if (state.sort) params.set(key(tableId, "sort"), `${state.sort.id}.${state.sort.desc ? "desc" : "asc"}`)
    if (state.group) params.set(key(tableId, "group"), state.group)
    if (!state.identical) params.set(key(tableId, "identical"), "show")
    const cols = [...state.cols.show.map((id) => `+${id}`), ...state.cols.hide.map((id) => `-${id}`)]
    if (cols.length > 0) params.set(key(tableId, "cols"), cols.join(","))
    if (state.unit) params.set(key(tableId, "unit"), state.unit)
    const text = params.toString()
    return text ? `?${text}` : ""
}

/** What `reconcileLink` removed: settings from a link that no longer apply (filter values, ranges, a group, columns, a unit), and whether a sort on a missing column went too. */
export type Dropped = { values: number; sort: boolean }

/** What a table can actually offer, so a link naming anything else can be dropped. */
export type ValidView = {
    numeric: ReadonlySet<string>
    groups: ReadonlySet<string>
    columns: ReadonlySet<string>
    units: ReadonlySet<string>
}

/** What one facet can check a link's values against. */
export type FacetCheck = {
    /** Every token some record has. */
    known: ReadonlySet<string>
    /** Tokens for a value an older link named, with the role it was read under (null when it named none); none when it names nothing the table has. */
    legacy?: (value: string, role: string | null) => string[]
    /** The id of a facet whose older link values this facet may take when that facet's own `legacy` reads none of them. */
    adopts?: string
}

export type LinkCheck = {
    facets: Readonly<Record<string, FacetCheck>>
    /** The list is every record there is, so a value no record has may be dropped. */
    complete: boolean
    sortable: ReadonlySet<string>
    valid?: ValidView
}

export type TableStateApi = {
    state: TableState
    /** Sets a facet's tokens; a function receives the tokens as they are now, including those of a write not yet rendered. */
    setValues: (facetId: string, values: string[] | ((current: string[]) => string[])) => void
    setSort: (sort: SortState | null) => void
    /** A range being typed: the first bound of a column pushes a history entry, later edits replace it. */
    setRange: (columnId: string, bounds: RangeBounds | null) => void
    setCovers: (covers: CoverState | null) => void
    setGroup: (group: string | null) => void
    setIdentical: (collapsed: boolean) => void
    setColumns: (choices: ColumnChoices) => void
    setUnit: (unit: string | null) => void
    /**
     * Clears the filters, ranges and coverage; the sort and the view (group, columns, unit) stay. With `keepHash` the
     * link's `#fragment` stays, for a clear made to bring a linked row back into view; with `replace` the clear takes
     * the place of the current history entry instead of adding one, so Back does not return to the entry it cleared.
     */
    clearAll: (options?: { keepHash?: boolean; replace?: boolean }) => void
    /**
     * Checks what the link brought, once per page load for this table and path: values of an older format are
     * translated, and (when the list is whole) values no record has, a sort on a column the table does not have and
     * ranges, groups, columns and units it cannot offer are removed. Replaces the history entry and returns how many
     * were removed; null when this table's link was already checked, so what the reader set since is never touched.
     */
    reconcileLink: (check: LinkCheck) => Dropped | null
}

/** The tables whose link was checked in this page load, by path and table id; it outlives the table's own mount. */
const checkedLinks = new Set<string>()

const unique = (tokens: readonly string[]): string[] => [...new Set(tokens)]

/** Forgets every checked link, so a test starts from a fresh page load. */
export function forgetCheckedLinks(): void {
    checkedLinks.clear()
}

/**
 * The state of one table. With an id it lives in the query string under `<id>.`-prefixed keys, so two tables on a page
 * do not collide and other parameters are kept; every change pushes a history entry and clears the hash, so the page
 * does not jump back to an anchor. Without an id it is plain component state.
 */
export function useTableUrlState(tableId: string | null, facets: readonly FacetShape[]): TableStateApi {
    const location = useLocation()
    const navigate = useNavigate()
    const [local, setLocal] = useState<TableState>(EMPTY_STATE)
    useEffect(() => settleSearch(location.search), [location.search])
    const shapes = useMemo(() => facets, [facets])
    const fromUrl = useMemo(() => (tableId ? readTableState(location.search, tableId, shapes) : EMPTY_STATE), [location.search, tableId, shapes])
    const state = tableId ? fromUrl : local

    // A setter builds on the state as it is now, not as last rendered: a write that has not rendered yet is in `baseSearch`.
    type Update = (current: TableState) => { next: TableState; replace?: boolean; keepHash?: boolean }
    const apply = useCallback((update: Update) => {
        if (!tableId) { setLocal((current) => update(current).next); return }
        const base = baseSearch(location.search)
        const { next, replace = false, keepHash = false } = update(readTableState(base, tableId, shapes))
        const search = writeTableState(base, tableId, shapes, next)
        recordSearch(location.search, search)
        navigate({ pathname: location.pathname, search, hash: keepHash ? location.hash : "" }, { replace })
    }, [tableId, navigate, location.pathname, location.search, location.hash, shapes])

    const setValues = useCallback((facetId: string, values: string[] | ((current: string[]) => string[])) => apply((current) => {
        const chosen = typeof values === "function" ? values(current.filters[facetId]?.values ?? []) : values
        const filters = { ...current.filters }
        if (chosen.length > 0) filters[facetId] = { values: chosen }
        else delete filters[facetId]
        return { next: { ...current, filters } }
    }), [apply])
    const setSort = useCallback((sort: SortState | null) => apply((current) => ({ next: { ...current, sort } })), [apply])
    const setRange = useCallback((columnId: string, bounds: RangeBounds | null) => apply((current) => {
        const ranges = { ...current.ranges }
        const set = Boolean(bounds) && hasBounds(bounds as RangeBounds)
        if (bounds && set) ranges[columnId] = bounds
        else delete ranges[columnId]
        return { next: { ...current, ranges }, replace: Boolean(current.ranges[columnId]) && set }
    }), [apply])
    const setCovers = useCallback((covers: CoverState | null) => apply((current) => ({ next: { ...current, covers }, replace: Boolean(current.covers) && Boolean(covers) })), [apply])
    const setGroup = useCallback((group: string | null) => apply((current) => ({ next: { ...current, group } })), [apply])
    const setIdentical = useCallback((collapsed: boolean) => apply((current) => ({ next: { ...current, identical: collapsed } })), [apply])
    const setColumns = useCallback((cols: ColumnChoices) => apply((current) => ({ next: { ...current, cols } })), [apply])
    const setUnit = useCallback((unit: string | null) => apply((current) => ({ next: { ...current, unit } })), [apply])
    const clearAll = useCallback((options?: { keepHash?: boolean; replace?: boolean }) => apply((current) => ({
        next: { ...current, filters: {}, ranges: {}, covers: null }, keepHash: options?.keepHash ?? false, replace: options?.replace ?? false,
    })), [apply])
    const reconcileLink = useCallback((check: LinkCheck): Dropped | null => {
        const checkedKey = `${location.pathname}|${tableId ?? ""}`
        if (!tableId || checkedLinks.has(checkedKey)) return null
        let dropped = state.ignored
        let changed = false
        const filters: Record<string, FacetSelection> = {}
        const moved: Record<string, string[]> = {}
        for (const [facetId, selection] of Object.entries(state.filters)) {
            const facet = check.facets[facetId]
            const kept: string[] = []
            let untranslated = false
            for (const value of selection.values) {
                // A value that carries the role an older link read it under is read through the facet's legacy first: it may be a name that also is a token.
                if (!facet || (facet.known.has(value) && !(selection.legacyRole && facet.legacy))) { kept.push(value); continue }
                const translated = facet.legacy?.(value, selection.legacyRole ?? null) ?? []
                if (translated.length > 0) { kept.push(...translated); changed = true; continue }
                const adopted = Object.entries(check.facets).flatMap(([otherId, other]) => (other.adopts === facetId ? [[otherId, other.legacy?.(value, selection.legacyRole ?? null) ?? []] as const] : []))
                const taker = adopted.find(([, tokens]) => tokens.length > 0)
                if (taker) { moved[taker[0]] = [...(moved[taker[0]] ?? []), ...taker[1]]; changed = true }
                else if (check.complete) { dropped += 1; changed = true }
                else { kept.push(value); untranslated = true }
            }
            const values = unique(kept)
            // A value that could not be translated yet keeps the role it was read under, so it means the same on the next pass.
            if (selection.legacyRole && !untranslated) changed = true
            if (values.length > 0) filters[facetId] = { values, ...(untranslated && selection.legacyRole && { legacyRole: selection.legacyRole }) }
        }
        for (const [facetId, tokens] of Object.entries(moved)) {
            const own = filters[facetId]
            filters[facetId] = { ...own, values: unique([...(own?.values ?? []), ...tokens]) }
        }
        let next: TableState = { ...state, filters, ignored: 0 }
        let sortDropped = false
        if (check.complete) {
            const sort = state.sort && !check.sortable.has(state.sort.id) ? null : state.sort
            sortDropped = Boolean(state.sort) && !sort
            next = { ...next, sort }
            const valid = check.valid
            if (valid) {
                const ranges = Object.fromEntries(Object.entries(state.ranges).filter(([id]) => valid.numeric.has(id)))
                dropped += Object.keys(state.ranges).length - Object.keys(ranges).length
                const group = state.group && valid.groups.has(state.group) ? state.group : null
                if (state.group && !group) dropped += 1
                const show = state.cols.show.filter((id) => valid.columns.has(id))
                const hide = state.cols.hide.filter((id) => valid.columns.has(id))
                dropped += state.cols.show.length + state.cols.hide.length - show.length - hide.length
                const unit = state.unit && valid.units.has(state.unit) ? state.unit : null
                if (state.unit && !unit) dropped += 1
                next = { ...next, ranges, group, cols: { show, hide }, unit }
            }
            checkedLinks.add(checkedKey)
        }
        const result: Dropped = check.complete ? { values: dropped, sort: sortDropped } : { values: 0, sort: false }
        if (changed || result.values > 0 || result.sort) apply(() => ({ next, replace: true }))
        return result
    }, [apply, state, location.pathname, tableId])

    return { state, setValues, setSort, setRange, setCovers, setGroup, setIdentical, setColumns, setUnit, clearAll, reconcileLink }
}
