import { describe, expect, it } from "vitest"
import {
    defaultCompareKind, EMPTY_COMPARE_STATE, MAX_SELECTED, parseCompareState, parsePicked, reconcileCompareState, writeCompareState, writePicked, type CompareState,
} from "./compareState"

const state = (extra: Partial<CompareState>): CompareState => ({ ...EMPTY_COMPARE_STATE, ...extra })

describe("compare state in the query string", () => {
    it("reads kind, ids in the order picked and a reference among them", () => {
        expect(parseCompareState("?kind=thermo&ids=thm_b,thm_a,thm_c&ref=thm_a")).toEqual(state({ kind: "thermo", explicit: true, ids: ["thm_b", "thm_a", "thm_c"], ref: "thm_a" }))
    })

    it("reads an empty query as nothing named: no kind, not explicit, no ids, no reference", () => {
        expect(parseCompareState("")).toEqual(EMPTY_COMPARE_STATE)
    })

    it("reads an empty ids list as a selection the reader emptied, not as nothing named", () => {
        expect(parseCompareState("?kind=thermo&ids=")).toMatchObject({ kind: "thermo", explicit: true, ids: [] })
        expect(parseCompareState("?kind=thermo").explicit).toBe(false)
    })

    it("ignores an unknown kind, counts a repeated id once and drops a reference that is not among the ids", () => {
        expect(parseCompareState("?kind=transport&ids=a,a,b,,c&ref=z")).toMatchObject({ kind: null, ids: ["a", "b", "c"], ref: null })
    })

    it("keeps a reference when the link names no ids, for the page to check against the records it compares", () => {
        expect(parseCompareState("?kind=thermo&ref=thm_a")).toMatchObject({ explicit: false, ids: [], ref: "thm_a" })
    })

    it("reads the phone's second record only when it is among the ids", () => {
        expect(parseCompareState("?kind=thermo&ids=a,b,c&ref=a&vs=c").vs).toBe("c")
        expect(parseCompareState("?kind=thermo&ids=a,b&ref=a&vs=z").vs).toBeNull()
    })

    it("round-trips what it writes, commas left readable", () => {
        const picked = state({ kind: "statmech", explicit: true, ids: ["stm_b", "stm_a"], ref: "stm_b" })
        const search = writeCompareState("", picked, "thermo")
        expect(search).toBe("?kind=statmech&ids=stm_b,stm_a&ref=stm_b")
        expect(parseCompareState(search)).toEqual(picked)
    })

    it("round-trips an emptied selection, the phone's second record and the selection of the other kind", () => {
        const full = state({
            kind: "thermo", explicit: true, ids: ["a", "b", "c"], ref: "b", vs: "c",
            kept: { statmech: { ids: ["s2", "s1"], ref: "s1" } },
        })
        const search = writeCompareState("", full, "thermo")
        expect(search).toBe("?kind=thermo&ids=a,b,c&ref=b&vs=c&ids.statmech=s2,s1&ref.statmech=s1")
        expect(parseCompareState(search)).toEqual(full)
        const emptied = state({ kind: "thermo", explicit: true })
        expect(writeCompareState("", emptied, "thermo")).toBe("?kind=thermo&ids=")
        expect(parseCompareState("?kind=thermo&ids=")).toEqual(emptied)
    })

    it("writes only the reference when the reader has picked nothing, so the page keeps comparing a short list whole", () => {
        const search = writeCompareState("", state({ kind: "thermo", ref: "thm_a" }), "thermo")
        expect(search).toBe("?ref=thm_a")
        expect(parseCompareState(search)).toMatchObject({ explicit: false, ids: [], ref: "thm_a" })
    })

    it("writes no default: nothing named and the default kind leave the query as it was", () => {
        expect(writeCompareState("", EMPTY_COMPARE_STATE, "thermo")).toBe("")
        expect(writeCompareState("?thermo.status=approved", state({ kind: "thermo" }), "thermo")).toBe("?thermo.status=approved")
        expect(writeCompareState("", state({ kind: "statmech" }), "thermo")).toBe("?kind=statmech")
    })

    it("always writes the kind beside ids, since a ref means nothing without it", () => {
        expect(writeCompareState("", state({ ids: ["thm_a"] }), "thermo")).toBe("?kind=thermo&ids=thm_a")
    })

    it("keeps every other key, the record table's own among them, in both directions", () => {
        const before = "?thermo.status=approved&statmech.group=level&conformer=cgr_1&thermo.sort=h298f.asc"
        const written = writeCompareState(before, state({ kind: "thermo", explicit: true, ids: ["a", "b"], ref: "a" }), "thermo")
        const params = new URLSearchParams(written)
        expect(params.get("thermo.status")).toBe("approved")
        expect(params.get("statmech.group")).toBe("level")
        expect(params.get("conformer")).toBe("cgr_1")
        expect(params.get("thermo.sort")).toBe("h298f.asc")
        const cleared = new URLSearchParams(writeCompareState(written, state({ kind: "thermo" }), "thermo"))
        expect(cleared.has("ids")).toBe(false)
        expect(cleared.has("ref")).toBe(false)
        expect(cleared.get("thermo.status")).toBe("approved")
    })

    it("does not write a reference that is not among the ids", () => {
        expect(writeCompareState("", state({ kind: "thermo", explicit: true, ids: ["a"], ref: "b" }), "thermo")).toBe("?kind=thermo&ids=a")
    })

    it("does not write the other kind's selection under the kind on screen", () => {
        const search = writeCompareState("", state({ kind: "thermo", kept: { thermo: { ids: ["x"], ref: null }, statmech: { ids: null, ref: "s1" } } }), "thermo")
        expect(search).toBe("?ref.statmech=s1")
    })

    it("opens on thermochemistry unless the molecule has statistical mechanics only", () => {
        expect(defaultCompareKind({ thermo: 2, statmech: 3 })).toBe("thermo")
        expect(defaultCompareKind({ thermo: 0, statmech: 3 })).toBe("statmech")
        expect(defaultCompareKind({ thermo: 0, statmech: 0 })).toBe("thermo")
    })
})

describe("records ticked on a page that lists them", () => {
    it("round-trips under pick.<kind> with readable commas and keeps every other key", () => {
        const search = writePicked("?conformer=cgr_1&thermo.sort=h298f.asc", { thermo: ["a", "b"], statmech: [] })
        expect(search).toBe("?conformer=cgr_1&thermo.sort=h298f.asc&pick.thermo=a,b")
        expect(parsePicked(search)).toEqual({ thermo: ["a", "b"], statmech: [] })
    })

    it("writes nothing for no ticks and removes the keys when the ticks are cleared", () => {
        expect(writePicked("?pick.thermo=a,b&pick.statmech=s", { thermo: [], statmech: [] })).toBe("")
    })
})

describe("checking a link's ids against the records loaded", () => {
    const linked = state({ kind: "thermo", explicit: true, ids: ["a", "x", "b"], ref: "x" })

    it("drops an id no record has when the list is whole, and the reference that went with it", () => {
        const result = reconcileCompareState(linked, ["a", "b", "c"], true)
        expect(result.next).toEqual(state({ kind: "thermo", explicit: true, ids: ["a", "b"] }))
        expect(result.dropped).toEqual(["x"])
        expect(result.unverified).toEqual([])
    })

    it("keeps an id the capped list cannot confirm and reports it as unverified", () => {
        const result = reconcileCompareState(linked, ["a", "b"], false)
        expect(result.next.ids).toEqual(["a", "x", "b"])
        expect(result.next.ref).toBe("x")
        expect(result.dropped).toEqual([])
        expect(result.unverified).toEqual(["x"])
    })

    it("trims ids past the limit and says which", () => {
        const many = Array.from({ length: MAX_SELECTED + 2 }, (_unused, index) => `r${index}`)
        const result = reconcileCompareState(state({ kind: "thermo", explicit: true, ids: many, ref: "r13" }), many, true)
        expect(result.next.ids).toHaveLength(MAX_SELECTED)
        expect(result.overLimit).toEqual(["r12", "r13"])
        expect(result.next.ref).toBeNull()
    })

    it("changes nothing when every id is known", () => {
        const known = state({ explicit: true, ids: ["a", "b"], ref: "a" })
        expect(reconcileCompareState(known, ["a", "b"], true)).toEqual({ next: known, dropped: [], unverified: [], overLimit: [] })
    })

    it("drops the phone's second record along with an id that went", () => {
        const result = reconcileCompareState(state({ explicit: true, ids: ["a", "x", "b"], vs: "x" }), ["a", "b"], true)
        expect(result.next.vs).toBeNull()
    })

    it("writes no kind and no per-kind key for a page that has no kinds", () => {
        const search = writeCompareState("?x=1", state({ kind: "thermo", explicit: true, ids: ["a", "b"], ref: "a", vs: "b", kept: { statmech: { ids: ["s"], ref: null } } }), null)
        const params = new URLSearchParams(search)
        expect(params.has("kind")).toBe(false)
        expect([...params.keys()].filter((key) => key.includes("."))).toEqual([])
        expect(params.get("ids")).toBe("a,b")
        expect(params.get("ref")).toBe("a")
        expect(params.get("x")).toBe("1")
        expect(parseCompareState(search)).toMatchObject({ explicit: true, ids: ["a", "b"], ref: "a", vs: "b" })
    })

    it("writes a curve other than heat capacity for thermochemistry, and reads only the curves the page offers", () => {
        expect(writeCompareState("", state({ kind: "thermo", curve: "dh" }), "thermo")).toBe("?curve=dh")
        expect(writeCompareState("", state({ kind: "thermo", curve: "s", ref: "thm_a", ids: ["thm_a", "thm_b"], explicit: true }), "thermo")).toBe("?kind=thermo&ids=thm_a,thm_b&ref=thm_a&curve=s")
        expect(writeCompareState("", state({ kind: "statmech", curve: "dh" }), "thermo")).toBe("?kind=statmech&curve=dh")
        expect(writeCompareState("", state({ curve: "dh" }), null)).toBe("")
        expect(parseCompareState("?curve=dh").curve).toBe("dh")
        expect(parseCompareState("?curve=s").curve).toBe("s")
        expect(parseCompareState("?curve=cp").curve).toBeNull()
        expect(parseCompareState("?curve=bogus").curve).toBeNull()
        const full = state({ kind: "thermo", curve: "s", explicit: true, ids: ["a", "b"] })
        expect(parseCompareState(writeCompareState("", full, "thermo"))).toEqual(full)
    })
})
