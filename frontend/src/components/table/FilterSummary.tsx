import type { Dropped } from "./useTableUrlState"

/** What a count names, singular and plural. */
export type Noun = { one: string; many: string }
export const RECORDS: Noun = { one: "record", many: "records" }

export type FilterChip = { key: string; text: string; onRemove: () => void }

/** One removable chip per ticked option, and Clear all. */
export function FilterChips({ chips, onClear }: { chips: readonly FilterChip[]; onClear: () => void }) {
    return (
        <>
            {chips.map((chip) => (
                <button key={chip.key} type="button" className="record-table-chip" aria-label={`Remove filter ${chip.text}`} onClick={chip.onRemove}>
                    <span className="t-preserve-case">{chip.text}</span> <span aria-hidden="true">✕</span>
                </button>
            ))}
            <button type="button" className="record-table-clear" onClick={onClear}>Clear all</button>
        </>
    )
}

/**
 * What the filters hide, in words: how many records of how many are shown, one removable chip per ticked option, and
 * Clear all. It states a count and never calls the remaining records better. When no record is left the chips and
 * Clear all move into the table (`empty`), so there is one of each. The change is spoken once, by the page's
 * announcer, so this block is not a live region of its own.
 */
export function FilterSummary({ shown, total, chips, dropped, note, empty = false, noun = RECORDS, onClear }: {
    shown: number
    total: number
    chips: readonly FilterChip[]
    /** What the link asked for that did not apply and was removed. */
    dropped: Dropped
    /** Said after the chips: what a filter does to records it cannot judge. */
    note?: string
    /** No record is shown, so the table holds the chips and Clear all. */
    empty?: boolean
    /** What is counted, when it is not records. */
    noun?: Noun
    onClear: () => void
}) {
    const notes = [
        dropped.values > 0 ? `${dropped.values} ${dropped.values === 1 ? "setting" : "settings"} from the link no longer ${dropped.values === 1 ? "applies" : "apply"}.` : null,
        dropped.sort ? "The sort from the link no longer applies." : null,
    ].filter((text): text is string => text !== null)
    if (chips.length === 0 && notes.length === 0) return null
    return (
        <div className="record-table-summary">
            {chips.length > 0 && (
                <>
                    <span className="record-table-summary-count">Showing {shown} of {total} {total === 1 ? noun.one : noun.many}</span>
                    {!empty && <FilterChips chips={chips} onClear={onClear} />}
                </>
            )}
            {note && <span className="record-table-summary-note">{note}</span>}
            {notes.map((note) => <span key={note} className="record-table-summary-dropped">{note}</span>)}
        </div>
    )
}
