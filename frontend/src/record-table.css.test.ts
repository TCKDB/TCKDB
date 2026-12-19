import { describe, expect, it } from "vitest"
import raw from "./record-table.css?raw"
import entryNumbers from "./entry-numbers.css?raw"

const css = raw.replace(/\/\*[\s\S]*?\*\//g, "")

/** The declarations of the first rule whose selector list names exactly `selector`. */
function rule(selector: string): string {
    for (const match of css.matchAll(/(?:^|\n)([^{}@]+)\{([^}]*)\}/g)) {
        if (match[1].split(",").some((candidate) => candidate.trim() === selector)) return match[2]
    }
    return ""
}

describe("record-table.css", () => {
    it("sticks the header and the record column inside the box, each on an opaque background", () => {
        expect(rule(".record-table thead th")).toMatch(/position:\s*sticky/)
        expect(rule(".record-table thead th")).toMatch(/top:\s*0/)
        expect(rule(".record-table thead th")).toMatch(/background:\s*var\(--surface-sunken\)/)
        expect(rule(".record-table .record-table-sticky")).toMatch(/position:\s*sticky/)
        expect(rule(".record-table .record-table-sticky")).toMatch(/left:\s*0/)
        expect(rule(".record-table .record-table-sticky")).toMatch(/background:\s*var\(--record-table-bg\)/)
        expect(rule(":root")).toMatch(/--record-table-bg:\s*var\(--surface\)/)
        expect(rule(".record-table thead th.record-table-sticky")).toMatch(/z-index:\s*3/)
    })

    it("gives the box a height of its own only in the tall variant", () => {
        expect(rule(".record-table-box--tall")).toMatch(/max-height:\s*min\(70vh, 44rem\)/)
        expect(rule(".record-table-box")).not.toMatch(/max-height/)
    })

    it("keeps the method column readable: wide enough for a level line, never wider than a long one", () => {
        expect(rule(".record-table td.record-table-method")).toMatch(/min-width:\s*17rem/)
        expect(rule(".record-table td.record-table-method")).toMatch(/max-width:\s*28rem/)
    })

    it("contains the hidden text of a method cell, so it cannot widen the page past the box", () => {
        expect(rule(".record-table-visually-hidden")).toMatch(/position:\s*absolute/)
        expect(rule(".method-cell")).toMatch(/position:\s*relative/)
    })

    it("makes every control a 44px target on a phone", () => {
        const phone = css.slice(css.indexOf("@media (max-width: 40rem)"))
        expect(phone).toMatch(/\.record-table-facet-button,[^{]*\{[^}]*min-height:\s*44px/)
        expect(phone).toMatch(/\.record-table-sort,\s*\.method-cell\s*\{[^}]*min-height:\s*44px/)
    })

    it("makes the Done button of a facet panel a 44px target on a phone", () => {
        const phone = css.slice(css.indexOf("@media (max-width: 40rem)"))
        expect(phone).toMatch(/\.record-table-done,[^{]*\{[^}]*min-height:\s*44px/)
    })

    it("keeps a facet panel in the flow under the filter row, so it never covers the rows it filters", () => {
        expect(rule(".facet-panel")).not.toMatch(/position:\s*(absolute|fixed)/)
        expect(rule(".record-table-filter")).not.toMatch(/position:\s*(absolute|fixed)/)
    })

    it("stacks the method details by role on a phone, labelling each field, and keeps the header for screen readers", () => {
        const phone = css.slice(css.indexOf("@media (max-width: 40rem)"))
        expect(phone).toMatch(/\.method-details-table td\s*\{[^}]*display:\s*block/)
        expect(phone).toMatch(/\.method-details-table thead\s*\{[^}]*clip-path/)
        for (const label of ["Level", "Qualifiers", "Program", "From"]) expect(phone).toContain(`content: "${label}"`)
    })

    it("lays a sort header out as one run of text, so a label and its unit wrap together", () => {
        expect(rule(".record-table-sort")).toMatch(/display:\s*inline-block/)
        expect(rule(".record-table-sort")).not.toMatch(/flex/)
    })

    it("keeps the record's name on one line", () => {
        expect(rule(".record-table .record-table-sticky .entry-numbers-record")).toMatch(/white-space:\s*nowrap/)
    })

    it("scrolls keyboard focus clear of the sticky header and record column", () => {
        expect(rule(".record-table-box")).toMatch(/scroll-padding-top:\s*\d/)
        expect(rule(".record-table-box")).toMatch(/scroll-padding-left:\s*\d/)
    })

    it("makes a facet checkbox a 24px target on a phone", () => {
        const phone = css.slice(css.indexOf("@media (max-width: 40rem)"))
        expect(phone).toMatch(/\.facet-choice input\s*\{[^}]*inline-size:\s*1\.5rem/)
    })

    it("right-aligns numbers in digits of one width, and sizes a pad in digit widths", () => {
        expect(rule(".record-table td.record-table-num")).toMatch(/text-align:\s*end/)
        expect(rule(".record-table th.record-table-num")).toMatch(/text-align:\s*end/)
        expect(rule(".record-table td.record-table-num")).toMatch(/font-variant-numeric:\s*tabular-nums/)
        expect(rule(".record-table-num-pad")).toMatch(/inline-size:\s*calc\(var\(--pad\) \* 1ch\)/)
        expect(rule(".record-table-num-pad")).toMatch(/display:\s*inline-block/)
        expect(rule(".record-table-num-pad")).toMatch(/font-family:\s*var\(--mono\)/)
    })

    it("wins the text-align of numeric cells over every table rule that sets it to the left", () => {
        const specificity = (selector: string): number[] => {
            const bare = selector.replace(/:not\(([^)]*)\)/g, " $1")
            const ids = (bare.match(/#[\w-]+/g) ?? []).length
            const classes = (bare.match(/\.[\w-]+|\[[^\]]*\]|:(?!:)[\w-]+/g) ?? []).length
            const elements = (bare.replace(/\[[^\]]*\]/g, "").replace(/[.#:][\w-]+/g, "").match(/(?:^|[\s>+~])[a-z][\w-]*/gi) ?? []).length
            return [ids, classes, elements]
        }
        const beats = (a: number[], b: number[]) => (a[0] - b[0] || a[1] - b[1] || a[2] - b[2]) > 0
        const sheet = entryNumbers.replace(/\/\*[\s\S]*?\*\//g, "")
        const lefts: string[] = []
        for (const match of sheet.matchAll(/(?:^|\n)([^{}@]+)\{([^}]*)\}/g)) {
            if (/text-align:\s*(left|start)/.test(match[2])) lefts.push(...match[1].split(",").map((entry) => entry.trim()))
        }
        // The rule this test exists for must be among them, or the loop below would pass having checked nothing.
        expect(lefts).toContain(".entry-numbers-table td")
        const mineAll: string[] = []
        for (const match of css.matchAll(/(?:^|\n)([^{}@]+)\{([^}]*)\}/g)) {
            if (/text-align:\s*end/.test(match[2])) mineAll.push(...match[1].split(",").map((entry) => entry.trim()).filter((entry) => entry.includes("record-table-num")))
        }
        for (const cell of ["th", "td"]) {
            // A selector that reaches this kind of cell: ends in its element, or names the class alone.
            const reaching = mineAll.filter((entry) => entry.endsWith(`${cell}.record-table-num`) || entry.endsWith(" .record-table-num") || entry === ".record-table-num")
            expect(reaching.length, `a text-align: end rule for ${cell}.record-table-num`).toBeGreaterThan(0)
            const mine = reaching.map(specificity).reduce((best, next) => (beats(next, best) ? next : best))
            for (const left of lefts.filter((entry) => entry.includes(".entry-numbers-table") && entry.endsWith(cell))) {
                expect(beats(mine, specificity(left)), `${left} outranks the numeric rule`).toBe(true)
            }
        }
    })

    it("indents the members of an opened row past the row's own padding", () => {
        expect(rule(".entry-numbers-table.record-table tr.record-table-member[id] > th")).toMatch(/padding-left:\s*var\(--s-6\)/)
    })

    it("sets compact rows to one 32px line", () => {
        const compact = /\.record-table\[data-density="compact"\] tbody tr\[id\] > \*[^{]*\{([^}]*)\}/.exec(css)?.[1] ?? ""
        expect(compact).toMatch(/block-size:\s*2rem/)
        expect(compact).toMatch(/white-space:\s*nowrap/)
    })

    it("makes the new controls 44px targets on a phone, and their checkboxes 24px", () => {
        const phone = css.slice(css.indexOf("@media (max-width: 40rem)"))
        for (const selector of [".record-table-more-button", ".record-table-columns-button", ".record-table-select", ".record-table-group-toggle"]) {
            expect(phone, selector).toMatch(new RegExp(`${selector.replace(".", "\\.")}[^{]*\\{[^}]*min-height:\\s*44px`))
        }
        expect(phone).toMatch(/\.record-table-check input,[^{]*\{[^}]*inline-size:\s*1\.5rem/)
    })

    it("draws no shadow", () => {
        expect(css).not.toMatch(/box-shadow:\s*(?!none)/)
    })
})
