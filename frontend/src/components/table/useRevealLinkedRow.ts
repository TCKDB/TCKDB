import { useEffect, useMemo, useRef } from "react"
import { useLocation } from "react-router-dom"
import { useAnnounce } from "../../hooks/useAnnounce"
import { useTableUrlState } from "./useTableUrlState"

/**
 * A link to a row of a filtered table (`#<row id>`) lands on it even when the filters hide it: the filters are
 * cleared, the link stays, and the page scrolls to the row once it is drawn. It acts only on a link that names one of
 * `rowIds`, only when the row is not already on the page, and only when this table has a filter to clear. The filters
 * are cleared in place of the history entry that carried them, so Back never returns to the link that hides its own
 * target, and the clearing is announced with the row's name from `nameOf`.
 */
export function useRevealLinkedRow(
    tableId: string, facets: readonly string[], rowIds: ReadonlySet<string>, nameOf: (rowId: string) => string = (rowId) => rowId,
): void {
    const location = useLocation()
    const announce = useAnnounce()
    const shapes = useMemo(() => facets.map((id) => ({ id })), [facets])
    const url = useTableUrlState(tableId, shapes)
    const filtered = Object.keys(url.state.filters).length > 0 || Object.keys(url.state.ranges).length > 0 || url.state.covers !== null
    const waiting = useRef<string | null>(null)
    const handled = useRef("")

    useEffect(() => {
        const id = decodeURIComponent(location.hash.slice(1))
        const token = `${location.key}:${location.hash}`
        if (!id || !rowIds.has(id) || handled.current === token) return
        if (document.getElementById(id)) { handled.current = token; return }
        if (!filtered) return
        handled.current = token
        waiting.current = id
        url.clearAll({ keepHash: true, replace: true })
    // The state read here is the state being changed; `handled` stops a second pass.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [location.key, location.hash, filtered])

    // Once the row is drawn, scroll to it and move focus there.
    useEffect(() => {
        const id = waiting.current
        if (!id) return
        const row = document.getElementById(id)
        if (!row) return
        waiting.current = null
        // After the table has said how many records are shown, so this is what the reader hears last.
        announce(`Filters cleared to show ${nameOf(id)}`)
        if (!row.hasAttribute("tabindex")) row.setAttribute("tabindex", "-1")
        row.focus({ preventScroll: true })
        row.scrollIntoView?.({ block: "start" })
    })
}
