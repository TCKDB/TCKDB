import { Fragment } from "react"
import type { LevelOfTheory } from "../api/scientificSchemas"
import { energyLevelParts } from "../domain/browseRecordSummary"

/**
 * "energy A, B and 1 more" for a browse row. Each level is kept whole, so a line breaks between levels and never
 * inside a basis-set name. Renders nothing when the entry names no level.
 */
export function BrowseEnergyLevels({ levels, more }: { levels: readonly LevelOfTheory[] | null | undefined; more: number | null | undefined }) {
    const parts = energyLevelParts(levels, more)
    if (!parts) return null
    return (
        <span className="browse-entry-levels">
            energy{" "}
            {parts.levels.map((level, index) => (
                <Fragment key={index}>
                    {index > 0 && ", "}
                    <span className="browse-entry-level">{level}</span>
                </Fragment>
            ))}
            {parts.more > 0 && ` and ${parts.more} more`}
        </span>
    )
}
