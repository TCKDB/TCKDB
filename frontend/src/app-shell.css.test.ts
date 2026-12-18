import { describe, expect, it } from "vitest"
import shellCss from "./app-shell.css?raw"
import browseCss from "./browse.css?raw"
import { PHONE_QUERY } from "./hooks/useMediaQuery"

// Every link and control the shell adds must draw the 3px focus ring; a new one that does not fails here.
const RING = /outline:\s*3px solid var\(--focus-ring\)/

function focusRuleDeclarations(source: string, selector: string): string | null {
    for (const match of source.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
        const selectors = match[1].replace(/\/\*[\s\S]*?\*\//g, "").split(",").map((part) => part.trim())
        if (selectors.includes(selector)) return match[2]
    }
    return null
}

describe("shell links and controls keep the focus ring", () => {
    const cases: [string, string][] = [
        [".brand:focus-visible", shellCss],
        [".site-nav a:focus-visible", shellCss],
        [".tab-bar-item:focus-visible", shellCss],
        [".more-menu-panel a:focus-visible", shellCss],
        [".auth-status-link:focus-visible", shellCss],
        [".browse-related a:focus-visible", browseCss],
    ]
    it.each(cases)("%s", (selector, source) => {
        expect(focusRuleDeclarations(source, selector)).toMatch(RING)
    })

    it("every link-like selector in app-shell.css has a focus-visible rule", () => {
        const linkSelectors = new Set<string>()
        for (const match of shellCss.matchAll(/([^{}]+)\{/g)) {
            for (const raw of match[1].replace(/\/\*[\s\S]*?\*\//g, "").split(",")) {
                const selector = raw.trim().replace(/\[[^\]]*\]/g, "").replace(/:(hover|focus-visible)$/, "")
                if (/(^|\s)a$|^\.tab-bar-item$|^\.brand$/.test(selector) && !selector.includes("@")) linkSelectors.add(selector)
            }
        }
        expect(linkSelectors.size).toBeGreaterThan(0)
        for (const selector of linkSelectors) {
            const withoutChild = selector.replace(/ > /g, " ")
            expect(focusRuleDeclarations(shellCss, `${withoutChild}:focus-visible`), selector).toMatch(RING)
        }
    })

    it("wraps the site bar and gives search its own row below 60rem, so it never forces the page wider between 681px and 960px", () => {
        const start = shellCss.indexOf("@media (max-width: 60rem)")
        expect(start).toBeGreaterThan(-1)
        const block = shellCss.slice(start, shellCss.indexOf("\n}\n", start))
        expect(block).toMatch(/\.site-bar \{[^}]*flex-wrap: wrap/)
        expect(block).toMatch(/\.site-search \{[^}]*flex: 1 0 100%/)
        expect(block).toMatch(/\.site-search input \{[^}]*width: 100%/)
    })
})

describe("phone tab bar keeps focus clear of the page scroll", () => {
    const phoneBlock = (() => {
        const start = shellCss.indexOf(`@media ${PHONE_QUERY}`)
        return start < 0 ? "" : shellCss.slice(start, shellCss.indexOf("\n}\n", start))
    })()

    it("pads the page scroll by the tab bar's height on the phone breakpoint only", () => {
        expect(phoneBlock).not.toBe("")
        expect(phoneBlock).toMatch(/html \{\s*scroll-padding-bottom:\s*calc\(var\(--tab-bar-height\) \+ [\d.]+rem\);?\s*\}/)
        expect(shellCss.replace(phoneBlock, "")).not.toMatch(/scroll-padding/)
    })

    it("declares the tab bar height once", () => {
        const sheets = import.meta.glob("./*.css", { query: "?raw", import: "default", eager: true }) as Record<string, string>
        const declarations = Object.values(sheets).flatMap((source) => source.match(/--tab-bar-height\s*:/g) ?? [])
        expect(declarations).toHaveLength(1)
    })

    it("adds no bottom padding to main and no safe-area inset", () => {
        expect(shellCss).not.toMatch(/main\s*\{[^}]*padding-bottom/)
        expect(shellCss).not.toMatch(/safe-area-inset/)
    })
})
