export type FilterChip = { key: string; text: string; onRemove: () => void }

/**
 * What the filters hide, in words: how many records of how many are shown, one removable chip per ticked value, and
 * Clear all. It states a count and never calls the remaining records better.
 */
export function FilterSummary({ shown, total, chips, droppedCount, onClear }: {
    shown: number
    total: number
    chips: readonly FilterChip[]
    /** Filters from the link that matched no record and were removed. */
    droppedCount: number
    onClear: () => void
}) {
    const dropped = droppedCount > 0 ? `${droppedCount} ${droppedCount === 1 ? "filter" : "filters"} from the link no longer ${droppedCount === 1 ? "applies" : "apply"}.` : null
    if (chips.length === 0 && !dropped) return null
    return (
        <div className="record-table-summary" role="status">
            {chips.length > 0 && (
                <>
                    <span className="record-table-summary-count">Showing {shown} of {total} {total === 1 ? "record" : "records"}</span>
                    {chips.map((chip) => (
                        <button key={chip.key} type="button" className="record-table-chip" aria-label={`Remove filter ${chip.text}`} onClick={chip.onRemove}>
                            <span className="t-preserve-case">{chip.text}</span> <span aria-hidden="true">✕</span>
                        </button>
                    ))}
                    <button type="button" className="record-table-clear" onClick={onClear}>Clear all</button>
                </>
            )}
            {shown === 0 && chips.length > 0 && <span className="record-table-summary-none">No record matches these filters.</span>}
            {dropped && <span className="record-table-summary-dropped">{dropped}</span>}
        </div>
    )
}
