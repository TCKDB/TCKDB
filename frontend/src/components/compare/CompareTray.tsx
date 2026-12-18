import { useLayoutEffect, useRef } from "react"
import { Link } from "react-router-dom"
import "../../compare.css"
import { EMPTY_COMPARE_STATE, MAX_SELECTED, writeCompareState, type CompareKind } from "../../domain/compareState"

/** What the reader ticked of one kind: the refs in the order ticked, and the words naming those records. */
export type TrayKind = { kind: CompareKind; refs: readonly string[]; names: string }

const KIND_WORD: Readonly<Record<CompareKind, string>> = { thermo: "thermo", statmech: "statmech" }
const HEIGHT_VAR = "--compare-tray-height"
const CLEARANCE_PX = 8

/**
 * The bar that says which records are ticked on a page that lists them, and links to the molecule's compare page with
 * those records chosen, one link per kind that has two or more. It sticks to the bottom of the viewport while its
 * section is on screen and rests at the section's end, so it never sits over what follows. Its height is published as
 * `--compare-tray-height`, so a focused control scrolls clear of it. Nothing is chosen for the reader: the links
 * carry exactly the records ticked, in the order ticked. A status line is always present, so that a screen reader
 * hears the bar appear.
 */
export function CompareTray({ speciesRef, kinds, onClear }: { speciesRef: string; kinds: readonly TrayKind[]; onClear: () => void }) {
    const active = kinds.filter((entry) => entry.refs.length > 0)
    const total = active.reduce((sum, entry) => sum + entry.refs.length, 0)
    const bar = useRef<HTMLElement | null>(null)
    const shown = active.length > 0
    useLayoutEffect(() => {
        const node = bar.current
        if (!node) return
        const root = document.documentElement
        const publish = () => root.style.setProperty(HEIGHT_VAR, `${node.getBoundingClientRect().height}px`)
        publish()
        const watch = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(publish)
        watch?.observe(node)
        // A control that takes focus under the bar (or the phone's tab bar) is scrolled up clear of it.
        const clearOfBar = (event: FocusEvent) => {
            const target = event.target
            if (!(target instanceof HTMLElement) || node.contains(target)) return
            const tabs = document.querySelector<HTMLElement>(".tab-bar")
            const covered = Math.min(node.getBoundingClientRect().top, tabs && tabs.getClientRects().length > 0 ? tabs.getBoundingClientRect().top : Infinity)
            const box = target.getBoundingClientRect()
            if (box.bottom <= covered) return
            window.scrollBy({ top: Math.max(0, Math.min(box.bottom - covered + CLEARANCE_PX, box.top)), behavior: "instant" })
        }
        document.addEventListener("focusin", clearOfBar)
        return () => { document.removeEventListener("focusin", clearOfBar); watch?.disconnect(); root.style.removeProperty(HEIGHT_VAR) }
    }, [shown])
    const words = active.map((entry) => entry.names).join(" · ")
    return (
        <>
            <p role="status" className="compare-visually-hidden">
                {shown ? `${total} selected: ${words}. The Compare bar is at the end of the table.` : ""}
            </p>
            {shown && (
                <section className="compare-tray" aria-label="Records chosen for comparison" ref={bar}>
                    <p className="compare-tray-text">{total} selected: {words}</p>
                    <div className="compare-tray-actions">
                        {active.filter((entry) => entry.refs.length >= 2).map((entry) => (
                            <Link
                                key={entry.kind}
                                className="compare-tray-link"
                                to={`/species/${speciesRef}/compare${writeCompareState("", { ...EMPTY_COMPARE_STATE, kind: entry.kind, explicit: true, ids: entry.refs.slice(0, MAX_SELECTED) }, "thermo")}`}
                            >
                                Compare {entry.refs.length} {KIND_WORD[entry.kind]} records
                            </Link>
                        ))}
                        <button type="button" className="compare-tray-clear" onClick={onClear}>Clear</button>
                    </div>
                </section>
            )}
        </>
    )
}
