import {
    scientificSpeciesSearchSchema,
    type ScientificSpeciesRecord,
} from "./scientificSpeciesSchemas"
import type { HiddenByDefault } from "./listEnvelope"
import { readWithHiddenFallback, type HiddenStatus } from "./hiddenByDefaultFallback"
import { parseScientificResponse, requestScientificJson } from "./scientificTransport"

/**
 * The species record, plus what the archive said about the entries it left out of it: `entriesHiddenByDefault` is the
 * server's own count of rejected / deprecated entries the default visibility did not list (`null` when it hid none or
 * made no statement), so a species with unlisted entries is not shown as if it had only the ones below.
 */
export type SpeciesOverview = ScientificSpeciesRecord & {
    entriesHiddenByDefault: HiddenByDefault | null
    /** The statuses the default read left every entry out for, so the molecule was read back with them lifted. */
    revealed: HiddenStatus[]
}

export async function loadSpeciesOverview(
    speciesRef: string,
    signal?: AbortSignal,
): Promise<SpeciesOverview | null> {
    const answers: { record: ScientificSpeciesRecord | null; echo: HiddenByDefault | null }[] = []
    const result = await readWithHiddenFallback(async (lift) => {
        const query = new URLSearchParams({ species_ref: speciesRef, limit: "1" })
        for (const [name, value] of lift) query.set(name, value)
        const payload = await requestScientificJson(`/api/v1/scientific/species/search?${query}`, signal)
        const response = parseScientificResponse(scientificSpeciesSearchSchema, payload, "species")
        const record = response.records.find((candidate) => candidate.species_ref === speciesRef) ?? null
        const echo = response.request?.hidden_by_default ?? null
        answers.push({ record, echo })
        // A molecule whose every entry is hidden comes back listed with no entries: the lookup that lifts them is the answer.
        return { found: record && record.entries.length > 0 ? record : null, hidden: echo }
    })
    if (result) return { ...result.found, entriesHiddenByDefault: answers[answers.length - 1].echo, revealed: result.revealed }
    const [first] = answers
    return first.record ? { ...first.record, entriesHiddenByDefault: first.echo, revealed: [] } : null
}
