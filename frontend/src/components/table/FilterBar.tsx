import { useEffect, useId, useRef, useState, type ReactNode } from "react"
import { FacetMenu, type FacetOption } from "./FacetMenu"

/** One facet as the toolbar needs it: what to call it, what it offers and what is ticked. */
export type FacetView = {
    id: string
    label: string
    /** Every option of the facet; the bar lists those with a record under the other filters, those ticked and those it kept when the panel opened. */
    options: readonly FacetOption[]
    /** How many choices are ticked, which is what the button counts. */
    selected: number
    emptyNote?: string
    /** Offered in the "More filters" panel instead of as a button of its own. */
    more?: boolean
}

/**
 * `Filter:` and one button per facet, each opening its panel under the row. A panel is a plain disclosure, not a menu,
 * and it stays open until the reader closes it: its button again, its Done button or Escape (the last two return focus
 * to the button), or by opening another panel of this bar, which takes its place. A click elsewhere on the page or a
 * scroll leaves it open, so a reader choosing several options is not sent back to the start. An option that has no
 * record under the other filters is listed only while ticked, but one unticked in an open panel stays until the panel
 * is opened again, so the box that had focus is not removed from under the reader.
 */
export function FilterBar({ facets, onToggle, more, moreCount = 0 }: {
    facets: readonly FacetView[]
    onToggle: (facetId: string, option: FacetOption) => void
    /** The ranges and coverage filters, and the facets marked `more`; offered under one "More filters" button. */
    more?: ReactNode
    moreCount?: number
}) {
    const [open, setOpen] = useState<string | null>(null)
    const [pinned, setPinned] = useState<ReadonlySet<string>>(new Set())
    const base = useId()
    const focusPanel = useRef(false)
    // The panel sits after the whole row of buttons; opened with the keyboard, focus goes into it rather than past the other buttons.
    useEffect(() => {
        if (open === null || !focusPanel.current) return
        focusPanel.current = false
        document.getElementById(`${base}-${open}-panel`)?.querySelector<HTMLElement>("input")?.focus()
    }, [open, base])
    const listed = (facet: FacetView): FacetOption[] => facet.options.filter((option) => option.count > 0 || option.ticked || pinned.has(`${facet.id}:${option.id}`))
    // What a panel lists when it opens is what it keeps listing while it is open.
    const pin = (shown: readonly FacetView[]) => setPinned(new Set(shown.flatMap((facet) => facet.options
        .filter((option) => option.count > 0 || option.ticked).map((option) => `${facet.id}:${option.id}`))))
    const close = () => {
        const trigger = open === null ? null : document.getElementById(`${base}-${open}`)
        setOpen(null)
        trigger?.focus()
    }
    const buttons = facets.filter((facet) => !facet.more)
    const stacked = facets.filter((facet) => facet.more)
    const shown = buttons.find((facet) => facet.id === open)
    return (
        <div
            className="record-table-filter"
            onKeyDown={(event) => {
                if (event.key !== "Escape" || open === null) return
                event.stopPropagation()
                close()
            }}
        >
            <div className="record-table-filter-row">
                <span className="record-table-filter-label" id={`${base}-label`}>Filter:</span>
                {buttons.map((facet) => (
                    <button
                        key={facet.id}
                        type="button"
                        id={`${base}-${facet.id}`}
                        className="record-table-facet-button"
                        aria-expanded={open === facet.id}
                        aria-controls={open === facet.id ? `${base}-${facet.id}-panel` : undefined}
                        onClick={(event) => {
                            focusPanel.current = event.detail === 0 && open !== facet.id
                            if (open !== facet.id) pin([facet])
                            setOpen(open === facet.id ? null : facet.id)
                        }}
                    >
                        {facet.label}{facet.selected > 0 && <span className="record-table-facet-count"> ({facet.selected})</span>}
                    </button>
                ))}
                {more !== undefined && (
                    <button
                        type="button"
                        id={`${base}-more`}
                        className="record-table-facet-button record-table-more-button"
                        aria-expanded={open === "more"}
                        aria-controls={open === "more" ? `${base}-more-panel` : undefined}
                        onClick={(event) => {
                            focusPanel.current = event.detail === 0 && open !== "more"
                            if (open !== "more") pin(stacked)
                            setOpen(open === "more" ? null : "more")
                        }}
                    >
                        More filters{moreCount > 0 && <span className="record-table-facet-count"> ({moreCount})</span>}
                    </button>
                )}
            </div>
            {open === "more" && more !== undefined && (
                <div id={`${base}-more-panel`} className="facet-panel record-table-more-panel" role="group" aria-label="More filters">
                    {more}
                    {stacked.map((facet) => (
                        <FacetMenu
                            key={facet.id}
                            id={`${base}-${facet.id}-panel`}
                            label={facet.label}
                            options={listed(facet)}
                            emptyNote={facet.emptyNote}
                            onToggle={(option) => onToggle(facet.id, option)}
                        />
                    ))}
                    <button type="button" className="record-table-done" aria-label="Done with more filters" onClick={close}>Done</button>
                </div>
            )}
            {shown && (
                <FacetMenu
                    id={`${base}-${shown.id}-panel`}
                    label={shown.label}
                    options={listed(shown)}
                    emptyNote={shown.emptyNote}
                    onToggle={(option) => onToggle(shown.id, option)}
                    onDone={close}
                />
            )}
        </div>
    )
}
