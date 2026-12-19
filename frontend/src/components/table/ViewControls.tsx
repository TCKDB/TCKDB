import { useId } from "react"
import { ColumnMenu, type ColumnChoice } from "./ColumnMenu"
import { DensityToggle } from "./DensityToggle"
import type { Density } from "./useTableDensity"

export type UnitChoice = { id: string; label: string }

/**
 * How the table is laid out, not which records it holds: group by, collapse of identical records, display unit,
 * the columns shown and the row height. Every control is native and labelled.
 */
export function ViewControls({
    groupings, group, onGroup, collapsible, collapsed, onCollapse, units, unit, onUnit, columns, columnsChanged, onColumn, onColumnsReset, density, onDensity, noun = "records",
}: {
    groupings: readonly { id: string; label: string }[]
    group: string | null
    onGroup: (id: string | null) => void
    collapsible: boolean
    collapsed: boolean
    onCollapse: (collapsed: boolean) => void
    units: readonly UnitChoice[]
    unit: string
    onUnit: (id: string) => void
    columns: readonly ColumnChoice[]
    columnsChanged: boolean
    onColumn: (id: string, visible: boolean) => void
    onColumnsReset: () => void
    /** The row height control; a list of records has no rows to size, so it leaves both out. */
    density?: Density
    onDensity?: (density: Density) => void
    /** What rows are called, plural. */
    noun?: string
}) {
    const base = useId()
    const unitName = useId()
    return (
        <div className="record-table-views">
            {groupings.length > 0 && (
                <div className="record-table-view-field">
                    <label htmlFor={`${base}-group`}>Group by</label>
                    <select id={`${base}-group`} className="record-table-select" value={group ?? ""} onChange={(event) => onGroup(event.target.value === "" ? null : event.target.value)}>
                        <option value="">None</option>
                        {groupings.map((grouping) => <option key={grouping.id} value={grouping.id}>{grouping.label}</option>)}
                    </select>
                </div>
            )}
            {collapsible && (
                <label className="record-table-check">
                    <input type="checkbox" checked={collapsed} onChange={(event) => onCollapse(event.target.checked)} />
                    Collapse identical {noun}
                </label>
            )}
            {units.length > 1 && (
                <fieldset className="record-table-radios">
                    <legend>Unit</legend>
                    {units.map((choice) => (
                        <label key={choice.id} className="record-table-radio">
                            <input type="radio" name={unitName} checked={unit === choice.id} onChange={() => onUnit(choice.id)} />
                            <span className="t-preserve-case">{choice.label}</span>
                        </label>
                    ))}
                </fieldset>
            )}
            {columns.length > 0 && <ColumnMenu columns={columns} changed={columnsChanged} onToggle={onColumn} onReset={onColumnsReset} />}
            {density !== undefined && onDensity && <DensityToggle density={density} onChange={onDensity} />}
        </div>
    )
}
