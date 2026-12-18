import { useMemo } from "react"
import type { AllPages, WalkControl } from "../api/entryNumbersApi"
import { withServerFilters } from "../api/listFilters"
import { serverFilterParams, type FilterableRow } from "../components/table/serverFilters"
import { useTableUrlState } from "../components/table/useTableUrlState"
import { useWalked } from "./useWalked"

/** What a table reads: the list to draw, the note for a list searched on the server, and the facets the browser keeps. */
export type ServerFilteredList<T> = {
    list: AllPages<T>
    /** Set while the list is the server's answer to the table's filters; the table says so. `total` is the whole list's. */
    server?: { total: number; localOnly: string[] }
    /** The ticked facets the server was not asked, which the table applies to the rows it holds. */
    keptLocal: string[]
}

/**
 * A capped list, filtered where the filters can be asked of the server. When the first walk came back cut short
 * (`unfiltered.capped`) and the table's filters in the URL include some the server answers exactly
 * (`serverFilterParams`), the list is walked again with those parameters in the ref; until that answer is in (or if it
 * fails), the unfiltered rows stay on screen and the table does not claim a server search. A whole list is never walked again: its filters run in the browser. The table keeps
 * applying every filter to the rows it holds, so what the server does not answer is still applied.
 */
export function useServerFilteredWalk<T>({ ref, tableId, facets, unfiltered, rows, load, accepts }: {
    ref: string
    tableId: string
    /** The ids of the table's facets, in the order of its toolbar. */
    facets: readonly string[]
    unfiltered: AllPages<T>
    /** The unfiltered rows, as the mapping reads them. */
    rows: readonly FilterableRow[]
    load: (ref: string, control: WalkControl) => Promise<AllPages<T>>
    accepts: ReadonlySet<string>
}): ServerFilteredList<T> {
    const shapes = useMemo(() => facets.map((id) => ({ id })), [facets])
    const { state } = useTableUrlState(tableId, shapes)
    const ticked = useMemo(() => Object.fromEntries(Object.entries(state.filters).map(([id, selection]) => [id, selection.values])), [state.filters])
    const asked = useMemo(() => (unfiltered.capped ? serverFilterParams(ticked, rows, accepts) : null), [unfiltered.capped, ticked, rows, accepts])
    const filteredRef = asked && Object.keys(asked.params).length > 0 ? withServerFilters(ref, asked.params) : null

    // An empty ref is "no second walk"; the wrapper answers it without a request.
    const walked = useWalked<AllPages<T> | null>(filteredRef ?? "", (walkRef, control) => (walkRef === "" ? Promise.resolve(null) : load(walkRef, control)))
    if (filteredRef !== null && walked.status === "ready" && walked.data) {
        return { list: walked.data, server: { total: unfiltered.total, localOnly: asked?.keptLocal ?? [] }, keptLocal: asked?.keptLocal ?? [] }
    }
    return { list: unfiltered, keptLocal: asked?.keptLocal ?? [] }
}
