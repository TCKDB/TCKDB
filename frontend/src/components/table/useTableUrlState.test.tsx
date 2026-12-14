import { act, cleanup, render, screen } from "@testing-library/react"
import { useEffect } from "react"
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import { LocationProbe } from "../../test/LocationProbe"
import { baseSearch } from "./pendingSearch"
import { EMPTY_STATE, forgetCheckedLinks, readTableState, RESERVED_KEYS, useTableUrlState, writeTableState, type FacetCheck, type FacetShape, type LinkCheck, type TableStateApi } from "./useTableUrlState"

afterEach(cleanup)

const FACETS: FacetShape[] = [{ id: "status" }, { id: "level" }, { id: "program" }, { id: "fitting" }, { id: "tool" }, { id: "version" }]

const known = (...tokens: string[]): FacetCheck => ({ known: new Set(tokens) })
/** A link check over a whole list: `facets` names what each facet's records have. */
const check = (facets: Record<string, FacetCheck>, extra: Partial<LinkCheck> = {}): LinkCheck => ({ facets, complete: true, sortable: new Set(), ...extra })

const probe: { api: Record<string, TableStateApi>; go: (to: string | number) => void; where: () => { search: string; hash: string } } = {
    api: {}, go: () => {}, where: () => ({ search: "", hash: "" }),
}

function Harness({ ids }: { ids: string[] }) {
    return (
        <>
            {ids.map((id) => <Hook key={id} id={id} />)}
            <Navigator />
            <LocationProbe />
        </>
    )
}

function Hook({ id }: { id: string }) {
    const state = useTableUrlState(id, FACETS)
    useEffect(() => { probe.api[id] = state })
    return null
}

function Navigator() {
    const navigate = useNavigate()
    const location = useLocation()
    useEffect(() => {
        probe.go = (to) => (typeof to === "number" ? navigate(to) : navigate(to))
        probe.where = () => ({ search: location.search, hash: location.hash })
    })
    return null
}

function mount(entry: string, ids = ["thermo"]) {
    probe.api = {}
    render(<MemoryRouter initialEntries={[entry]}><Harness ids={ids} /></MemoryRouter>)
}
const search = () => screen.getByTestId("location-search").textContent

describe("readTableState and writeTableState", () => {
    it("round-trips status, level and program pairs, tool and sort, and writes no role", () => {
        const text = "?thermo.status=approved&thermo.level=lot_a.energy&thermo.level=lot_b.geometry&thermo.program=s_orca.energy&thermo.tool=ARC&thermo.sort=h298f.desc"
        const state = readTableState(text, "thermo", FACETS)
        expect(state.filters).toEqual({
            status: { values: ["approved"] },
            level: { values: ["lot_a.energy", "lot_b.geometry"] },
            program: { values: ["s_orca.energy"] },
            tool: { values: ["ARC"] },
        })
        expect(state.sort).toEqual({ id: "h298f", desc: true })
        expect(writeTableState("", "thermo", FACETS, state)).toBe(text)
    })

    it("reads an older link's role without treating it as a range, and writes it back only with the values it belongs to", () => {
        const state = readTableState("?thermo.program=ORCA&thermo.program.role=fitting&thermo.level.role=geometry", "thermo", FACETS)
        expect(state.filters).toEqual({ program: { values: ["ORCA"], legacyRole: "fitting" } })
        expect(state.ranges).toEqual({})
        expect(writeTableState("?thermo.program=ORCA&thermo.program.role=fitting", "thermo", FACETS, state)).toBe("?thermo.program=ORCA&thermo.program.role=fitting")
        expect(writeTableState("", "thermo", FACETS, { ...state, filters: { program: { values: ["s_orca.energy"] } } })).toBe("?thermo.program=s_orca.energy")
    })

    it("counts a role with no value as ignored, so the next write removes it", () => {
        expect(readTableState("?thermo.program.role=fitting", "thermo", FACETS)).toMatchObject({ filters: {}, ignored: 1 })
        expect(readTableState("?thermo.program=ORCA&thermo.program.role=fitting", "thermo", FACETS).ignored).toBe(0)
    })

    it("keeps a value that contains dots whole", () => {
        const state = readTableState("?thermo.program=ORCA%3A6.0.0.energy", "thermo", FACETS)
        expect(state.filters.program.values).toEqual(["ORCA:6.0.0.energy"])
        expect(writeTableState("", "thermo", FACETS, state)).toBe("?thermo.program=ORCA%3A6.0.0.energy")
    })

    it("round-trips group, collapse off, columns, unit, ranges with one or two bounds and coverage in both forms", () => {
        const text = "?thermo.h298f=80..100&thermo.s298=..250&thermo.hf0k=-5.5..&thermo.t=300..1500&thermo.sort=h298f.asc&thermo.group=level&thermo.identical=show&thermo.cols=%2Bhf0k%2C-phase&thermo.unit=kcal"
        const state = readTableState(text, "thermo", FACETS)
        expect(state.ranges).toEqual({ h298f: { min: 80, max: 100 }, s298: { max: 250 }, hf0k: { min: -5.5 } })
        expect(state.covers).toEqual({ from: 300, to: 1500 })
        expect(state.group).toBe("level")
        expect(state.identical).toBe(false)
        expect(state.cols).toEqual({ show: ["hf0k"], hide: ["phase"] })
        expect(state.unit).toBe("kcal")
        expect(writeTableState("", "thermo", FACETS, state)).toBe(text)
        expect(readTableState("?thermo.t=1000", "thermo", FACETS).covers).toEqual({ from: 1000 })
        expect(writeTableState("", "thermo", FACETS, readTableState("?thermo.t=1000", "thermo", FACETS))).toBe("?thermo.t=1000")
    })

    it("never writes a default: an untouched state, collapse on, no columns and no unit leave no key", () => {
        expect(EMPTY_STATE.identical).toBe(true)
        expect(writeTableState("?conformer=cg_1", "thermo", FACETS, EMPTY_STATE)).toBe("?conformer=cg_1")
        expect(writeTableState("", "thermo", FACETS, { ...EMPTY_STATE, ranges: { h298f: {} }, cols: { show: [], hide: [] } })).toBe("")
    })

    it("ignores a bound that is not a number, and counts what it ignored", () => {
        const state = readTableState("?thermo.h298f=abc..100&thermo.s298=5&thermo.t=x&thermo.hf0k=1..2", "thermo", FACETS)
        expect(state.ranges).toEqual({ hf0k: { min: 1, max: 2 } })
        expect(state.covers).toBeNull()
        expect(state.ignored).toBe(3)
    })

    it("keeps no table key of any reserved name as a range", () => {
        for (const name of RESERVED_KEYS) expect(readTableState(`?thermo.${name}=1..2`, "thermo", FACETS).ranges[name]).toBeUndefined()
    })

    it("does not write an empty selection", () => {
        expect(writeTableState("", "thermo", FACETS, { ...EMPTY_STATE, filters: { level: { values: [] } } })).toBe("")
        expect(writeTableState("", "thermo", FACETS, EMPTY_STATE)).toBe("")
    })

    it("ignores a sort with no direction", () => {
        expect(readTableState("?thermo.level=lot_a.energy&thermo.sort=h298f", "thermo", FACETS).sort).toBeNull()
    })

    it("keeps every key that is not the table's own", () => {
        const next = writeTableState("?conformer=cg_1&selection=default&statmech.status=approved&thermo.status=old", "thermo", FACETS, { ...EMPTY_STATE, filters: { status: { values: ["new"] } } })
        expect(new URLSearchParams(next).getAll("conformer")).toEqual(["cg_1"])
        expect(new URLSearchParams(next).get("selection")).toBe("default")
        expect(new URLSearchParams(next).get("statmech.status")).toBe("approved")
        expect(new URLSearchParams(next).getAll("thermo.status")).toEqual(["new"])
    })
})

describe("useTableUrlState", () => {
    it("reads two tables on one page without collision", () => {
        mount("/?thermo.status=approved&statmech.status=rejected", ["thermo", "statmech"])
        expect(probe.api.thermo.state.filters.status.values).toEqual(["approved"])
        expect(probe.api.statmech.state.filters.status.values).toEqual(["rejected"])
        act(() => probe.api.thermo.setValues("status", ["not_reviewed"]))
        expect(search()).toBe("?statmech.status=rejected&thermo.status=not_reviewed")
    })

    it("keeps conformer and selection when it writes, and clears the hash", () => {
        mount("/?conformer=cg_1&selection=default#thermo-thm_a")
        act(() => probe.api.thermo.setValues("status", ["approved"]))
        expect(search()).toBe("?conformer=cg_1&selection=default&thermo.status=approved")
        expect(probe.where().hash).toBe("")
    })

    it("pushes a history entry per change, so Back undoes a filter", () => {
        mount("/")
        act(() => probe.api.thermo.setValues("status", ["approved"]))
        act(() => probe.api.thermo.setSort({ id: "h298f", desc: false }))
        expect(search()).toBe("?thermo.status=approved&thermo.sort=h298f.asc")
        act(() => probe.go(-1))
        expect(search()).toBe("?thermo.status=approved")
        act(() => probe.go(-1))
        expect(search()).toBe("")
    })

    it("clears every filter but keeps the sort", () => {
        mount("/?thermo.status=approved&thermo.level=lot_a&thermo.sort=s298.asc&conformer=cg_1")
        act(() => probe.api.thermo.clearAll())
        expect(search()).toBe("?conformer=cg_1&thermo.sort=s298.asc")
    })

    it("drops a value from the link that no record has, replacing the entry, and says how many", () => {
        mount("/?thermo.status=approved&thermo.level=lot_gone.energy&thermo.level=lot_a.energy&thermo.sort=nope.asc")
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = null
        act(() => { dropped = probe.api.thermo.reconcileLink(check({ status: known("approved"), level: known("lot_a.energy") }, { sortable: new Set(["h298f"]) })) })
        expect(dropped).toEqual({ values: 1, sort: true })
        expect(search()).toBe("?thermo.status=approved&thermo.level=lot_a.energy")
    })

    it("checks a table's link once per page load: what the reader set afterwards is never dropped, even after a remount", () => {
        mount("/?thermo.status=approved")
        act(() => { probe.api.thermo.reconcileLink(check({ status: known("approved") })) })
        act(() => probe.api.thermo.setValues("level", ["lot_set.energy"]))
        const address = search()
        cleanup()
        mount(`/${address}`)
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = { values: -1, sort: false }
        act(() => { dropped = probe.api.thermo.reconcileLink(check({ status: known("approved"), level: known("lot_other.energy") })) })
        expect(dropped).toBeNull()
        expect(probe.api.thermo.state.filters.level.values).toEqual(["lot_set.energy"])
        expect(search()).toBe("?thermo.status=approved&thermo.level=lot_set.energy")
    })

    it("checks each table and each path separately, and starts again after the registry is forgotten", () => {
        mount("/?thermo.status=gone&statmech.status=gone", ["thermo", "statmech"])
        act(() => { probe.api.thermo.reconcileLink(check({ status: known("approved") })) })
        expect(search()).toBe("?statmech.status=gone")
        act(() => { probe.api.statmech.reconcileLink(check({ status: known("approved") })) })
        expect(search()).toBe("")
        forgetCheckedLinks()
        cleanup()
        mount("/?thermo.status=gone")
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = null
        act(() => { dropped = probe.api.thermo.reconcileLink(check({ status: known("approved") })) })
        expect(dropped).toEqual({ values: 1, sort: false })
    })

    it("translates an older link's value through the facet, counts one that translates to nothing, and drops the role with the first write", () => {
        mount("/?thermo.program=ORCA&thermo.program=Gone&thermo.program.role=energy&thermo.level=lot_a&conformer=cg_1")
        const seen: [string, string | null][] = []
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = null
        act(() => {
            dropped = probe.api.thermo.reconcileLink(check({
                program: { known: new Set(["s_orca.energy"]), legacy: (value, role) => { seen.push([value, role]); return value === "ORCA" ? ["s_orca.energy"] : [] } },
                level: { known: new Set(["lot_a.energy"]), legacy: (value) => [`${value}.energy`] },
            }))
        })
        expect(seen).toEqual([["ORCA", "energy"], ["Gone", "energy"]])
        expect(dropped).toEqual({ values: 1, sort: false })
        expect(search()).toBe("?conformer=cg_1&thermo.level=lot_a.energy&thermo.program=s_orca.energy")
    })

    it("translates an older link even when the list is not whole, and drops nothing then", () => {
        mount("/?thermo.program=ORCA&thermo.status=gone&thermo.sort=nope.asc")
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = null
        act(() => {
            dropped = probe.api.thermo.reconcileLink(check({
                program: { known: new Set(), legacy: () => ["s_orca.energy"] }, status: known("approved"),
            }, { complete: false }))
        })
        expect(dropped).toEqual({ values: 0, sort: false })
        expect(search()).toBe("?thermo.status=gone&thermo.program=s_orca.energy&thermo.sort=nope.asc")
    })

    it("keeps the role of an older link's value that does not translate yet on a list that is not whole", () => {
        mount("/?thermo.program=ORCA&thermo.program.role=fitting&thermo.level=lot_a&conformer=cg_1")
        act(() => {
            probe.api.thermo.reconcileLink(check({
                program: { known: new Set(), legacy: () => [] }, level: { known: new Set(["lot_a.energy"]), legacy: (value) => [`${value}.energy`] },
            }, { complete: false }))
        })
        expect(search()).toBe("?conformer=cg_1&thermo.level=lot_a.energy&thermo.program=ORCA&thermo.program.role=fitting")
        expect(probe.api.thermo.state.filters.program).toEqual({ values: ["ORCA"], legacyRole: "fitting" })
    })

    it("leaves an older link alone when nothing in it translates yet on a list that is not whole", () => {
        mount("/?thermo.program=ORCA&thermo.program.role=fitting")
        act(() => { probe.api.thermo.reconcileLink(check({ program: { known: new Set(), legacy: () => [] } }, { complete: false })) })
        expect(search()).toBe("?thermo.program=ORCA&thermo.program.role=fitting")
    })

    it("moves a value its own facet cannot read to a facet that adopts it, and merges it with that facet's own values", () => {
        mount("/?thermo.program=s_ark&thermo.program=ORCA&thermo.fitting=MESS&conformer=cg_1")
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = null
        act(() => {
            dropped = probe.api.thermo.reconcileLink(check({
                program: { known: new Set(["ORCA"]), legacy: () => [] },
                fitting: { known: new Set(["Arkane", "MESS"]), adopts: "program", legacy: (value) => (value === "s_ark" ? ["Arkane"] : []) },
            }))
        })
        expect(dropped).toEqual({ values: 0, sort: false })
        expect(search()).toBe("?conformer=cg_1&thermo.program=ORCA&thermo.fitting=MESS&thermo.fitting=Arkane")
    })

    it("moves a value to the adopting facet when its own facet has no link at all, and drops it when nobody reads it", () => {
        mount("/?thermo.program=s_ark&thermo.program=s_gone&thermo.program.role=fitting")
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = null
        act(() => {
            dropped = probe.api.thermo.reconcileLink(check({
                program: { known: new Set(["ORCA"]), legacy: () => [] },
                fitting: { known: new Set(["Arkane"]), adopts: "program", legacy: (value, role) => (value === "s_ark" && role === "fitting" ? ["Arkane"] : []) },
            }))
        })
        expect(dropped).toEqual({ values: 1, sort: false })
        expect(search()).toBe("?thermo.fitting=Arkane")
    })

    it("keeps an untranslated value in place on a list that is not whole, and moves nothing then", () => {
        mount("/?thermo.program=s_gone")
        act(() => {
            probe.api.thermo.reconcileLink(check({
                program: { known: new Set(["ORCA"]), legacy: () => [] },
                fitting: { known: new Set(["Arkane"]), adopts: "program", legacy: () => [] },
            }, { complete: false }))
        })
        expect(search()).toBe("?thermo.program=s_gone")
    })

    it("sends a known value that carries an older role through the facet's legacy first, and leaves a known value with no role alone", () => {
        const program: FacetCheck = { known: new Set(["ORCA"]), legacy: (value, role) => (role === "energy" && value === "ORCA" ? ["ORCA"] : []) }
        mount("/?thermo.program=ORCA&thermo.program.role=fitting")
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = null
        act(() => { dropped = probe.api.thermo.reconcileLink(check({ program })) })
        expect(dropped).toEqual({ values: 1, sort: false })
        expect(search()).toBe("")
        forgetCheckedLinks()
        cleanup()
        mount("/?thermo.program=ORCA&thermo.program.role=energy")
        act(() => { dropped = probe.api.thermo.reconcileLink(check({ program })) })
        expect(dropped).toEqual({ values: 0, sort: false })
        expect(search()).toBe("?thermo.program=ORCA")
        forgetCheckedLinks()
        cleanup()
        mount("/?thermo.program=ORCA")
        const calls: string[] = []
        act(() => { dropped = probe.api.thermo.reconcileLink(check({ program: { known: new Set(["ORCA"]), legacy: (value) => { calls.push(value); return [] } } })) })
        expect(calls).toEqual([])
        expect(dropped).toEqual({ values: 0, sort: false })
        expect(search()).toBe("?thermo.program=ORCA")
    })

    it("removes a role that has no value, and counts it", () => {
        mount("/?thermo.program.role=fitting&conformer=cg_1")
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = null
        act(() => { dropped = probe.api.thermo.reconcileLink(check({ program: known("s_orca.energy") })) })
        expect(dropped).toEqual({ values: 1, sort: false })
        expect(search()).toBe("?conformer=cg_1")
    })

    it("builds a second change in one turn on the first, however the render has lagged", () => {
        mount("/")
        act(() => {
            probe.api.thermo.setValues("level", (current) => [...current, "lot_a.energy"])
            probe.api.thermo.setValues("level", (current) => [...current, "lot_b.energy"])
            probe.api.thermo.setGroup("level")
        })
        expect(search()).toBe("?thermo.level=lot_a.energy&thermo.level=lot_b.energy&thermo.group=level")
    })

    it("keeps both tables' drops and the page's own keys when they land in one turn", () => {
        mount("/?thermo.level=lot_gone.energy&statmech.level=lot_gone.energy&conformer=cg_1&selection=default", ["thermo", "statmech"])
        act(() => {
            probe.api.thermo.reconcileLink(check({ level: known("lot_a.energy") }))
            probe.api.statmech.reconcileLink(check({ level: known("lot_a.energy") }))
        })
        expect(search()).toBe("?conformer=cg_1&selection=default")
    })

    it("lets a write after a drop in one turn build on the drop", () => {
        mount("/?thermo.level=lot_gone.energy", ["thermo"])
        act(() => {
            probe.api.thermo.reconcileLink(check({ level: known("lot_a.energy") }))
            const next = new URLSearchParams(baseSearch(probe.where().search))
            next.set("conformer", "cg_1")
            probe.go(`/?${next}`)
        })
        expect(search()).toBe("?conformer=cg_1")
    })

    it("drops nothing and writes nothing when every value is present", () => {
        mount("/?thermo.status=approved")
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = null
        act(() => { dropped = probe.api.thermo.reconcileLink(check({ status: known("approved") })) })
        expect(dropped).toEqual({ values: 0, sort: false })
        expect(search()).toBe("?thermo.status=approved")
    })

    it("removes a filter that has no value left from the address", () => {
        mount("/?thermo.level=lot_a.energy&conformer=cg_1")
        act(() => probe.api.thermo.setValues("level", []))
        expect(search()).toBe("?conformer=cg_1")
    })
})

describe("view state in the hook", () => {
    it("writes and removes group, collapse, columns, unit, ranges and coverage under the table's own keys", () => {
        mount("/?conformer=cg_1")
        act(() => probe.api.thermo.setGroup("level"))
        act(() => probe.api.thermo.setIdentical(false))
        act(() => probe.api.thermo.setColumns({ show: ["hf0k"], hide: ["phase"] }))
        act(() => probe.api.thermo.setUnit("kcal"))
        act(() => probe.api.thermo.setCovers({ from: 1000 }))
        act(() => probe.api.thermo.setRange("h298f", { min: 80, max: 100 }))
        expect(search()).toBe("?conformer=cg_1&thermo.h298f=80..100&thermo.t=1000&thermo.group=level&thermo.identical=show&thermo.cols=%2Bhf0k%2C-phase&thermo.unit=kcal")
        act(() => probe.api.thermo.setGroup(null))
        act(() => probe.api.thermo.setIdentical(true))
        act(() => probe.api.thermo.setColumns({ show: [], hide: [] }))
        act(() => probe.api.thermo.setUnit(null))
        act(() => probe.api.thermo.setCovers(null))
        act(() => probe.api.thermo.setRange("h298f", null))
        expect(search()).toBe("?conformer=cg_1")
    })

    it("keeps two tables' view state apart", () => {
        mount("/?statmech.group=level", ["thermo", "statmech"])
        act(() => probe.api.thermo.setGroup("energy"))
        expect(search()).toBe("?statmech.group=level&thermo.group=energy")
        expect(probe.api.statmech.state.group).toBe("level")
    })

    it("replaces the history entry while a range is typed, and pushes one for a discrete change", () => {
        mount("/")
        act(() => probe.api.thermo.setGroup("level"))
        act(() => probe.api.thermo.setRange("h298f", { min: 8 }))
        act(() => probe.api.thermo.setRange("h298f", { min: 80 }))
        expect(search()).toBe("?thermo.h298f=80..&thermo.group=level")
        act(() => probe.go(-1))
        expect(search()).toBe("?thermo.group=level")
        act(() => probe.go(-1))
        expect(search()).toBe("")
    })

    it("clears filters, ranges and coverage together, and keeps the sort, group and columns", () => {
        mount("/?thermo.status=approved&thermo.h298f=1..2&thermo.t=300&thermo.sort=s298.asc&thermo.group=level")
        act(() => probe.api.thermo.clearAll())
        expect(search()).toBe("?thermo.sort=s298.asc&thermo.group=level")
    })

    it("drops an unknown group, unknown columns, a range on a column that is not numeric and a bound that was not a number, and says how many", () => {
        mount("/?thermo.group=nope&thermo.cols=%2Bhf0k%2C-ghost&thermo.h298f=1..2&thermo.phase=3..4&thermo.s298=x..2&thermo.unit=furlong")
        let dropped: ReturnType<TableStateApi["reconcileLink"]> = null
        act(() => {
            dropped = probe.api.thermo.reconcileLink(check({}, { valid: { numeric: new Set(["h298f", "s298"]), groups: new Set(["level"]), columns: new Set(["hf0k", "phase"]), units: new Set(["kj", "kcal"]) } }))
        })
        expect(dropped).toEqual({ values: 5, sort: false })
        expect(search()).toBe("?thermo.h298f=1..2&thermo.cols=%2Bhf0k")
    })
})
