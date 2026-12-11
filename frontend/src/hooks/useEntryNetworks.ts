import { useMemo } from "react"
import { parseEntryNetworks, type EntryNetwork } from "../api/entryNetworksApi"
import { loadNetworkProbe } from "../api/neighbourApi"
import { useLoaded } from "./useLoaded"

export type EntryNetworksState =
    | { status: "loading" | "failed" }
    | { status: "rate-limited"; retryAfterSeconds: number }
    | { status: "ready"; networks: EntryNetwork[]; total: number }

/** The networks one species entry is part of. It asks through the networks probe's own loader, so the relationship map and this read share one request. */
export function useEntryNetworks(entryRef: string): EntryNetworksState {
    const read = useLoaded(loadNetworkProbe, entryRef)
    return useMemo((): EntryNetworksState => {
        if (read.status === "rate-limited") return read
        if (read.status !== "ready") return { status: read.status === "failed" ? "failed" : "loading" }
        const parsed = parseEntryNetworks(read.data)
        return parsed ? { status: "ready", ...parsed } : { status: "failed" }
    }, [read])
}
