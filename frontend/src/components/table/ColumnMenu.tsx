import { ToolbarPanel } from "./ToolbarPanel"

export type ColumnChoice = { id: string; label: string; visible: boolean }

/** A checkbox per column the reader may hide, and a way back to the default set. Record and Method are not offered. */
export function ColumnMenu({ columns, changed, onToggle, onReset }: {
    columns: readonly ColumnChoice[]
    /** Some column differs from the default set. */
    changed: boolean
    onToggle: (id: string, visible: boolean) => void
    onReset: () => void
}) {
    return (
        <ToolbarPanel label="Columns" buttonClass="record-table-columns-button">
            <fieldset className="facet-values">
                <legend>Columns shown</legend>
                {columns.map((column) => (
                    <label key={column.id} className="facet-choice">
                        <input type="checkbox" checked={column.visible} onChange={(event) => onToggle(column.id, event.target.checked)} />
                        <span className="facet-choice-label t-preserve-case">{column.label}</span>
                    </label>
                ))}
            </fieldset>
            <button type="button" className="record-table-clear" disabled={!changed} onClick={onReset}>Reset to default</button>
        </ToolbarPanel>
    )
}
