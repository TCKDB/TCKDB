import { useEffect, useId, useRef, useState, type ReactNode } from "react"
import { FacetMenu, type FacetOption } from "./FacetMenu"
import type { FacetRole } from "./columns"

/** One facet as the toolbar needs it: what to call it, what it offers and what is ticked. */
export type FacetView = {
    id: string
    label: string
    roles?: readonly FacetRole[]
    role: string
    options: readonly FacetOption[]
    selected: readonly string[]
    emptyNote?: string
    /** Offered in the "More filters" panel instead of as a button of its own. */
    more?: boolean
}

/**
 * `Filter:` and one button per facet, each opening its panel under the row. A panel is a plain disclosure, not a menu:
 * Escape or a click elsewhere closes it, and Escape returns focus to its button.
 */
export function FilterBar({ facets, onValues, onRole, more, moreCount = 0 }: {
    facets: readonly FacetView[]
    onValues: (facetId: string, values: string[]) => void
    onRole: (facetId: string, role: string) => void
    /** The ranges and coverage filters, and the facets marked `more`; offered under one "More filters" button. */
    more?: ReactNode
    moreCount?: number
}) {
    const [open, setOpen] = useState<string | null>(null)
    const base = useId()
    const wrapper = useRef<HTMLDivElement | null>(null)
    const focusPanel = useRef(false)
    useEffect(() => {
        if (open === null) return undefined
        const away = (event: PointerEvent) => {
            if (wrapper.current && !wrapper.current.contains(event.target as Node)) setOpen(null)
        }
        document.addEventListener("pointerdown", away)
        return () => document.removeEventListener("pointerdown", away)
    }, [open])
    // The panel sits after the whole row of buttons; opened with the keyboard, focus goes into it rather than past the other buttons.
    useEffect(() => {
        if (open === null || !focusPanel.current) return
        focusPanel.current = false
        document.getElementById(`${base}-${open}-panel`)?.querySelector<HTMLElement>("input")?.focus()
    }, [open, base])
    const buttons = facets.filter((facet) => !facet.more)
    const stacked = facets.filter((facet) => facet.more)
    const shown = buttons.find((facet) => facet.id === open)
    return (
        <div
            ref={wrapper}
            className="record-table-filter"
            onKeyDown={(event) => {
                if (event.key !== "Escape" || open === null) return
                event.stopPropagation()
                const trigger = document.getElementById(`${base}-${open}`)
                setOpen(null)
                trigger?.focus()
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
                            setOpen(open === facet.id ? null : facet.id)
                        }}
                    >
                        {facet.label}{facet.selected.length > 0 && <span className="record-table-facet-count"> ({facet.selected.length})</span>}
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
                            roles={facet.roles}
                            role={facet.role}
                            options={facet.options}
                            selected={facet.selected}
                            emptyNote={facet.emptyNote}
                            onRole={(role) => onRole(facet.id, role)}
                            onToggle={(value, checked) => onValues(facet.id, checked ? [...facet.selected, value] : facet.selected.filter((candidate) => candidate !== value))}
                        />
                    ))}
                </div>
            )}
            {shown && (
                <FacetMenu
                    id={`${base}-${shown.id}-panel`}
                    label={shown.label}
                    roles={shown.roles}
                    role={shown.role}
                    options={shown.options}
                    selected={shown.selected}
                    emptyNote={shown.emptyNote}
                    onRole={(role) => onRole(shown.id, role)}
                    onToggle={(value, checked) => onValues(shown.id, checked ? [...shown.selected, value] : shown.selected.filter((candidate) => candidate !== value))}
                />
            )}
        </div>
    )
}
