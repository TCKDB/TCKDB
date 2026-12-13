import { describe, expect, it } from "vitest"

const SOURCES = import.meta.glob(["./**/*.tsx", "!./**/*.test.tsx"], { query: "?raw", import: "default", eager: true }) as Record<string, string>

/** Files that may own a `.table-scroll` wrapper themselves, with the reason. */
const ALLOWED: Record<string, string> = {
    "./components/TableScroll.tsx": "the shared wrapper",
    "./components/table/RecordTable.tsx": "needs the wrapper's ref for its own overflow hint and its tall variant",
}

describe("table-scroll wrappers", () => {
    it("are the shared TableScroll component, so each overflowing one is keyboard-scrollable", () => {
        expect(Object.keys(SOURCES).length).toBeGreaterThan(50)
        const offenders = Object.entries(SOURCES)
            .filter(([path]) => !(path in ALLOWED))
            .filter(([, source]) => /className=(?:"table-scroll[\s"]|\{`table-scroll[\s`])/.test(source))
            .map(([path]) => path)
        expect(offenders).toEqual([])
    })
})
