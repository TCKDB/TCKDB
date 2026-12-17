import { describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../api/scientificSchemas"
import type { ShapeCalculation, ShapeEnergy, ShapeRow } from "./conformerGallery"
import { calculationOrder } from "./shapeGrouping"
import { calculationLinkNames, distinctDigits, groupShape, groupSpreads, memberDates, shapeIdentity, shapeItems, shapeRowsOf, shapeTableItems } from "./shapeTable"

const level = (ref: string): LevelOfTheory => ({ method: "b3lyp", basis: "def2tzvp", level_of_theory_ref: ref }) as LevelOfTheory

function calculation(ref: string, extra: Partial<ShapeCalculation> = {}): ShapeCalculation {
    return { ref, type: "opt", levelRef: "lot_a", levelLabel: "b3lyp/def2tzvp", level: level("lot_a"), program: "Gaussian 16", programName: "Gaussian", programVersion: "16", workflowTool: null, review: "not_reviewed", createdAt: null, ...extra }
}

function energy(ref: string, hartree: number | null, extra: Partial<ShapeEnergy> = {}): ShapeEnergy {
    return { ...calculation(ref, { type: "sp" }), kind: "sp", energyKind: "electronic_energy", hartree, ...extra }
}

const optEnergy = (ref: string, hartree: number | null, extra: Partial<ShapeEnergy> = {}) =>
    energy(ref, hartree, { type: "opt", kind: "opt", energyKind: "final_energy", ...extra })

const row = (foundBy: ShapeCalculation[], energies: ShapeEnergy[], observationRef = "co_1"): ShapeRow => ({ observationRef, foundBy, energies })

const table = (rows: ShapeRow[]) => {
    const items = shapeItems(rows)
    return { items, order: calculationOrder(rows), groups: groupShape(items, calculationOrder(rows)) }
}

describe("shapeItems", () => {
    it("lists an optimisation once, with its energy, when the observation finds it and an energy read names it", () => {
        const items = shapeItems([row([calculation("c_opt"), calculation("c_freq", { type: "freq" })], [optEnergy("c_opt", -40.5)])])
        expect(items.map((item) => item.ref)).toEqual(["c_opt", "c_freq"])
        expect(items[0].energy?.hartree).toBe(-40.5)
        expect(items[1].energy).toBeNull()
    })

    it("lists a calculation of one observation met again in another once", () => {
        const items = shapeItems([row([calculation("c_a")], [], "co_1"), row([calculation("c_a")], [], "co_2")])
        expect(items).toHaveLength(1)
    })

    it("gives an optimisation without an energy read an energy of none, not a calculation with no energy", () => {
        const [item] = shapeItems([row([calculation("c_opt")], [])])
        expect(item.energy).toEqual(expect.objectContaining({ kind: "opt", hartree: null }))
    })

    it("keeps the calculation's own review while the energy records are not loaded", () => {
        const [item] = shapeItems([row([calculation("c_opt", { review: "approved" })], [optEnergy("c_opt", -1, { review: null })])])
        expect(item.review).toBe("approved")
    })

    it("prefers the energy record's review once it is read", () => {
        const [item] = shapeItems([row([calculation("c_opt", { review: "not_reviewed" })], [optEnergy("c_opt", -1, { review: "rejected" })])])
        expect(item.review).toBe("rejected")
    })
})

describe("shapeItems keeps the deposit time", () => {
    it("copies createdAt from listed calculations and from energies", () => {
        const items = shapeItems([row([calculation("c_f", { type: "freq", createdAt: "2026-11-09T18:33:55" })], [energy("c_sp", -1, { createdAt: "2026-11-10T08:10:12" })])])
        expect(items.map((item) => item.createdAt)).toEqual(["2026-11-09T18:33:55", "2026-11-10T08:10:12"])
    })
})

describe("memberDates", () => {
    const at = (createdAt: string | null) => calculation("c", { createdAt })

    it("is null for one member and for members deposited on the same day", () => {
        expect(memberDates([at("2026-11-09T01:00:00")])).toBeNull()
        expect(memberDates([at("2026-11-09T01:00:00"), at("2026-11-09T23:59:59.5")])).toBeNull()
        expect(memberDates([at(null), at(null)])).toBeNull()
    })

    it("gives each member's day when they differ, and says when one is missing", () => {
        expect(memberDates([at("2026-11-09T18:33:55.037105"), at("2026-11-10T08:10:12")])).toEqual(["2026-11-09", "2026-11-10"])
        expect(memberDates([at("2026-11-09T18:33:55"), at(null)])).toEqual(["2026-11-09", "date not recorded"])
    })
})

describe("calculationLinkNames", () => {
    const namesOf = (rows: ShapeRow[]) => {
        const items = shapeTableItems(shapeItems(rows), calculationOrder(rows))
        return calculationLinkNames(items, items.flatMap((item) => (item.level ? [item.level] : [])))
    }

    it("says kind, level, program and energy, and the place of a member in its row", () => {
        const names = namesOf([row([], [energy("c1", -40.1), energy("c2", -40.1), optEnergy("c3", -40.5)])])
        expect(names.get("c1")).toBe("View calculation: single-point energy, b3lyp/def2tzvp, Gaussian 16, −40.100000 hartree, 1 of 2")
        expect(names.get("c2")).toBe("View calculation: single-point energy, b3lyp/def2tzvp, Gaussian 16, −40.100000 hartree, 2 of 2")
        expect(names.get("c3")).toBe("View calculation: optimisation, b3lyp/def2tzvp, Gaussian 16, −40.500000 hartree")
    })

    it("names a level by the catalogue spelling its fragment carries", () => {
        const named = { method: "wb97x-d3", basis: "def2tzvp", level_of_theory_ref: "lot_n", method_name: "ωB97X-D3", basis_name: "def2-TZVP" } as unknown as LevelOfTheory
        const names = namesOf([row([], [energy("c1", -40.1, { levelRef: "lot_n", level: named })])])
        expect(names.get("c1")).toBe("View calculation: single-point energy, ωB97X-D3/def2-TZVP, Gaussian 16, −40.100000 hartree")
    })

    it("says what is missing and names the tool and an unusual kind of energy", () => {
        const names = namesOf([row([calculation("c_f", { type: "freq", level: null, levelRef: null, levelLabel: null, program: null, workflowTool: "ARC 1.0" })], [energy("c_sp", null, { energyKind: "correction" })])])
        expect(names.get("c_f")).toBe("View calculation: frequency, level not recorded, program not recorded, run by ARC 1.0, no energy")
        expect(names.get("c_sp")).toBe("View calculation: single-point energy (correction), b3lyp/def2tzvp, Gaussian 16, energy not recorded")
    })

    it("tells apart calculations that read alike, by review, then deposit day, then place", () => {
        const names = namesOf([row([], [
            energy("a1", -40.1), energy("a2", -40.1, { review: "approved" }),
            energy("b1", -40.2, { review: "approved", levelRef: "lot_x", createdAt: "2026-11-09T01:00:00" }),
            energy("b2", -40.2, { review: "approved", levelRef: "lot_y", createdAt: "2026-11-10T01:00:00" }),
            energy("d1", -40.3, { review: "approved", levelRef: "lot_p" }),
            energy("d2", -40.3, { review: "approved", levelRef: "lot_q" }),
        ])])
        const all = [...names.values()]
        expect(new Set(all).size).toBe(all.length)
        expect(names.get("a2")).toContain("approved")
        expect(names.get("b1")).toContain("2026-11-09")
        expect(names.get("d1")).toContain("1 of 2 alike")
        expect(names.get("d2")).toContain("2 of 2 alike")
        expect(all.join(" ")).not.toMatch(/\b(a1|b2|lot_x)\b/)
    })
})

describe("groupShape", () => {
    it("groups by level ref, program and workflow tool, in the order of each group's first calculation", () => {
        const { groups, order } = table([row(
            [calculation("c_opt"), calculation("c_freq", { type: "freq" })],
            [optEnergy("c_opt", -40.5), energy("c_sp", -40.9, { levelRef: "lot_b" }), energy("c_sp2", -40.9, { program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" }), energy("c_sp3", -40.9, { workflowTool: "ARC 1.0" })],
        )])
        expect(groups.map((group) => group.items.map((item) => order.get(item.ref)))).toEqual([[1, 2], [3], [4], [5]])
    })

    it("collapses identical kind, energy kind, value and review into one row that keeps every member", () => {
        const { groups } = table([row([], [energy("c1", -40.1), energy("c2", -40.1), energy("c3", -40.2), energy("c4", -40.1, { review: "approved" })])])
        const rows = shapeRowsOf(groups[0].items, new Map([["c1", 1], ["c2", 2], ["c3", 3], ["c4", 4]]))
        expect(rows.map((entry) => entry.members.map((member) => member.ref))).toEqual([["c1", "c2"], ["c3"], ["c4"]])
    })

    it("orders rows by kind, then by the first calculation of the row", () => {
        const { groups, order } = table([row(
            [calculation("c_freq", { type: "freq" })],
            [energy("c_sp", -40.1), optEnergy("c_opt", -40.5)],
        )])
        const rows = shapeRowsOf(groups[0].items, order)
        expect(rows.map((entry) => entry.type)).toEqual(["opt", "freq", "sp"])
    })

    it("counts the distinct calculations of the group", () => {
        const { groups } = table([row([calculation("c_opt")], [optEnergy("c_opt", -1), energy("c_sp", -2)])])
        expect(groups[0].items).toHaveLength(2)
    })
})

describe("spreads of a group", () => {
    it("states one spread per kind with two or more energies, and none across programs", () => {
        const { groups } = table([row([], [
            energy("c1", -40.1), energy("c2", -40.0), optEnergy("c3", -40.5),
            energy("c4", -40.0, { program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" }),
        ])])
        expect(groups).toHaveLength(2)
        const [first, second] = groups
        expect(groupSpreads(first.items).map((line) => [line.kind, line.count])).toEqual([["sp", 2]])
        expect(groupSpreads(second.items)).toEqual([])
    })
})

describe("distinctDigits", () => {
    it("keeps six decimals for values that already read apart", () => {
        expect(distinctDigits([-39.5, -39.6])).toEqual([6, 6])
    })

    it("adds the fewest decimals that tell values apart, only for those that read alike", () => {
        expect(distinctDigits([-39.858747308, -39.8587473054, -38.5])).toEqual([9, 9, 6])
    })

    it("treats the same value twice as one value", () => {
        expect(distinctDigits([-1.5, -1.5])).toEqual([6, 6])
    })
})

describe("shapeTableItems", () => {
    const itemsOf = (rows: ShapeRow[]) => shapeTableItems(shapeItems(rows), calculationOrder(rows))

    it("lists every calculation once, by group in the order of its first calculation, then by kind, then by the archive's order", () => {
        const items = itemsOf([row(
            [calculation("c_freq", { type: "freq" })],
            [energy("c_sp", -40.1), optEnergy("c_opt", -40.5), energy("c_orca", -40.9, { levelRef: "lot_b", program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" }), energy("c_sp2", -40.2)],
        )])
        expect(items.map((item) => item.ref)).toEqual(["c_opt", "c_freq", "c_sp", "c_sp2", "c_orca"])
    })

    it("gives each calculation the decimals distinctDigits gives the energies of its kind in the whole table", () => {
        const values = [-39.858747308, -39.8587473054, -38.5]
        const items = itemsOf([row([], values.map((value, index) => energy(`c${index}`, value)))])
        const expected = Math.max(...distinctDigits(values))
        expect(items.map((item) => item.digits)).toEqual([expected, expected, expected])
        const mixed = itemsOf([row([], [energy("a", -39.858747308), energy("b", -39.8587473054), optEnergy("c", -40.5)])])
        expect(mixed.find((item) => item.ref === "c")?.digits).toBe(6)
    })

    it("gives each calculation its method: its level and program, and no tool", () => {
        const [item] = itemsOf([row([], [energy("c1", -40.1, { workflowTool: "ARC 1.0" })])])
        expect(item.method.style).toBe("calculation")
        expect(item.method.roles[0].program).toMatchObject({ name: "Gaussian", version: "16" })
        expect(item.method.tool).toBeNull()
    })
})

describe("shapeIdentity", () => {
    it("is shared exactly by the calculations shapeRowsOf puts in one row of one group", () => {
        const { groups, items } = table([row([], [
            energy("c1", -40.1), energy("c2", -40.1), energy("c3", -40.2), energy("c4", -40.1, { review: "approved" }),
            energy("c5", -40.1, { program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" }),
            energy("c6", -40.1, { workflowTool: "ARC 1.0" }), energy("c7", -40.1, { energyKind: "correction" }),
        ])])
        const merged = groups.flatMap((group) => shapeRowsOf(group.items, new Map(items.map((item, index) => [item.ref, index])))).map((entry) => entry.members.map((member) => member.ref))
        const byIdentity = new Map<string, string[]>()
        for (const item of items) byIdentity.set(shapeIdentity(item), [...(byIdentity.get(shapeIdentity(item)) ?? []), item.ref])
        expect([...byIdentity.values()].sort()).toEqual(merged.sort())
        expect(byIdentity.get(shapeIdentity(items[0]))).toEqual(["c1", "c2"])
    })
})
