import { useId } from "react"
import "../../compare.css"
import type { LetteredColumn } from "../../domain/speciesCompare"

/**
 * The reader's choice of a record to read differences against. Nothing is chosen until the reader chooses; choosing
 * says nothing about the record.
 */
export function ReferenceControl({ columns, reference, onChange }: {
    columns: readonly LetteredColumn[]
    /** The letter of the reference, or null for none. */
    reference: string | null
    onChange: (letter: string | null) => void
}) {
    const name = useId()
    return (
        <fieldset className="compare-reference">
            <legend>Differences relative to</legend>
            <div className="compare-reference-options">
                <label className="compare-reference-option">
                    <input type="radio" name={name} checked={reference === null} onChange={() => onChange(null)} /> (none)
                </label>
                {columns.map(({ letter }) => (
                    <label key={letter} className="compare-reference-option">
                        <input type="radio" name={name} checked={reference === letter} onChange={() => onChange(letter)} /> {letter}
                    </label>
                ))}
            </div>
            <p className="note compare-reference-note">
                Differences are plain arithmetic between deposited values. Picking a reference does not make it the better record.
            </p>
        </fieldset>
    )
}
