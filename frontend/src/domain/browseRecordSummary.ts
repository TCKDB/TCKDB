import type { LevelOfTheory } from "../api/scientificSchemas"
import { inlineQualifiers, levelLine } from "./levelLabel"
import { displayLevel } from "./methodSummary"

/**
 * What a browse row says about the records of an entry: how many of each kind it holds and the energy levels they
 * stand at. Both are plain statements of what is there; neither ranks a level or calls one better.
 */

/** "2 thermo · 1 statmech": each kind with a count above zero, in the order given; `null` when nothing is left. */
export function recordCountsText(counts: ReadonlyArray<readonly [label: string, count: number | null | undefined]>): string | null {
    const present = counts.filter(([, count]) => typeof count === "number" && count > 0)
    return present.length > 0 ? present.map(([label, count]) => `${count} ${label}`).join(" · ") : null
}

/** The levels of an entry as printed, one string each, and how many more the entry holds; `null` with none to name. */
export function energyLevelParts(
    levels: readonly LevelOfTheory[] | null | undefined,
    more: number | null | undefined,
): { levels: string[]; more: number } | null {
    if (!levels || levels.length === 0) return null
    const printed = levels.map(displayLevel)
    const inline = inlineQualifiers(printed)
    return { levels: printed.map((level) => levelLine(level, inline)), more: typeof more === "number" && more > 0 ? more : 0 }
}

/**
 * "A, B and 1 more": the levels as the server listed them (catalogue spelling, a composite level under its scheme's
 * name, the qualifier that tells two otherwise alike levels apart), then how many more the entry holds.
 * `null` when there is no level to name.
 */
export function energyLevelsText(levels: readonly LevelOfTheory[] | null | undefined, more: number | null | undefined): string | null {
    const parts = energyLevelParts(levels, more)
    if (!parts) return null
    const text = parts.levels.join(", ")
    return parts.more > 0 ? `${text} and ${parts.more} more` : text
}
