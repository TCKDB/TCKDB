import { readdirSync, readFileSync, statSync } from "node:fs"
import { join, relative } from "node:path"
import { describe, expect, it } from "vitest"

const SRC = __dirname
/** Files that may own a `.table-scroll` wrapper themselves, with the reason. */
const ALLOWED: Record<string, string> = {
    "components/TableScroll.tsx": "the shared wrapper",
    "components/NumbersTable.tsx": "needs the wrapper's ref for its own overflow hint",
}

function sourceFiles(dir: string): string[] {
    return readdirSync(dir).flatMap((name) => {
        const path = join(dir, name)
        if (statSync(path).isDirectory()) return sourceFiles(path)
        return path.endsWith(".tsx") && !path.endsWith(".test.tsx") ? [path] : []
    })
}

describe("table-scroll wrappers", () => {
    it("are the shared TableScroll component, so each overflowing one is keyboard-scrollable", () => {
        const offenders = sourceFiles(SRC)
            .filter((file) => !(relative(SRC, file) in ALLOWED))
            .filter((file) => /className=(?:"table-scroll|\{`table-scroll)/.test(readFileSync(file, "utf8")))
            .map((file) => relative(SRC, file))
        expect(offenders).toEqual([])
    })
})
