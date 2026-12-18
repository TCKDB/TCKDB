import { describe, expect, it } from "vitest"
import { defaultCompareKind, MAX_SELECTED, parseCompareState, reconcileCompareState, writeCompareState } from "./compareState"

describe("compare state in the query string", () => {
    it("reads kind, ids in the order picked and a reference among them", () => {
        expect(parseCompareState("?kind=thermo&ids=thm_b,thm_a,thm_c&ref=thm_a")).toEqual({ kind: "thermo", ids: ["thm_b", "thm_a", "thm_c"], ref: "thm_a" })
    })

    it("reads an empty query as no kind, no ids and no reference", () => {
        expect(parseCompareState("")).toEqual({ kind: null, ids: [], ref: null })
    })

    it("ignores an unknown kind, counts a repeated id once and drops a reference that is not among the ids", () => {
        expect(parseCompareState("?kind=transport&ids=a,a,b,,c&ref=z")).toEqual({ kind: null, ids: ["a", "b", "c"], ref: null })
    })

    it("round-trips what it writes", () => {
        const state = { kind: "statmech" as const, ids: ["stm_b", "stm_a"], ref: "stm_b" }
        const search = writeCompareState("", state, "thermo")
        expect(search).toBe("?kind=statmech&ids=stm_b%2Cstm_a&ref=stm_b")
        expect(parseCompareState(search)).toEqual(state)
    })

    it("writes no default: no ids and the default kind leave the query as it was", () => {
        expect(writeCompareState("", { kind: null, ids: [], ref: null }, "thermo")).toBe("")
        expect(writeCompareState("?thermo.status=approved", { kind: "thermo", ids: [], ref: null }, "thermo")).toBe("?thermo.status=approved")
        expect(writeCompareState("", { kind: "statmech", ids: [], ref: null }, "thermo")).toBe("?kind=statmech")
    })

    it("always writes the kind beside ids, since a ref means nothing without it", () => {
        expect(writeCompareState("", { kind: null, ids: ["thm_a"], ref: null }, "thermo")).toBe("?kind=thermo&ids=thm_a")
    })

    it("keeps every other key, the record table's own among them, in both directions", () => {
        const before = "?thermo.status=approved&statmech.group=level&conformer=cgr_1&thermo.sort=h298f.asc"
        const written = writeCompareState(before, { kind: "thermo", ids: ["a", "b"], ref: "a" }, "thermo")
        const params = new URLSearchParams(written)
        expect(params.get("thermo.status")).toBe("approved")
        expect(params.get("statmech.group")).toBe("level")
        expect(params.get("conformer")).toBe("cgr_1")
        expect(params.get("thermo.sort")).toBe("h298f.asc")
        const cleared = new URLSearchParams(writeCompareState(written, { kind: "thermo", ids: [], ref: null }, "thermo"))
        expect(cleared.has("ids")).toBe(false)
        expect(cleared.has("ref")).toBe(false)
        expect(cleared.get("thermo.status")).toBe("approved")
    })

    it("does not write a reference that is not among the ids", () => {
        expect(writeCompareState("", { kind: "thermo", ids: ["a"], ref: "b" }, "thermo")).toBe("?kind=thermo&ids=a")
    })

    it("opens on thermochemistry unless the molecule has statistical mechanics only", () => {
        expect(defaultCompareKind({ thermo: 2, statmech: 3 })).toBe("thermo")
        expect(defaultCompareKind({ thermo: 0, statmech: 3 })).toBe("statmech")
        expect(defaultCompareKind({ thermo: 0, statmech: 0 })).toBe("thermo")
    })
})

describe("checking a link's ids against the records loaded", () => {
    const state = { kind: "thermo" as const, ids: ["a", "x", "b"], ref: "x" }

    it("drops an id no record has when the list is whole, and the reference that went with it", () => {
        const result = reconcileCompareState(state, ["a", "b", "c"], true)
        expect(result.next).toEqual({ kind: "thermo", ids: ["a", "b"], ref: null })
        expect(result.dropped).toEqual(["x"])
        expect(result.unverified).toEqual([])
    })

    it("keeps an id the capped list cannot confirm and reports it as unverified", () => {
        const result = reconcileCompareState(state, ["a", "b"], false)
        expect(result.next.ids).toEqual(["a", "x", "b"])
        expect(result.next.ref).toBe("x")
        expect(result.dropped).toEqual([])
        expect(result.unverified).toEqual(["x"])
    })

    it("trims ids past the limit and says which", () => {
        const many = Array.from({ length: MAX_SELECTED + 2 }, (_unused, index) => `r${index}`)
        const result = reconcileCompareState({ kind: "thermo", ids: many, ref: "r13" }, many, true)
        expect(result.next.ids).toHaveLength(MAX_SELECTED)
        expect(result.overLimit).toEqual(["r12", "r13"])
        expect(result.next.ref).toBeNull()
    })

    it("changes nothing when every id is known", () => {
        const result = reconcileCompareState({ kind: null, ids: ["a", "b"], ref: "a" }, ["a", "b"], true)
        expect(result).toEqual({ next: { kind: null, ids: ["a", "b"], ref: "a" }, dropped: [], unverified: [], overLimit: [] })
    })
})
