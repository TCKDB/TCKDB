import { useId } from "react"
import "../../compare.css"
import type { LetteredSubjects } from "../../domain/compareModel"

/**
 * The reader's choice of a record to read differences against. Nothing is chosen until the reader chooses; choosing
 * says nothing about the record.
 */
export function ReferenceControl({ columns, reference, onChange, ratios = false }: {
    columns: LetteredSubjects
    /** The letter of the reference, or null for none. */
    reference: string | null
    onChange: (letter: string | null) => void
    /** The page forms ratios as well as differences. */
    ratios?: boolean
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
                {ratios ? "Ratios and differences are plain" : "Differences are plain"} arithmetic between deposited values. Picking a reference does not make it the better record.
            </p>
        </fieldset>
    )
}
