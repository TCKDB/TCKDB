/** One choice of a facet's panel: how many records have it under the other filters, and whether it is ticked. */
export type FacetOption = {
    id: string; tokens: readonly string[]; label: string; count: number; ticked: boolean
    /** Records have it, but a filter of another facet excludes it (a version of a program that is not ticked). */
    ruledOut?: boolean
}

/**
 * The panel of one facet: a checkbox per option present in the table, each with how many records have it under the
 * other active filters. An option no record has is not listed; a ticked one stays so it can be unticked, and says
 * so in words. Ticking two options keeps records with either. The panel stays open until the reader closes it:
 * `onDone` is its Done button, which a panel inside another panel leaves out.
 */
export function FacetMenu({ id, label, options, emptyNote, onToggle, onDone }: {
    id: string
    label: string
    options: readonly FacetOption[]
    emptyNote?: string
    /** Flips the option from its state now, not from the box the reader saw, so quick clicks add up. */
    onToggle: (option: FacetOption) => void
    onDone?: () => void
}) {
    return (
        <div id={id} className="facet-panel" role="group" aria-label={`${label} filter`}>
            <fieldset className="facet-values">
                <legend>{label}</legend>
                {options.length === 0
                    ? <p className="note">{emptyNote ?? "No values to filter on."}</p>
                    : options.map((option) => (
                        <label key={option.id} className="facet-choice">
                            <input type="checkbox" checked={option.ticked} onChange={() => onToggle(option)} />
                            <span className="facet-choice-label t-preserve-case">{option.label} ({option.ruledOut ? "ruled out by the other filters" : option.count > 0 ? option.count : "none with the other filters"})</span>
                        </label>
                    ))}
            </fieldset>
            {onDone && <button type="button" className="record-table-done" aria-label={`Done with ${label} filter`} onClick={onDone}>Done</button>}
        </div>
    )
}
