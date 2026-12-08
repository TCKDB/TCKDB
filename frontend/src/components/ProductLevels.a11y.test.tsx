import { cleanup, render } from "@testing-library/react"
import axe from "axe-core"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../api/scientificSchemas"
import { EMPTY_PRODUCT_LEVELS, type ProductLevels } from "../domain/productLevels"
import { ProductLevelsFact } from "./ProductLevels"

afterEach(cleanup)

const lot: LevelOfTheory = { method: "B3LYP", basis: "CBSB7", display: "B3LYP/CBSB7", level_of_theory_ref: "lot_g" }

const agreeing: ProductLevels = { ...EMPTY_PRODUCT_LEVELS, geometry: lot, frequency: lot, energy: lot, energy_source: "opt", notation: "B3LYP/CBSB7" }
const legacy: ProductLevels = { ...agreeing, legacy_composite_shape: "composite_role_on_non_composite_calculation" }

function show(levels: ProductLevels) {
    return render(<MemoryRouter><dl className="kv-list"><ProductLevelsFact levels={levels} /></dl></MemoryRouter>)
}

/** A `dl` may hold only `dt`/`dd`, each optionally grouped in a `div` that holds nothing else. */
function badListChildren(dl: Element): string[] {
    const bad: string[] = []
    for (const child of Array.from(dl.children)) {
        const tag = child.tagName.toLowerCase()
        if (tag === "dt" || tag === "dd") continue
        if (tag === "div" && Array.from(child.children).every((c) => ["dt", "dd"].includes(c.tagName.toLowerCase()))) continue
        bad.push(`${tag}${child.className ? `.${child.className}` : ""}`)
    }
    return bad
}

async function listViolations(container: HTMLElement): Promise<string[]> {
    const result = await axe.run(container, { runOnly: ["definition-list", "dlitem"], rules: {} })
    return result.violations.map((v) => v.id)
}

describe("ProductLevelsFact keeps the surrounding dl a valid definition list", () => {
    it.each([
        ["levels that all agree", agreeing],
        ["a record deposited in the older composite shape", legacy],
    ])("%s: axe finds no definition-list violation", async (_name, levels) => {
        const { container } = show(levels)
        expect(await listViolations(container)).toEqual([])
    })

    it.each([
        ["levels that all agree", agreeing],
        ["a record deposited in the older composite shape", legacy],
    ])("%s: the dl holds only dt, dd or div-wrapped dt/dd", (_name, levels) => {
        const { container } = show(levels)
        expect(badListChildren(container.querySelector("dl") as HTMLElement)).toEqual([])
    })

    it("still shows the notes it showed before", () => {
        const { container } = show(legacy)
        expect(container.textContent).toContain("all at the same level")
        expect(container.querySelector("[data-legacy-composite-shape]")).not.toBeNull()
    })
})
