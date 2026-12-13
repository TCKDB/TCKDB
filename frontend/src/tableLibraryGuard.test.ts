import { describe, expect, it } from "vitest"

const SOURCES = import.meta.glob(["./**/*.ts", "./**/*.tsx", "!./**/*.test.ts", "!./**/*.test.tsx"], { query: "?raw", import: "default", eager: true }) as Record<string, string>

const LIBRARY = /from\s+["']@tanstack\/(?:react-table|table-core)["']|import\(\s*["']@tanstack\/(?:react-table|table-core)["']\s*\)|require\(\s*["']@tanstack\/(?:react-table|table-core)["']\s*\)/

describe("the table library", () => {
    it("is imported only inside components/table, so a later change of library touches one folder", () => {
        expect(Object.keys(SOURCES).length).toBeGreaterThan(50)
        const offenders = Object.entries(SOURCES)
            .filter(([path]) => !path.startsWith("./components/table/"))
            .filter(([, source]) => LIBRARY.test(source))
            .map(([path]) => path)
        expect(offenders).toEqual([])
    })

    it("is really imported by RecordTable, so the scan above cannot pass on an empty match", () => {
        expect(LIBRARY.test(SOURCES["./components/table/RecordTable.tsx"] ?? "")).toBe(true)
    })
})
