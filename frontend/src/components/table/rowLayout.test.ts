import { describe, expect, it } from "vitest"
import { columnRange, layoutRows } from "./rowLayout"

type Row = { id: string; group: string; same: string; n: number | null }
const rows = (...specs: [string, string, string, number | null][]): Row[] => specs.map(([id, group, same, n]) => ({ id, group, same, n }))
const archive = rows(["a", "x", "s1", 1], ["b", "y", "s2", 5], ["c", "x", "s1", 3], ["d", "y", "s3", null], ["e", "x", "s4", 2])
const index = (row: Row) => archive.findIndex((candidate) => candidate.id === row.id)
const ids = (items: ReturnType<typeof layoutRows<Row>>[number]["items"]) => items.map((item) => (item.kind === "row" ? item.row.id : `[${item.rows.map((row) => row.id).join("")}]`))

describe("layoutRows", () => {
    it("is one unnamed group in the given order when nothing groups or collapses", () => {
        const layout = layoutRows(archive, index, null, null)
        expect(layout).toHaveLength(1)
        expect(layout[0].key).toBeNull()
        expect(ids(layout[0].items)).toEqual(["a", "b", "c", "d", "e"])
    })

    it("orders groups by where their first record sits in the archive, whatever the sort", () => {
        const sortedDescending = [...archive].sort((p, q) => (q.n ?? -1) - (p.n ?? -1))
        const layout = layoutRows(sortedDescending, index, (row) => row.group, null)
        expect(layout.map((group) => group.key)).toEqual(["x", "y"])
        expect(layout[0].rows.map((row) => row.id)).toEqual(["c", "e", "a"])
        expect(layout[1].rows.map((row) => row.id)).toEqual(["b", "d"])
    })

    it("orders groups by their first shown record when a filter hides the earlier ones", () => {
        const shown = archive.filter((row) => row.id !== "a")
        expect(layoutRows(shown, index, (row) => row.group, null).map((group) => group.key)).toEqual(["y", "x"])
    })

    it("collapses identical rows into one item at the first member's place, members in order", () => {
        const layout = layoutRows(archive, index, null, (row) => row.same)
        expect(ids(layout[0].items)).toEqual(["[ac]", "b", "d", "e"])
    })

    it("never collapses across a group boundary", () => {
        const layout = layoutRows(archive, index, (row) => row.group, () => "all the same")
        expect(layout.map((group) => ids(group.items))).toEqual([["[ace]"], ["[bd]"]])
        const mixed = layoutRows(archive, index, (row) => row.group, (row) => (row.id === "a" || row.id === "b" ? "same" : row.id))
        expect(mixed.map((group) => ids(group.items))).toEqual([["a", "c", "e"], ["b", "d"]])
    })

    it("keeps a single row with a unique identity as a plain row", () => {
        const layout = layoutRows(archive, index, null, (row) => row.id)
        expect(ids(layout[0].items)).toEqual(["a", "b", "c", "d", "e"])
    })
})

describe("columnRange", () => {
    it("is the smallest and largest value, how many rows state one and how many do not", () => {
        expect(columnRange(archive, (row) => row.n)).toEqual({ min: 1, max: 5, present: 4, absent: 1 })
    })

    it("has no minimum or maximum when no row states a value, and never computes a mean", () => {
        expect(columnRange([archive[3]], (row) => row.n)).toEqual({ min: null, max: null, present: 0, absent: 1 })
        expect(Object.keys(columnRange(archive, (row) => row.n)).sort()).toEqual(["absent", "max", "min", "present"])
    })
})
