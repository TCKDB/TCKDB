import { useCallback, useMemo, useState } from "react"
import { useLocation, useNavigate } from "react-router-dom"
import { baseSearch, recordSearch } from "./pendingSearch"

export type FacetSelection = { role: string; values: string[] }
export type SortState = { id: string; desc: boolean }
export type TableState = { filters: Record<string, FacetSelection>; sort: SortState | null }

/** What the URL needs to know about a facet: its id and the roles it can be read under. */
export type FacetShape = { id: string; roles?: readonly string[]; defaultRole?: string }

const defaultRoleOf = (facet: FacetShape): string => facet.defaultRole ?? facet.roles?.[0] ?? ""

export const EMPTY_STATE: TableState = { filters: {}, sort: null }

const key = (tableId: string, ...parts: string[]) => [tableId, ...parts].join(".")

/** The table's state from a query string. Unknown roles fall back to the default; a sort with no direction is ignored. */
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
    return { filters, sort: sort ? { id: sort[1], desc: sort[2] === "desc" } : null }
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
    if (state.sort) params.set(key(tableId, "sort"), `${state.sort.id}.${state.sort.desc ? "desc" : "asc"}`)
    const text = params.toString()
    return text ? `?${text}` : ""
}

/** What `dropStale` removed: filter values that match no row, and whether a sort on a missing column went too. */
export type Dropped = { values: number; sort: boolean }

export type TableStateApi = {
    state: TableState
    setValues: (facetId: string, values: string[]) => void
    setRole: (facetId: string, role: string) => void
    setSort: (sort: SortState | null) => void
    clearAll: () => void
    /**
     * Removes filter values that match no row, the role of a filter left with none, and a sort on a column the table
     * does not have; replaces the history entry and returns what was removed.
     */
    dropStale: (present: Readonly<Record<string, ReadonlySet<string>>>, sortable: ReadonlySet<string>) => Dropped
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
    const clearAll = useCallback(() => commit({ filters: {}, sort: state.sort }), [commit, state.sort])
    const dropStale = useCallback((present: Readonly<Record<string, ReadonlySet<string>>>, sortable: ReadonlySet<string>): Dropped => {
        let values = 0
        const filters: Record<string, FacetSelection> = {}
        for (const [facetId, selection] of Object.entries(state.filters)) {
            const kept = selection.values.filter((value) => present[facetId]?.has(value))
            values += selection.values.length - kept.length
            if (kept.length === 0 && selection.values.length > 0) continue
            filters[facetId] = { ...selection, values: kept }
        }
        const sort = state.sort && !sortable.has(state.sort.id) ? null : state.sort
        const sortDropped = Boolean(state.sort) && !sort
        if (values > 0 || sortDropped) commit({ filters, sort }, true)
        return { values, sort: sortDropped }
    }, [commit, state])

    return { state, setValues, setRole, setSort, clearAll, dropStale }
}
