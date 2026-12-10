import { useContext, useRef, type ReactNode } from "react"
import { useOverflows } from "../hooks/useOverflows"
import { TableRegionOwnerContext } from "./tableRegionOwnerContext"

/**
 * The sideways scroller around a wide table. While its content overflows it is a labelled, keyboard-focusable region,
 * so the clipped columns can be reached without a pointer; `always` keeps it one either way.
 */
export function TableScroll({ label, className, always = false, children }: {
    /** Names the region; use the wrapped table's own name. */
    label: string
    className?: string
    always?: boolean
    children: ReactNode
}) {
    const ref = useRef<HTMLDivElement | null>(null)
    const overflows = useOverflows(ref)
    const owner = useContext(TableRegionOwnerContext)
    const name = owner ? `${label}, ${owner}` : label
    const focusable = always || overflows
    return (
        <div
            ref={ref}
            className={className ? `table-scroll ${className}` : "table-scroll"}
            {...(focusable ? { tabIndex: 0, role: "region", "aria-label": name } : {})}
        >
            {children}
        </div>
    )
}
