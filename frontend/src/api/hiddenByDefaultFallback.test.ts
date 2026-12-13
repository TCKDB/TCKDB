import { describe, expect, it, vi } from "vitest"
import { readWithHiddenFallback } from "./hiddenByDefaultFallback"
import { ScientificRateLimitError } from "./scientificTransport"

const hidden = (counts: Record<string, number>) => ({ counts })

describe("readWithHiddenFallback", () => {
    it("returns the first read and asks once when the record is found", async () => {
        const read = vi.fn<(lift: URLSearchParams) => Promise<{ found: string; hidden: ReturnType<typeof hidden> }>>(
            async () => ({ found: "record", hidden: hidden({ rejected: 3 }) }),
        )
        await expect(readWithHiddenFallback(read)).resolves.toEqual({ found: "record", revealed: [] })
        expect(read).toHaveBeenCalledTimes(1)
        expect(Array.from(read.mock.calls[0][0])).toEqual([])
    })

    it("re-reads with only the rejected flag when the empty read counted rejected records", async () => {
        const read = vi.fn(async (lift: URLSearchParams) => (
            lift.has("include_rejected") ? { found: "record", hidden: null } : { found: null, hidden: hidden({ rejected: 1 }) }
        ))
        await expect(readWithHiddenFallback(read)).resolves.toEqual({ found: "record", revealed: ["rejected"] })
        expect(read).toHaveBeenCalledTimes(2)
        expect(Array.from(read.mock.calls[1][0])).toEqual([["include_rejected", "true"]])
    })

    it("re-reads with only the deprecated flag when only deprecated records were counted", async () => {
        const read = vi.fn(async (lift: URLSearchParams) => (
            lift.has("include_deprecated") ? { found: "record", hidden: null } : { found: null, hidden: hidden({ deprecated: 2 }) }
        ))
        await expect(readWithHiddenFallback(read)).resolves.toEqual({ found: "record", revealed: ["deprecated"] })
        expect(Array.from(read.mock.calls[1][0])).toEqual([["include_deprecated", "true"]])
    })

    it("lifts both statuses when both were counted", async () => {
        const read = vi.fn(async (lift: URLSearchParams) => (
            lift.size > 0 ? { found: "record", hidden: null } : { found: null, hidden: hidden({ rejected: 1, deprecated: 1 }) }
        ))
        await expect(readWithHiddenFallback(read)).resolves.toEqual({ found: "record", revealed: ["rejected", "deprecated"] })
        expect(lift(read)).toEqual([["include_rejected", "true"], ["include_deprecated", "true"]])
    })

    it("answers not found after exactly one read when nothing was hidden", async () => {
        for (const hiddenBlock of [undefined, null, hidden({})]) {
            const read = vi.fn(async () => ({ found: null, hidden: hiddenBlock }))
            await expect(readWithHiddenFallback(read)).resolves.toBeNull()
            expect(read).toHaveBeenCalledTimes(1)
        }
    })

    it("ignores zero counts and statuses that are not rejected or deprecated", async () => {
        const read = vi.fn(async () => ({ found: null, hidden: hidden({ rejected: 0, deprecated: 0, under_review: 4 }) }))
        await expect(readWithHiddenFallback(read)).resolves.toBeNull()
        expect(read).toHaveBeenCalledTimes(1)
    })

    it("gives up after the second read comes back empty, with no third read", async () => {
        const read = vi.fn(async () => ({ found: null, hidden: hidden({ rejected: 1 }) }))
        await expect(readWithHiddenFallback(read)).resolves.toBeNull()
        expect(read).toHaveBeenCalledTimes(2)
    })

    it("lets a rate-limit error or an abort on either read propagate", async () => {
        const limited = new ScientificRateLimitError(5)
        await expect(readWithHiddenFallback(async () => { throw limited })).rejects.toBe(limited)
        const aborted = new DOMException("aborted", "AbortError")
        const read = vi.fn(async (lift: URLSearchParams) => {
            if (lift.size > 0) throw aborted
            return { found: null, hidden: hidden({ rejected: 1 }) }
        })
        await expect(readWithHiddenFallback(read)).rejects.toBe(aborted)
    })
})

function lift(read: { mock: { calls: unknown[][] } }): [string, string][] {
    return Array.from(read.mock.calls[1][0] as URLSearchParams)
}
