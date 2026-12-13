import { useEffect, useId, useRef, useState, type ReactNode } from "react"

/**
 * A button that opens a plain disclosure under it, for a toolbar control with more than a click to it. Escape or a
 * click elsewhere closes it, and Escape returns focus to the button.
 */
export function ToolbarPanel({ label, count, buttonClass, children }: {
    label: string
    /** A number shown in brackets after the label, when something inside is switched on. */
    count?: number
    buttonClass: string
    children: ReactNode
}) {
    const [open, setOpen] = useState(false)
    const base = useId()
    const wrapper = useRef<HTMLDivElement | null>(null)
    useEffect(() => {
        if (!open) return undefined
        const away = (event: PointerEvent) => {
            if (wrapper.current && !wrapper.current.contains(event.target as Node)) setOpen(false)
        }
        document.addEventListener("pointerdown", away)
        return () => document.removeEventListener("pointerdown", away)
    }, [open])
    return (
        <div
            ref={wrapper}
            className="record-table-panel-wrap"
            onKeyDown={(event) => {
                if (event.key !== "Escape" || !open) return
                event.stopPropagation()
                setOpen(false)
                document.getElementById(`${base}-button`)?.focus()
            }}
        >
            <button type="button" id={`${base}-button`} className={buttonClass} aria-expanded={open} aria-controls={open ? `${base}-panel` : undefined} onClick={() => setOpen(!open)}>
                {label}{count !== undefined && count > 0 && <span className="record-table-facet-count"> ({count})</span>}
            </button>
            {open && <div id={`${base}-panel`} className="facet-panel record-table-view-panel" role="group" aria-label={label}>{children}</div>}
        </div>
    )
}
