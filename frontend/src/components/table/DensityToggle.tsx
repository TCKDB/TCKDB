import { useId } from "react"
import type { Density } from "./useTableDensity"

/** Comfortable or compact rows: two native radio buttons in one labelled group. */
export function DensityToggle({ density, onChange }: { density: Density; onChange: (density: Density) => void }) {
    const name = useId()
    return (
        <fieldset className="record-table-radios">
            <legend>Row height</legend>
            {(["comfortable", "compact"] as const).map((choice) => (
                <label key={choice} className="record-table-radio">
                    <input type="radio" name={name} checked={density === choice} onChange={() => onChange(choice)} />
                    {choice === "comfortable" ? "Comfortable" : "Compact"}
                </label>
            ))}
        </fieldset>
    )
}
