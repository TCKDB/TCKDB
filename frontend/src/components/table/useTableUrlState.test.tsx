import { act, cleanup, render, screen } from "@testing-library/react"
import { useEffect } from "react"
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import { LocationProbe } from "../../test/LocationProbe"
import { baseSearch } from "./pendingSearch"
import { EMPTY_STATE, readTableState, RESERVED_KEYS, useTableUrlState, writeTableState, type FacetShape, type TableStateApi } from "./useTableUrlState"

afterEach(cleanup)

const FACETS: FacetShape[] = [
    { id: "status" },
    { id: "level", roles: ["energy", "geometry", "frequency", "any"], defaultRole: "energy" },
    { id: "program", roles: ["any", "energy", "geometry", "fitting"], defaultRole: "any" },
    { id: "tool" },
]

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
    it("round-trips status, level with its role, program, tool and sort", () => {
        const text = "?thermo.status=approved&thermo.level=lot_a&thermo.level=lot_b&thermo.level.role=geometry&thermo.program=ORCA&thermo.tool=ARC&thermo.sort=h298f.desc"
        const state = readTableState(text, "thermo", FACETS)
        expect(state.filters).toEqual({
            status: { role: "", values: ["approved"] },
            level: { role: "geometry", values: ["lot_a", "lot_b"] },
            program: { role: "any", values: ["ORCA"] },
            tool: { role: "", values: ["ARC"] },
        })
        expect(state.sort).toEqual({ id: "h298f", desc: true })
        expect(writeTableState("", "thermo", FACETS, state)).toBe(text)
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

    it("does not write defaults: the default role and an empty selection leave no key", () => {
        const state = readTableState("?thermo.level=lot_a&thermo.level.role=energy", "thermo", FACETS)
        expect(writeTableState("", "thermo", FACETS, state)).toBe("?thermo.level=lot_a")
        expect(writeTableState("", "thermo", FACETS, EMPTY_STATE)).toBe("")
    })

    it("falls back to the default role for one it does not know, and ignores a sort with no direction", () => {
        const state = readTableState("?thermo.level=lot_a&thermo.level.role=nonsense&thermo.sort=h298f", "thermo", FACETS)
        expect(state.filters.level.role).toBe("energy")
        expect(state.sort).toBeNull()
    })

    it("keeps every key that is not the table's own", () => {
        const next = writeTableState("?conformer=cg_1&selection=default&statmech.status=approved&thermo.status=old", "thermo", FACETS, { ...EMPTY_STATE, filters: { status: { role: "", values: ["new"] } } })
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

    it("moves the selection to another role without losing the values, and writes the role only when it is not the default", () => {
        mount("/")
        act(() => probe.api.thermo.setValues("level", ["lot_a"]))
        act(() => probe.api.thermo.setRole("level", "geometry"))
        expect(search()).toBe("?thermo.level=lot_a&thermo.level.role=geometry")
        act(() => probe.api.thermo.setRole("level", "energy"))
        expect(search()).toBe("?thermo.level=lot_a")
    })

    it("clears every filter but keeps the sort", () => {
        mount("/?thermo.status=approved&thermo.level=lot_a&thermo.sort=s298.asc&conformer=cg_1")
        act(() => probe.api.thermo.clearAll())
        expect(search()).toBe("?conformer=cg_1&thermo.sort=s298.asc")
    })

    it("drops a value that matches no row, replacing the entry, and says how many", () => {
        mount("/?thermo.status=approved&thermo.level=lot_gone&thermo.level=lot_a&thermo.sort=nope.asc")
        let dropped = { values: 0, sort: false }
        act(() => { dropped = probe.api.thermo.dropStale({ status: new Set(["approved"]), level: new Set(["lot_a"]) }, new Set(["h298f"])) })
        expect(dropped).toEqual({ values: 1, sort: true })
        expect(search()).toBe("?thermo.status=approved&thermo.level=lot_a")
    })

    it("drops the role of a filter whose every value was dropped", () => {
        mount("/?thermo.level=lot_gone&thermo.level.role=geometry&conformer=cg_1")
        act(() => { probe.api.thermo.dropStale({ level: new Set(["lot_a"]) }, new Set()) })
        expect(search()).toBe("?conformer=cg_1")
    })

    it("keeps both tables' drops and the page's own keys when they land in one turn", async () => {
        mount("/?thermo.level=lot_gone&statmech.level=lot_gone&conformer=cg_1&selection=default", ["thermo", "statmech"])
        act(() => {
            probe.api.thermo.dropStale({ level: new Set(["lot_a"]) }, new Set())
            probe.api.statmech.dropStale({ level: new Set(["lot_a"]) }, new Set())
        })
        expect(search()).toBe("?conformer=cg_1&selection=default")
    })

    it("lets a write after a drop in one turn build on the drop", () => {
        mount("/?thermo.level=lot_gone&thermo.level.role=geometry", ["thermo"])
        act(() => {
            probe.api.thermo.dropStale({ level: new Set(["lot_a"]) }, new Set())
            const next = new URLSearchParams(baseSearch(probe.where().search))
            next.set("conformer", "cg_1")
            probe.go(`/?${next}`)
        })
        expect(search()).toBe("?conformer=cg_1")
    })

    it("drops nothing when every value is present", () => {
        mount("/?thermo.status=approved")
        let dropped = { values: -1, sort: true }
        act(() => { dropped = probe.api.thermo.dropStale({ status: new Set(["approved"]) }, new Set()) })
        expect(dropped).toEqual({ values: 0, sort: false })
        expect(search()).toBe("?thermo.status=approved")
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
        let dropped = { values: 0, sort: false }
        act(() => {
            dropped = probe.api.thermo.dropStale({}, new Set(), { numeric: new Set(["h298f", "s298"]), groups: new Set(["level"]), columns: new Set(["hf0k", "phase"]), units: new Set(["kj", "kcal"]) })
        })
        expect(dropped).toEqual({ values: 5, sort: false })
        expect(search()).toBe("?thermo.h298f=1..2&thermo.cols=%2Bhf0k")
    })
})
