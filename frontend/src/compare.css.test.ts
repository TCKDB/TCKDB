import { describe, expect, it } from "vitest"
import raw from "./compare.css?raw"

const css = raw.replace(/\/\*[\s\S]*?\*\//g, "")

/** The declarations of the first rule whose selector list names exactly `selector`. */
function rule(selector: string): string {
    for (const match of css.matchAll(/(?:^|\n)\s*([^{}@]+)\{([^}]*)\}/g)) {
        if (match[1].split(",").some((candidate) => candidate.trim() === selector)) return match[2]
    }
    return ""
}

describe("compare.css", () => {
    it("takes every colour and space from a token", () => {
        expect(css).not.toMatch(/#[0-9a-f]{3,8}\b/i)
        expect(css).not.toMatch(/\brgba?\(/)
        expect(css).not.toMatch(/(?:padding|gap)[^;]*\b\d+px\b/)
    })

    it("keeps the quantity column in view while the records scroll past it, on an opaque background", () => {
        expect(rule(".compare-aligned .compare-aligned-quantity")).toMatch(/position:\s*sticky/)
        expect(rule(".compare-aligned .compare-aligned-quantity")).toMatch(/left:\s*0/)
        expect(rule(".compare-aligned .compare-aligned-quantity")).toMatch(/background:\s*var\(--surface\)/)
    })

    it("makes the buttons of the page 44px targets", () => {
        for (const selector of [".compare-kind-button", ".compare-strip-remove", ".compare-link-button", ".compare-tray-clear", ".compare-reference-option"]) {
            expect(rule(selector)).toMatch(/min-height:\s*44px/)
        }
    })

    it("hides nothing but the words meant for a screen reader", () => {
        expect(rule(".compare-visually-hidden")).toMatch(/position:\s*absolute/)
        expect(rule(".compare-aligned-caption")).toMatch(/clip:\s*rect\(0, 0, 0, 0\)/)
    })

    it("positions the scroller of the aligned table, so the words hidden inside it are clipped and cannot widen the page", () => {
        expect(rule(".compare-aligned-scroll")).toMatch(/position:\s*relative/)
    })

    it("draws a difference panel's axis lines in a colour that reads against the surface, not the grid's", () => {
        expect(rule(".compare-curve-axis")).toMatch(/stroke:\s*var\(--(?:muted|ink-2)\)/)
        expect(rule(".compare-curve-grid")).toMatch(/stroke:\s*var\(--line-2\)/)
    })
})
