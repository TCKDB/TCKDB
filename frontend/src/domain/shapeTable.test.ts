import { describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../api/scientificSchemas"
import type { ShapeCalculation, ShapeEnergy, ShapeRow } from "./conformerGallery"
import { numberCalculations } from "./shapeGrouping"
import { distinctDigits, groupShape, groupSpreads, shapeItems, shapeRowsOf } from "./shapeTable"

const level = (ref: string): LevelOfTheory => ({ method: "b3lyp", basis: "def2tzvp", level_of_theory_ref: ref }) as LevelOfTheory

function calculation(ref: string, extra: Partial<ShapeCalculation> = {}): ShapeCalculation {
    return { ref, type: "opt", levelRef: "lot_a", levelLabel: "b3lyp/def2tzvp", level: level("lot_a"), program: "Gaussian 16", programName: "Gaussian", programVersion: "16", workflowTool: null, review: "not_reviewed", ...extra }
}

function energy(ref: string, hartree: number | null, extra: Partial<ShapeEnergy> = {}): ShapeEnergy {
    return { ...calculation(ref, { type: "sp" }), kind: "sp", energyKind: "electronic_energy", hartree, ...extra }
}

const optEnergy = (ref: string, hartree: number | null, extra: Partial<ShapeEnergy> = {}) =>
    energy(ref, hartree, { type: "opt", kind: "opt", energyKind: "final_energy", ...extra })

const row = (foundBy: ShapeCalculation[], energies: ShapeEnergy[], observationRef = "co_1"): ShapeRow => ({ observationRef, foundBy, energies })

const table = (rows: ShapeRow[]) => {
    const items = shapeItems(rows)
    return { items, numbers: numberCalculations(rows), groups: groupShape(items, numberCalculations(rows)) }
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

describe("groupShape", () => {
    it("groups by level ref, program and workflow tool, in the order of each group's first calculation", () => {
        const { groups, numbers } = table([row(
            [calculation("c_opt"), calculation("c_freq", { type: "freq" })],
            [optEnergy("c_opt", -40.5), energy("c_sp", -40.9, { levelRef: "lot_b" }), energy("c_sp2", -40.9, { program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0" }), energy("c_sp3", -40.9, { workflowTool: "ARC 1.0" })],
        )])
        expect(groups.map((group) => group.items.map((item) => numbers.get(item.ref)))).toEqual([[1, 2], [3], [4], [5]])
    })

    it("collapses identical kind, energy kind, value and review into one row that keeps every member", () => {
        const { groups } = table([row([], [energy("c1", -40.1), energy("c2", -40.1), energy("c3", -40.2), energy("c4", -40.1, { review: "approved" })])])
        const rows = shapeRowsOf(groups[0].items, new Map([["c1", 1], ["c2", 2], ["c3", 3], ["c4", 4]]))
        expect(rows.map((entry) => entry.members.map((member) => member.ref))).toEqual([["c1", "c2"], ["c3"], ["c4"]])
    })

    it("orders rows by kind, then by the first calculation of the row", () => {
        const { groups, numbers } = table([row(
            [calculation("c_freq", { type: "freq" })],
            [energy("c_sp", -40.1), optEnergy("c_opt", -40.5)],
        )])
        const rows = shapeRowsOf(groups[0].items, numbers)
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
