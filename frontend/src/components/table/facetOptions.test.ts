import { describe, expect, it } from "vitest"
import { listOptions } from "./facetOptions"

describe("listOptions", () => {
    it("lists each value once by its words, sorted, as a plain option", () => {
        const options = listOptions([["b", "Beta"], ["a", "Alpha"], ["b", "Beta"]])
        expect(options).toEqual([{ id: "a", tokens: ["a"], label: "Alpha" }, { id: "b", tokens: ["b"], label: "Beta" }])
    })
})
