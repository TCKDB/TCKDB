import type { EntryNumbers } from "../api/entryNumbersApi"

/** The reaction entries the bare notice links by name; any more are counted. */
export const BARE_NOTICE_REACTIONS = 5

/** Whether the archive's availability flags say an entry holds nothing: no shapes, no records, no calculations. */
export function isBareAvailability(availability: {
    has_conformers: boolean
    has_thermo: boolean
    has_statmech: boolean
    has_transport: boolean
    calculation_count: number
}): boolean {
    return !availability.has_conformers && !availability.has_thermo && !availability.has_statmech && !availability.has_transport
        && availability.calculation_count === 0
}

/**
 * Whether the numbers of an entry prove it empty: every list read to its end holds nothing and none left records out
 * behind the reference-tier wall. The availability flags alone cannot say so, as they leave reference records out.
 */
export function numbersProveBare(numbers: EntryNumbers): boolean {
    return [numbers.thermo, numbers.statmech, numbers.transport].every((list) => list.total === 0 && list.records.length === 0 && !list.referenceNotShown)
}

/** "It is named in 1 reaction entry." / "It is named in 7 reaction entries."; empty when no reaction names it. */
export function namedInText(total: number): string {
    if (total <= 0) return ""
    return `It is named in ${total} reaction ${total === 1 ? "entry" : "entries"}.`
}
