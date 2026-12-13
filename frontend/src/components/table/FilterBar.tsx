import { useEffect, useId, useRef, useState } from "react"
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
}

/**
 * `Filter:` and one button per facet, each opening its panel under the row. A panel is a plain disclosure, not a menu:
 * Escape or a click elsewhere closes it, and Escape returns focus to its button.
 */
export function FilterBar({ facets, onValues, onRole }: {
    facets: readonly FacetView[]
    onValues: (facetId: string, values: string[]) => void
    onRole: (facetId: string, role: string) => void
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
    const shown = facets.find((facet) => facet.id === open)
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
                {facets.map((facet) => (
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
            </div>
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
