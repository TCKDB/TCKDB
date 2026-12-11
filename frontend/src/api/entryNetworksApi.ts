import { z } from "zod"
import type { NeighbourProbe } from "./neighbourApi"
import { recordReviewSchema } from "./scientificSchemas"

/** One row of `networks/search`: the identity block and the counts. The network's own name and description are never read. */
const networkRowSchema = z.object({
    network: z.object({
        network_ref: z.string(),
        surface_key: z.string().nullish(),
        review: recordReviewSchema,
    }).passthrough(),
    evidence_summary: z.object({
        species_count: z.number(),
        reaction_count: z.number(),
        channel_count: z.number(),
        solve_count: z.number(),
    }).passthrough(),
}).passthrough()

export type EntryNetwork = {
    networkRef: string
    /** `<Hill formula>.q<charge>` of the network's states, as the archive derives it. */
    surfaceKey: string | null
    review: string
    species: number
    reactions: number
    channels: number
    solves: number
}

/** The networks a species entry is part of, from the rows of the networks probe; `null` when a row is not the shape this build reads. */
export function parseEntryNetworks(probe: NeighbourProbe): { networks: EntryNetwork[]; total: number } | null {
    const networks: EntryNetwork[] = []
    for (const row of probe.rows) {
        const parsed = networkRowSchema.safeParse(row)
        if (!parsed.success) return null
        const { network, evidence_summary: counts } = parsed.data
        networks.push({
            networkRef: network.network_ref,
            surfaceKey: network.surface_key ?? null,
            review: network.review.status,
            species: counts.species_count,
            reactions: counts.reaction_count,
            channels: counts.channel_count,
            solves: counts.solve_count,
        })
    }
    return { networks, total: probe.total }
}
