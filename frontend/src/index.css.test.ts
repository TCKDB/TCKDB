import { describe, expect, it } from "vitest"
// `?raw` loads the file as plain source text, not a processed stylesheet --
// see the comment atop `geometry-detail.css.test.ts` for why this suffix
// (not a bare `./index.css` import) is required under this project's
// `css: true` vitest config, and why `node:fs` is not an option for a file
// under `src/` (no `"node"` entry in `tsconfig.app.json`'s `types`).
import css from "./index.css?raw"
import shellCss from "./app-shell.css?raw"
import homeCss from "./home.css?raw"

/**
 * `.archive-shell` (the top-level wrapper in `AppShell.tsx`, around
 * header/`<main>`/footer) is the sticky-footer fix: without it the shell
 * was a plain block exactly as tall as its content, so on a short page
 * (e.g. an empty `/species?kind=vdw` result) the footer sat mid-screen
 * with blank viewport below it instead of pinned to the bottom.
 *
 * jsdom does not lay out or paint anything, so it cannot see the actual
 * defect -- there is no `getBoundingClientRect()` worth trusting here.
 * This file only guards that the rule's *declarations* don't silently
 * regress (e.g. someone deletes `flex: 1` off `<main>` while touching
 * something else nearby). The real evidence that the fix works is a
 * real-browser (Playwright/Chromium) measurement, recorded in the PR
 * description that introduced this file, not anything checkable here.
 */

/** Strips `/* ... *\/` block comments -- needed before `extractRule` below
 *  for any selector whose comment happens to contain a literal `}` (e.g.
 *  `.unit`'s own doc comment quotes `<span className="unit"> {unit}</span>`),
 *  which would otherwise end `extractRule`'s naive `[^}]*` capture early.
 *  Same helper `species-entry.css.test.ts`/`design-system.css.test.ts` each
 *  carry their own copy of, for the same reason. */
function stripComments(source: string): string {
    return source.replace(/\/\*[\s\S]*?\*\//g, "")
}

/** Extracts the declaration block for a single, non-nested selector (not
 *  inside an `@media` block) as raw text, e.g. `extractRule(css, ".archive-shell")`
 *  returns everything between `.archive-shell {` and its matching `}`. */
function extractRule(source: string, selector: string): string {
    const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
    const match = new RegExp(`${escaped}\\s*\\{([^}]*)\\}`).exec(source)
    if (!match) throw new Error(`No rule found for selector ${selector} in index.css`)
    return match[1]
}

describe(".archive-shell (sticky footer)", () => {
    const rule = extractRule(css, ".archive-shell")

    it("is a column flex container", () => {
        expect(rule).toMatch(/display:\s*flex/)
        expect(rule).toMatch(/flex-direction:\s*column/)
    })

    it("declares min-height, so the shell can reach the viewport bottom on short pages", () => {
        expect(rule).toMatch(/min-height:/)
    })

    it("declares a 100vh fallback before 100dvh, so browsers without dvh support still get a height", () => {
        const vhIndex = rule.search(/min-height:\s*100vh/)
        const dvhIndex = rule.search(/min-height:\s*100dvh/)
        expect(vhIndex).toBeGreaterThanOrEqual(0)
        expect(dvhIndex).toBeGreaterThanOrEqual(0)
        expect(vhIndex).toBeLessThan(dvhIndex)
    })
})

describe(".archive-shell > main (the flexible child that absorbs slack)", () => {
    const rule = extractRule(css, ".archive-shell > main")

    it("declares flex, so it grows to push the footer down on short pages " +
        "without pulling the footer over content on long ones", () => {
        expect(rule).toMatch(/flex:\s*1\b/)
    })
})

// The home hero and the record-placeholder/not-found pages use their own
// named type-scale steps, with no `.record-placeholder h1 { font-size: 3.6rem }`
// override -- every rule below pins one piece of that so a later edit that
// quietly reintroduces a literal size (or the duplicate override) fails
// here instead of shipping unnoticed.
describe(".home-hero h1 -- display-1, the site's one true display headline", () => {
    it("uses var(--type-display-1-font), not a literal clamp", () => {
        const rule = extractRule(homeCss, ".home-hero h1")
        expect(rule).toMatch(/font:\s*var\(--type-display-1-font\)/)
        expect(rule).not.toMatch(/font-size:\s*clamp/)
    })
})

describe(".home-hero h1 at every width", () => {
    it("takes its size from a named display step in each rule, never a literal size", () => {
        const rules = [...stripComments(homeCss).matchAll(/\.home-hero h1\s*\{([^}]*)\}/g)].map((match) => match[1])
        expect(rules.length).toBeGreaterThanOrEqual(2)
        for (const rule of rules) {
            expect(rule).not.toMatch(/font-size:/)
            if (/font:/.test(rule)) expect(rule).toMatch(/font:\s*var\(--type-display-[12]-font\)/)
        }
    })
})

describe(".record-placeholder h1 -- display-2, one step down from the hero", () => {
    it("uses var(--type-display-2-font), not a literal clamp", () => {
        const rule = extractRule(css, ".record-placeholder h1")
        expect(rule).toMatch(/font:\s*var\(--type-display-2-font\)/)
    })

    it("is declared exactly once -- no stale duplicate 3.6rem override later in the file", () => {
        const matches = [...css.matchAll(/\.record-placeholder h1\s*\{/g)]
        expect(matches).toHaveLength(1)
        expect(css).not.toMatch(/\.record-placeholder h1\s*\{\s*font-size:\s*3\.6rem/)
    })
})

// The named `--type-lede` step (design-system.css), with no local
// `font-family` override.
describe(".home-lede -- the one editorial intro, the named --type-lede step", () => {
    it("uses var(--type-lede-font) capped at --measure-prose, with no local font-family override", () => {
        const rule = extractRule(homeCss, ".home-lede")
        expect(rule).toMatch(/font:\s*var\(--type-lede-font\)/)
        expect(rule).toMatch(/max-width:\s*var\(--measure-prose\)/)
        expect(rule).not.toMatch(/font-family:\s*var\(--serif\)/)
    })
})

describe(".home-counts dt -- the count label, --type-label", () => {
    it("uses var(--type-label-font), not its own one-off size and tracking", () => {
        const rule = extractRule(homeCss, ".home-counts dt")
        expect(rule).toMatch(/font:\s*var\(--type-label-font\)/)
        expect(rule).toMatch(/letter-spacing:\s*var\(--type-label-tracking\)/)
    })
})

describe(".search-row input/button -- --type-ui", () => {
    it("both use var(--type-ui-font)", () => {
        const inputRule = extractRule(css, ".search-row input")
        const buttonRule = extractRule(css, ".search-row button")
        expect(inputRule).toMatch(/font:\s*var\(--type-ui-font\)/)
        expect(buttonRule).toMatch(/font:\s*var\(--type-ui-font\)/)
    })
})

describe(".home-card -- box styling comes from the shared .card primitive", () => {
    it("declares no border/border-radius/background of its own (only the flex layout .card doesn't supply)", () => {
        const rule = extractRule(homeCss, ".card.home-card")
        expect(rule).not.toMatch(/border:/)
        expect(rule).not.toMatch(/border-radius:/)
        expect(rule).not.toMatch(/background:/)
        expect(rule).toMatch(/display:\s*flex/)
    })
})

describe(".home-card h3/p -- heading-2 title, --type-body copy", () => {
    it("the title uses var(--type-heading-2-font)", () => {
        const rule = extractRule(homeCss, ".home-card h3")
        expect(rule).toMatch(/font:\s*var\(--type-heading-2-font\)/)
    })

    it("the copy uses var(--type-body-font)", () => {
        const rule = extractRule(homeCss, ".home-card p")
        expect(rule).toMatch(/font:\s*var\(--type-body-font\)/)
    })
})

describe(".record-placeholder code -- the path/ref chip is a data run, not an accent-tinted chip", () => {
    it("uses var(--type-data-font) and carries no accent background/colour", () => {
        const rule = extractRule(css, ".record-placeholder code")
        expect(rule).toMatch(/font:\s*var\(--type-data-font\)/)
        expect(rule).not.toMatch(/background:\s*var\(--accent-50\)/)
        expect(rule).not.toMatch(/color:\s*var\(--accent-700\)/)
    })
})

describe(".record-placeholder p:last-child -- body copy under the shared prose measure", () => {
    it("uses var(--measure-prose), not a literal 40rem", () => {
        const rule = extractRule(css, ".record-placeholder p:last-child")
        expect(rule).toMatch(/max-width:\s*var\(--measure-prose\)/)
        expect(rule).toMatch(/font:\s*var\(--type-body-font\)/)
    })
})

// ---------------------------------------------------------------------------
// the site
// chrome every route renders (nav, brand, theme toggle, footer,
// breadcrumbs) carried five more off-scale sizes -- 13.12px/12.16px/13.6px/
// 11px/11.52px -- none matching a named type-scale step. Each maps onto a
// named step now; this locks the mapping so a future one-off size cannot
// silently creep back in. `.home-card`/`.archive-footer`/`.search-help`
// are asserted here too, under this one describe block.
// ---------------------------------------------------------------------------
describe("site chrome maps onto the named type scale, not bespoke sizes (item 10)", () => {
    it(".site-nav a uses --type-ui, not a bare .82rem/600", () => {
        const rule = extractRule(shellCss, ".site-nav a")
        expect(rule).toMatch(/font:\s*var\(--type-ui-font\)/)
        expect(rule).not.toMatch(/font-size:\s*\.82rem/)
    })

    it(".brand and its icon square both use --type-label-strong, not bespoke mono/serif sizes", () => {
        const brand = extractRule(css, ".brand")
        expect(brand).toMatch(/font:\s*var\(--type-label-strong-font\)/)
        const brandIcon = extractRule(css, ".brand span")
        expect(brandIcon).toMatch(/font:\s*var\(--type-label-strong-font\)/)
    })

    it(".theme-toggle-option uses --type-label-strong, not a bare .6875rem", () => {
        const rule = extractRule(css, ".theme-toggle-option")
        expect(rule).toMatch(/font:\s*var\(--type-label-strong-font\)/)
        expect(rule).not.toMatch(/font:\s*600 \.6875rem/)
    })

    it(".archive-footer uses --type-note, not a bare .72rem", () => {
        const rule = extractRule(css, ".archive-footer")
        expect(rule).toMatch(/font:\s*var\(--type-note-font\)/)
        expect(rule).not.toMatch(/font-size:\s*\.72rem/)
    })

    it(".record-breadcrumbs uses --type-note (sans), not mono", () => {
        const rule = extractRule(css, ".record-breadcrumbs")
        expect(rule).toMatch(/font:\s*var\(--type-note-font\)/)
        expect(rule).not.toMatch(/var\(--mono\)/)
    })

    // Uses --type-label (400 weight) rather than --type-label-strong.
    it(".home-card .home-card-count uses --type-data, not a bare size", () => {
        const rule = extractRule(homeCss, ".home-card .home-card-count")
        expect(rule).toMatch(/font:\s*var\(--type-data-font\)/)
        expect(rule).not.toMatch(/font:\s*\.7rem/)
    })
})

/**
 * the `.archive-shell
 * .ref-item-label, .archive-shell .copy-button` accessibility-pass floor
 * override is absent: both classes are styled at source in
 * `refs-disclosure.css`.
 */
describe("the .archive-shell .ref-item-label / .copy-button floor override is absent", () => {
    it("index.css does not declare this rule", () => {
        expect(css).not.toMatch(/\.archive-shell\s+\.ref-item-label/)
        expect(css).not.toMatch(/\.archive-shell\s+\.copy-button/)
    })
})

describe("home page own sizes map onto the named type scale (item 13)", () => {
    it(".identifier-search label uses --type-label-strong, not a bare .78rem", () => {
        const rule = extractRule(css, ".identifier-search label")
        expect(rule).toMatch(/font:\s*var\(--type-label-strong-font\)/)
        expect(rule).not.toMatch(/font:\s*600 \.78rem/)
    })

    it(".search-help/.search-message use --type-note, not a bare .75rem", () => {
        const rule = extractRule(css, ".search-help, .search-message")
        expect(rule).toMatch(/font:\s*var\(--type-note-font\)/)
        expect(rule).not.toMatch(/\.75rem/)
    })

    it(".home-card h3 stays at --type-heading-2 (a card title among siblings, not a page section heading)", () => {
        const rule = extractRule(homeCss, ".home-card h3")
        expect(rule).toMatch(/font:\s*var\(--type-heading-2-font\)/)
    })
})

describe(".unit inherits its size from context rather than shrinking below it (item 12)", () => {
    it("uses font-size: inherit and --muted, not .92em/--muted-2", () => {
        const rule = extractRule(stripComments(css), ".unit")
        expect(rule).toMatch(/font-size:\s*inherit/)
        expect(rule).toMatch(/color:\s*var\(--muted\)/)
        expect(rule).not.toMatch(/color:\s*var\(--muted-2\)/)
        expect(rule).not.toMatch(/\.92em/)
    })
})

describe("the page never forces a width wider than the viewport (320 px reflow)", () => {
    it("gives body no min-width: a fixed floor overflows once a scrollbar takes part of a 320 px window", () => {
        expect(extractRule(stripComments(css), "body")).not.toMatch(/min-width/)
    })

    it("hides no horizontal overflow on html or body, so overflow elsewhere stays visible to the checks", () => {
        const source = stripComments(css)
        for (const selector of ["html", "body"]) {
            const match = new RegExp(`(^|[},\\s])${selector}\\s*\\{([^}]*)\\}`).exec(source)
            if (match) expect(match[2]).not.toMatch(/overflow(-x)?:\s*(hidden|clip)/)
        }
    })
})
