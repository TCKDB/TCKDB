import type { HiddenByDefault } from "./listEnvelope"

/** The review statuses a default read leaves out and a link can still point at. */
export type HiddenStatus = "rejected" | "deprecated"

const LIFT_PARAM: Record<HiddenStatus, string> = {
    rejected: "include_rejected",
    deprecated: "include_deprecated",
}

type Read<T> = (lift: URLSearchParams) => Promise<{ found: T | null; hidden: HiddenByDefault | null | undefined }>

/**
 * Reads a record by its reference through a read that hides rejected and deprecated records by default.
 *
 * When that read finds nothing but its own `hidden_by_default` counts say records were left out, it reads once more with
 * exactly the include flags for the counted statuses (`lift` carries them; the caller adds them to its request). So a link
 * to a rejected or deprecated record lands on it, and `null` means the reference is not there, or is withheld on purpose.
 * `revealed` names the statuses the second read had to lift; it is empty when the first read found the record.
 */
export async function readWithHiddenFallback<T>(read: Read<T>): Promise<{ found: T; revealed: HiddenStatus[] } | null> {
    const first = await read(new URLSearchParams())
    if (first.found !== null) return { found: first.found, revealed: [] }
    const revealed = (Object.keys(LIFT_PARAM) as HiddenStatus[]).filter((status) => (first.hidden?.counts[status] ?? 0) > 0)
    if (revealed.length === 0) return null
    const lift = new URLSearchParams(revealed.map((status) => [LIFT_PARAM[status], "true"]))
    const second = await read(lift)
    return second.found === null ? null : { found: second.found, revealed }
}
