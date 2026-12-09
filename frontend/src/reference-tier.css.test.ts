import { describe, expect, it } from "vitest"
import css from "./reference-tier.css?raw"

function extractRule(source: string, selector: string): string {
    const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
    const match = new RegExp(`${escaped}\\s*\\{([^}]*)\\}`).exec(source)
    if (!match) throw new Error(`No rule found for selector "${selector}" in reference-tier.css`)
    return match[1]
}

// The shared `.kv-list` column is 16rem wide at least; inside the block's and the card's own padding that is wider
// than a 320px viewport, so the grid must be allowed to shrink to the space it has.
describe(".reference-block .kv-list", () => {
    it("lets its columns shrink below 16rem", () => {
        const rule = extractRule(css, ".reference-block .kv-list")
        expect(rule).toMatch(/minmax\(\s*min\(\s*16rem\s*,\s*100%\s*\)\s*,\s*1fr\s*\)/)
    })
})
