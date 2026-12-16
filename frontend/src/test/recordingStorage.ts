import { expect, vi } from "vitest"

/**
 * Replaces `localStorage` and `sessionStorage` with in-memory stores that remember every value ever written.
 *
 * This test environment has no real web storage (`typeof window.localStorage` is "undefined"), so an assertion
 * that "nothing was stored" would pass against anything. These stores can be written to, so the assertion can
 * fail: `expectNeverStored` first proves the recorder works, then checks the token was never written.
 * Call `vi.unstubAllGlobals()` afterwards.
 */
export function recordWebStorage() {
    const writes: string[] = []
    const make = () => {
        const data = new Map<string, string>()
        return {
            getItem: (key: string) => data.get(key) ?? null,
            setItem: (key: string, value: string) => { writes.push(`${key}=${value}`); data.set(key, String(value)) },
            removeItem: (key: string) => { data.delete(key) },
            clear: () => data.clear(),
            key: (index: number) => [...data.keys()][index] ?? null,
            get length() { return data.size },
        }
    }
    vi.stubGlobal("localStorage", make())
    vi.stubGlobal("sessionStorage", make())
    return {
        writes,
        expectNeverStored(secret: string) {
            localStorage.setItem("recorder-probe", "1")
            expect(writes).toContain("recorder-probe=1")
            expect(writes.filter((entry) => entry.includes(secret))).toEqual([])
        },
    }
}
