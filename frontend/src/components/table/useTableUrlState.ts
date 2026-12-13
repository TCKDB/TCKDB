import { useCallback, useMemo, useState } from "react"
import { useLocation, useNavigate } from "react-router-dom"
import { baseSearch, recordSearch } from "./pendingSearch"

export type FacetSelection = { role: string; values: string[] }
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
    /** Values the link carried that could not be read at all; reported once by `dropStale`. */
    ignored: number
}

/** What the URL needs to know about a facet: its id and the roles it can be read under. */
export type FacetShape = { id: string; roles?: readonly string[]; defaultRole?: string }

const defaultRoleOf = (facet: FacetShape): string => facet.defaultRole ?? facet.roles?.[0] ?? ""

export const EMPTY_STATE: TableState = {
    filters: {}, sort: null, ranges: {}, covers: null, group: null, identical: true, cols: { show: [], hide: [] }, unit: null, ignored: 0,
}

/** Names a table's own keys take, so no column or facet may share one. */
export const RESERVED_KEYS = ["status", "level", "program", "tool", "sort", "group", "identical", "cols", "unit", "t"] as const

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

/** The table's state from a query string. Unknown roles fall back to the default; a sort with no direction or a bound that is not a number is ignored. */
export function readTableState(search: string, tableId: string, facets: readonly FacetShape[]): TableState {
    const params = new URLSearchParams(search)
    const filters: Record<string, FacetSelection> = {}
    for (const facet of facets) {
        const values = [...new Set(params.getAll(key(tableId, facet.id)).filter((value) => value !== ""))]
        const asked = params.get(key(tableId, facet.id, "role"))
        const role = asked && facet.roles?.includes(asked) ? asked : defaultRoleOf(facet)
        if (values.length > 0 || role !== defaultRoleOf(facet)) filters[facet.id] = { role, values }
    }
    const sort = /^(.+)\.(asc|desc)$/.exec(params.get(key(tableId, "sort")) ?? "")

    const own = new Set<string>([...RESERVED_KEYS, ...facets.map((facet) => facet.id), ...facets.map((facet) => `${facet.id}.role`)])
    const prefix = `${tableId}.`
    const ranges: Record<string, RangeBounds> = {}
    let ignored = 0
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
        if (selection.role !== defaultRoleOf(facet)) params.set(key(tableId, facet.id, "role"), selection.role)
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

/** What `dropStale` removed: values from a link that no longer apply, and whether a sort on a missing column went too. */
export type Dropped = { values: number; sort: boolean }

/** What a table can actually offer, so a link naming anything else can be dropped. */
export type ValidView = {
    numeric: ReadonlySet<string>
    groups: ReadonlySet<string>
    columns: ReadonlySet<string>
    units: ReadonlySet<string>
}

export type TableStateApi = {
    state: TableState
    setValues: (facetId: string, values: string[]) => void
    setRole: (facetId: string, role: string) => void
    setSort: (sort: SortState | null) => void
    /** A range being typed: the first bound of a column pushes a history entry, later edits replace it. */
    setRange: (columnId: string, bounds: RangeBounds | null) => void
    setCovers: (covers: CoverState | null) => void
    setGroup: (group: string | null) => void
    setIdentical: (collapsed: boolean) => void
    setColumns: (choices: ColumnChoices) => void
    setUnit: (unit: string | null) => void
    /** Clears the filters, ranges and coverage; the sort and the view (group, columns, unit) stay. */
    clearAll: () => void
    /**
     * Removes filter values that match no row, the role of a filter left with none, a sort on a column the table does
     * not have and, when `valid` is given, ranges, groups, columns and units it cannot offer; replaces the history
     * entry and returns how many were removed.
     */
    dropStale: (present: Readonly<Record<string, ReadonlySet<string>>>, sortable: ReadonlySet<string>, valid?: ValidView) => Dropped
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
    const shapes = useMemo(() => facets, [facets])
    const fromUrl = useMemo(() => (tableId ? readTableState(location.search, tableId, shapes) : EMPTY_STATE), [location.search, tableId, shapes])
    const state = tableId ? fromUrl : local

    const commit = useCallback((next: TableState, replace = false) => {
        if (!tableId) { setLocal(next); return }
        const search = writeTableState(baseSearch(location.search), tableId, shapes, next)
        recordSearch(location.search, search)
        navigate({ pathname: location.pathname, search, hash: "" }, { replace })
    }, [tableId, navigate, location.pathname, location.search, shapes])

    const roleOf = useCallback((facetId: string): string => {
        const facet = shapes.find((candidate) => candidate.id === facetId)
        return state.filters[facetId]?.role ?? (facet ? defaultRoleOf(facet) : "")
    }, [shapes, state.filters])

    const setValues = useCallback((facetId: string, values: string[]) => {
        commit({ ...state, filters: { ...state.filters, [facetId]: { role: roleOf(facetId), values } } })
    }, [commit, state, roleOf])
    const setRole = useCallback((facetId: string, role: string) => {
        commit({ ...state, filters: { ...state.filters, [facetId]: { role, values: state.filters[facetId]?.values ?? [] } } })
    }, [commit, state])
    const setSort = useCallback((sort: SortState | null) => commit({ ...state, sort }), [commit, state])
    const setRange = useCallback((columnId: string, bounds: RangeBounds | null) => {
        const ranges = { ...state.ranges }
        if (bounds && hasBounds(bounds)) ranges[columnId] = bounds
        else delete ranges[columnId]
        commit({ ...state, ranges }, Boolean(state.ranges[columnId]) && Boolean(bounds) && hasBounds(bounds as RangeBounds))
    }, [commit, state])
    const setCovers = useCallback((covers: CoverState | null) => commit({ ...state, covers }, Boolean(state.covers) && Boolean(covers)), [commit, state])
    const setGroup = useCallback((group: string | null) => commit({ ...state, group }), [commit, state])
    const setIdentical = useCallback((collapsed: boolean) => commit({ ...state, identical: collapsed }), [commit, state])
    const setColumns = useCallback((cols: ColumnChoices) => commit({ ...state, cols }), [commit, state])
    const setUnit = useCallback((unit: string | null) => commit({ ...state, unit }), [commit, state])
    const clearAll = useCallback(() => commit({ ...state, filters: {}, ranges: {}, covers: null }), [commit, state])
    const dropStale = useCallback((present: Readonly<Record<string, ReadonlySet<string>>>, sortable: ReadonlySet<string>, valid?: ValidView): Dropped => {
        let values = state.ignored
        const filters: Record<string, FacetSelection> = {}
        for (const [facetId, selection] of Object.entries(state.filters)) {
            const kept = selection.values.filter((value) => present[facetId]?.has(value))
            values += selection.values.length - kept.length
            if (kept.length === 0 && selection.values.length > 0) continue
            filters[facetId] = { ...selection, values: kept }
        }
        const sort = state.sort && !sortable.has(state.sort.id) ? null : state.sort
        const sortDropped = Boolean(state.sort) && !sort
        let next: TableState = { ...state, filters, sort, ignored: 0 }
        if (valid) {
            const ranges = Object.fromEntries(Object.entries(state.ranges).filter(([id]) => valid.numeric.has(id)))
            values += Object.keys(state.ranges).length - Object.keys(ranges).length
            const group = state.group && valid.groups.has(state.group) ? state.group : null
            if (state.group && !group) values += 1
            const show = state.cols.show.filter((id) => valid.columns.has(id))
            const hide = state.cols.hide.filter((id) => valid.columns.has(id))
            values += state.cols.show.length + state.cols.hide.length - show.length - hide.length
            const unit = state.unit && valid.units.has(state.unit) ? state.unit : null
            if (state.unit && !unit) values += 1
            next = { ...next, ranges, group, cols: { show, hide }, unit }
        }
        if (values > 0 || sortDropped) commit(next, true)
        return { values, sort: sortDropped }
    }, [commit, state])

    return { state, setValues, setRole, setSort, setRange, setCovers, setGroup, setIdentical, setColumns, setUnit, clearAll, dropStale }
}
