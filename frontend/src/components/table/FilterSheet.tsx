import { useEffect, useId, useRef, useState, type ReactNode } from "react"
import { usePinnedOptions } from "./facetListing"
import { FacetMenu, type FacetOption } from "./FacetMenu"
import type { FacetView } from "./FilterBar"

/** A column the reader can sort the list by. */
export type SortChoice = { id: string; header: string }

/** The sort the table keeps, as the select reads and writes it. */
export type SortState = { id: string; desc: boolean } | null

const ARCHIVE_ORDER = "Archive's order"

const sortValue = (sort: SortState): string => (sort ? `${sort.id}.${sort.desc ? "desc" : "asc"}` : "")

/**
 * The toolbar of a list of records: a `Filter` button that opens every facet, range and layout control in one panel,
 * and a `Sort` select. It holds no filter or sort of its own; ticks and choices go through the same callbacks the
 * table's toolbar uses, so the URL and the rows are those of the table. The panel is a plain disclosure in the flow of
 * the page, which stays open until Done, Escape or the button again; the last two return focus to the button. The Done
 * row sticks to the bottom of the screen above the tab bar, so it is in reach however far the panel runs.
 */
export function FilterSheet({ facets, onToggle, more, moreCount = 0, views, count, sortChoices, sort, onSort, sortId }: {
    facets: readonly FacetView[]
    onToggle: (facetId: string, option: FacetOption) => void
    /** The ranges and coverage filters. */
    more?: ReactNode
    moreCount?: number
    /** The layout controls (group by, collapse, unit, columns). */
    views?: ReactNode
    /** How many filters are on, which the button counts. */
    count: number
    /** The columns the list can be sorted by; none, and there is no select. */
    sortChoices: readonly SortChoice[]
    sort: SortState
    onSort: (sort: SortState) => void
    /** The select's id, so the page can return focus to it. */
    sortId: string
}) {
    const [open, setOpen] = useState(false)
    const { listed, pin } = usePinnedOptions()
    const base = useId()
    const buttonId = `${base}-button`
    const hasPanel = facets.length > 0 || more !== undefined || views !== undefined
    const focusPanel = useRef(false)
    // Opened with the keyboard, focus goes into the panel rather than on to the Sort select that sits before it.
    useEffect(() => {
        if (!open || !focusPanel.current) return
        focusPanel.current = false
        document.getElementById(`${base}-panel`)?.querySelector<HTMLElement>("input")?.focus()
    }, [open, base])
    const close = () => {
        setOpen(false)
        document.getElementById(buttonId)?.focus()
    }
    return (
        <div
            className="record-table-sheet"
            onKeyDown={(event) => {
                if (event.key !== "Escape" || !open) return
                event.stopPropagation()
                close()
            }}
        >
            <div className="record-table-sheet-row">
                {hasPanel && (
                    <button
                        type="button"
                        id={buttonId}
                        className="record-table-facet-button record-table-sheet-button"
                        aria-expanded={open}
                        aria-controls={open ? `${base}-panel` : undefined}
                        onClick={(event) => {
                            focusPanel.current = event.detail === 0 && !open
                            if (!open) pin(facets)
                            setOpen(!open)
                        }}
                    >
                        Filter{count > 0 && <span className="record-table-facet-count"> ({count})</span>}
                    </button>
                )}
                {sortChoices.length > 0 && (
                    <div className="record-table-sheet-sort">
                        <label htmlFor={sortId}>Sort</label>
                        <select
                            id={sortId}
                            className="record-table-select"
                            value={sortValue(sort)}
                            onChange={(event) => {
                                const value = event.target.value
                                if (value === "") { onSort(null); return }
                                const at = value.lastIndexOf(".")
                                onSort({ id: value.slice(0, at), desc: value.slice(at + 1) === "desc" })
                            }}
                        >
                            <option value="">{ARCHIVE_ORDER}</option>
                            {sortChoices.flatMap((choice) => [
                                <option key={`${choice.id}.asc`} value={`${choice.id}.asc`}>{choice.header}, ascending</option>,
                                <option key={`${choice.id}.desc`} value={`${choice.id}.desc`}>{choice.header}, descending</option>,
                            ])}
                        </select>
                    </div>
                )}
            </div>
            {open && hasPanel && (
                <div id={`${base}-panel`} className="facet-panel record-table-sheet-panel" role="group" aria-label="Filters">
                    {facets.filter((facet) => !facet.more).map((facet) => (
                        <FacetMenu
                            key={facet.id}
                            id={`${base}-${facet.id}-panel`}
                            label={facet.label}
                            options={listed(facet)}
                            emptyNote={facet.emptyNote}
                            onToggle={(option) => onToggle(facet.id, option)}
                        />
                    ))}
                    {(more !== undefined || facets.some((facet) => facet.more)) && (
                        <div className="record-table-sheet-more" role="group" aria-label={`More filters${moreCount > 0 ? ` (${moreCount})` : ""}`}>
                            {more}
                            {facets.filter((facet) => facet.more).map((facet) => (
                                <FacetMenu
                                    key={facet.id}
                                    id={`${base}-${facet.id}-panel`}
                                    label={facet.label}
                                    options={listed(facet)}
                                    emptyNote={facet.emptyNote}
                                    onToggle={(option) => onToggle(facet.id, option)}
                                />
                            ))}
                        </div>
                    )}
                    {views}
                    <div className="record-table-sheet-done">
                        <button type="button" className="record-table-done" aria-label="Done with filters" onClick={close}>Done</button>
                    </div>
                </div>
            )}
        </div>
    )
}
