import { Link } from "react-router-dom"
import "../../compare.css"
import { MAX_SELECTED, writeCompareState, type CompareKind } from "../../domain/compareState"

/** What the reader ticked of one kind: the refs in the order ticked, and the words naming those records. */
export type TrayKind = { kind: CompareKind; refs: readonly string[]; names: string }

const KIND_WORD: Readonly<Record<CompareKind, string>> = { thermo: "thermo", statmech: "statmech" }

/**
 * The bar at the bottom of the viewport that says which records are ticked on a page that lists them, and links to the
 * molecule's compare page with those records chosen, one link per kind that has two or more. Nothing is chosen for
 * the reader: the links carry exactly the records ticked, in the order ticked.
 */
export function CompareTray({ speciesRef, kinds, onClear }: { speciesRef: string; kinds: readonly TrayKind[]; onClear: () => void }) {
    const active = kinds.filter((entry) => entry.refs.length > 0)
    if (active.length === 0) return null
    const total = active.reduce((sum, entry) => sum + entry.refs.length, 0)
    return (
        <section className="compare-tray" aria-label="Records chosen for comparison">
            <p className="compare-tray-text">{total} selected: {active.map((entry) => entry.names).join(" · ")}</p>
            <div className="compare-tray-actions">
                {active.filter((entry) => entry.refs.length >= 2).map((entry) => (
                    <Link
                        key={entry.kind}
                        className="compare-tray-link"
                        to={`/species/${speciesRef}/compare${writeCompareState("", { kind: entry.kind, ids: entry.refs.slice(0, MAX_SELECTED), ref: null }, "thermo")}`}
                    >
                        Compare {entry.refs.length} {KIND_WORD[entry.kind]} records
                    </Link>
                ))}
                <button type="button" className="compare-tray-clear" onClick={onClear}>Clear</button>
            </div>
        </section>
    )
}
