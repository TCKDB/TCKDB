import { act, cleanup, render, screen } from "@testing-library/react"
import { useEffect } from "react"
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import { LocationProbe } from "../../test/LocationProbe"
import { baseSearch } from "./pendingSearch"
import { readTableState, useTableUrlState, writeTableState, type FacetShape, type TableStateApi } from "./useTableUrlState"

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

    it("does not write defaults: the default role and an empty selection leave no key", () => {
        const state = readTableState("?thermo.level=lot_a&thermo.level.role=energy", "thermo", FACETS)
        expect(writeTableState("", "thermo", FACETS, state)).toBe("?thermo.level=lot_a")
        expect(writeTableState("", "thermo", FACETS, { filters: {}, sort: null })).toBe("")
    })

    it("falls back to the default role for one it does not know, and ignores a sort with no direction", () => {
        const state = readTableState("?thermo.level=lot_a&thermo.level.role=nonsense&thermo.sort=h298f", "thermo", FACETS)
        expect(state.filters.level.role).toBe("energy")
        expect(state.sort).toBeNull()
    })

    it("keeps every key that is not the table's own", () => {
        const next = writeTableState("?conformer=cg_1&selection=default&statmech.status=approved&thermo.status=old", "thermo", FACETS, { filters: { status: { role: "", values: ["new"] } }, sort: null })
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
