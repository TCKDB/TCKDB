import { describe, expect, it } from "vitest"
import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { ShapeCalculation, ShapeEnergy, ShapeRow } from "../../domain/conformerGallery"
import { familyToken } from "../../domain/methodSummary"
import { shapeItems, type ShapeItem } from "../../domain/shapeTable"
import { RESERVED_KEYS } from "./useTableUrlState"
import type { FacetOptionDef } from "./columns"
import { optionNameKey, orphanLabel, SHAPE_FACETS, shapeFacetsFor } from "./shapeFacets"

const level = (ref: string, basis = "def2tzvp", extra: Record<string, unknown> = {}): LevelOfTheory => ({ method: "b3lyp", basis, level_of_theory_ref: ref, ...extra }) as LevelOfTheory

function calculation(ref: string, extra: Partial<ShapeCalculation> = {}): ShapeCalculation {
    return { ref, type: "opt", levelRef: "lot_a", levelLabel: "b3lyp/def2tzvp", level: level("lot_a"), program: "Gaussian 16", programName: "Gaussian", programVersion: "16", workflowTool: null, review: "not_reviewed", createdAt: null, ...extra }
}

function energy(ref: string, hartree: number | null, extra: Partial<ShapeEnergy> = {}): ShapeEnergy {
    return { ...calculation(ref, { type: "sp" }), kind: "sp", energyKind: "electronic_energy", hartree, ...extra }
}

const SHAPE: ShapeRow[] = [{
    observationRef: "co_1",
    foundBy: [calculation("c_opt"), calculation("c_freq", { type: "freq" })],
    energies: [
        energy("c_opt", -40.5, { type: "opt", kind: "opt", energyKind: "final_energy" }),
        energy("c_sp1", -40.9, { levelRef: "lot_b", level: level("lot_b", "cc-pvtz"), levelLabel: "b3lyp/cc-pvtz", program: "ORCA 6.0.0", programName: "ORCA", programVersion: "6.0.0", review: "approved" }),
        energy("c_sp2", -40.8, { levelRef: "lot_b", level: level("lot_b", "cc-pvtz"), levelLabel: "b3lyp/cc-pvtz", program: null, programName: null, programVersion: null }),
    ],
}]
const items = shapeItems(SHAPE)
const facet = (id: string) => SHAPE_FACETS.find((candidate) => candidate.id === id)!


/** The calculations that have one of `tokens` for the facet: what a ticked option keeps, read from the facet's own values. */
const keeping = (list: readonly ShapeItem[], facetId: string, tokens: readonly string[]): ShapeItem[] =>
    list.filter((item) => facet(facetId).values(item).some((token) => tokens.includes(token)))

/** How many calculations have the option, from the facet's values. */
const countOf = (list: readonly ShapeItem[], facetId: string, option: FacetOptionDef): number => keeping(list, facetId, option.tokens).length

describe("the shape facets", () => {
    it("are Kind, Level of theory, Electronic structure program, Program version and Review status, under ids no table key reserves for itself except as a facet", () => {
        expect(SHAPE_FACETS.map((entry) => entry.label)).toEqual(["Kind", "Level of theory", "Electronic structure program", "Program version", "Review status"])
        expect(facet("program").chipLabel).toBe("Electronic structure program")
        expect(facet("version").more).toBe(true)
        expect(SHAPE_FACETS.filter((entry) => entry.more).map((entry) => entry.id)).toEqual(["version"])
        expect(SHAPE_FACETS.map((entry) => entry.id)).toEqual(["kind", "level", "program", "version", "status"])
        expect(RESERVED_KEYS).not.toContain("kind")
    })

    it("offers the kinds in the order optimisation, frequency, single point, with words", () => {
        const options = facet("kind").options(items)
        expect(options.map((option) => [option.id, option.label])).toEqual([["opt", "Optimisation"], ["freq", "Frequency"], ["sp", "Single-point energy"]])
    })

    it("offers a level by the token of its family and names it by method and basis", () => {
        const options = facet("level").options(items)
        expect(options.map((option) => option.id).sort()).toEqual(["b3lyp/cc-pvtz", "b3lyp/def2tzvp"])
        expect(options.map((option) => option.label).sort()).toEqual(["b3lyp/cc-pvtz", "b3lyp/def2tzvp"])
    })

    it("adds the qualifier that tells two levels apart when they would read alike", () => {
        const alike = shapeItems([{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -1, { levelRef: "lot_x", level: level("lot_x", "def2tzvp", { dispersion: "d3bj" }) }),
            energy("c2", -1, { levelRef: "lot_y", level: level("lot_y", "def2tzvp") }),
        ] }])
        const labels = facet("level").options(alike).map((option) => option.label)
        expect(labels).toHaveLength(2)
        expect(new Set(labels).size).toBe(2)
    })

    describe("names levels the way the entry tables do", () => {
        const named = (ref: string, method: string, basis: string, extra: Record<string, unknown> = {}) =>
            energy(ref, -1, { levelRef: `lot_${ref}`, level: level(`lot_${ref}`, basis, { method, method_name: "ωB97X-D3", basis_name: "def2-TZVP", ...extra }), levelLabel: `${method}/${basis}` })

        it("offers one option for two spellings the catalogue names alike", () => {
            const alike = shapeItems([{ observationRef: "co_1", foundBy: [], energies: [
                named("p", "wb97x-d3", "def2tzvp"),
                named("q", "wB97X-D3", "def2-TZVP"),
            ] }])
            const options = facet("level").options(alike)
            expect(options).toHaveLength(1)
            expect(options[0].label).toBe("ωB97X-D3/def2-TZVP")
            expect(keeping(alike, "level", options[0].tokens).map((item) => item.ref)).toEqual(["p", "q"])
            expect(options.map((option) => [option.label, countOf(alike, "level", option)])).toEqual([["ωB97X-D3/def2-TZVP", 2]])
        })

        it("lists the spin treatments of one level under one option", () => {
            const spins = shapeItems([{ observationRef: "co_1", foundBy: [], energies: [
                energy("s1", -1, { levelRef: "lot_s1", level: level("lot_s1", "def2tzvp", { spin_treatment: "restricted" }) }),
                energy("s2", -1, { levelRef: "lot_s2", level: level("lot_s2", "def2tzvp", { spin_treatment: "unrestricted" }) }),
                energy("s3", -1, { levelRef: "lot_s3", level: level("lot_s3", "def2tzvp") }),
            ] }])
            const options = facet("level").options(spins)
            expect(options).toHaveLength(1)
            expect(options[0].label).toBe("b3lyp/def2tzvp")
            expect(keeping(spins, "level", options[0].tokens).map((item) => item.ref)).toEqual(["s1", "s2", "s3"])
        })

        it("keeps a method spelled with a spin prefix apart from the catalogue method", () => {
            const apart = shapeItems([{ observationRef: "co_1", foundBy: [], energies: [
                energy("u", -1, { levelRef: "lot_u", level: level("lot_u", "def2tzvp", { method: "UB3LYP" }) }),
                energy("r", -1, { levelRef: "lot_r", level: level("lot_r", "def2tzvp", { method_name: "B3LYP", basis_name: "def2-TZVP" }) }),
            ] }])
            expect(facet("level").options(apart).map((option) => option.label).sort()).toEqual(["B3LYP/def2-TZVP", "UB3LYP/def2tzvp"])
        })

        it("keeps levels that differ in a dispersion correction apart", () => {
            const apart = shapeItems([{ observationRef: "co_1", foundBy: [], energies: [
                named("d", "wb97x-d3", "def2tzvp", { dispersion: "d3bj" }),
                named("n", "wb97x-d3", "def2tzvp"),
            ] }])
            expect(new Set(facet("level").options(apart).map((option) => option.label)).size).toBe(2)
        })

        it("reads an older link's level ref or label as the token of that level's family", () => {
            const legacy = facet("level").legacy!
            const token = (ref: string) => familyToken(items.find((item) => item.levelRef === ref)!.level!)
            expect(legacy(items, "lot_b", null)).toEqual([token("lot_b")])
            expect(legacy(items, "b3lyp/cc-pvtz", null)).toEqual([token("lot_b")])
            expect(legacy(items, "lot_gone", null)).toEqual([])
        })
    })

    it("lists two releases of one program as one program and tells them apart by version", () => {
        const releases = shapeItems([{ observationRef: "co_1", foundBy: [], energies: [
            energy("c1", -1, { program: "Q-Chem 5.4", programName: "Q-Chem", programVersion: "5.4" }),
            energy("c2", -1, { program: "Q-Chem 6.1", programName: "Q-Chem", programVersion: "6.1" }),
            energy("c3", -1, { program: "Q-Chem", programName: "Q-Chem", programVersion: null }),
        ] }])
        expect(facet("program").options(releases).map((option) => option.label)).toEqual(["Q-Chem"])
        expect(facet("version").options(releases).map((option) => option.label).sort()).toEqual(["Q-Chem (version not recorded)", "Q-Chem 5.4", "Q-Chem 6.1"])
        const [token61] = facet("version").options(releases).find((option) => option.label === "Q-Chem 6.1")!.tokens
        expect(token61).toBe("Q-Chem 6.1")
        expect(keeping(releases, "version", [token61]).map((item) => item.ref)).toEqual(["c2"])
        expect(keeping(releases, "program", ["Q-Chem"])).toHaveLength(3)
    })

    it("says none recorded for a missing program and a missing review", () => {
        const program = facet("program").options(items)
        expect(program.map((option) => option.label).sort()).toEqual(["Gaussian", "ORCA", "none recorded"])
        expect(facet("version").options(items).map((option) => option.label).sort()).toEqual(["Gaussian 16", "ORCA 6"])
        const status = facet("status").options(shapeItems([{ observationRef: "co_1", foundBy: [], energies: [energy("c1", -1, { review: null })] }]))
        expect(status.map((option) => option.label)).toEqual(["not recorded"])
    })
})

describe("what each facet's values keep", () => {
    const refs = (facetId: string, tokens: string[]) => keeping(items, facetId, tokens).map((item) => item.ref)

    it("keeps an item with any ticked value of one facet", () => {
        expect(refs("kind", ["opt", "freq"])).toEqual(["c_opt", "c_freq"])
    })

    it("gives every calculation a value among the tokens its facet offers", () => {
        for (const entry of SHAPE_FACETS) {
            const offered = new Set(entry.options(items).flatMap((option) => option.tokens))
            for (const item of items) for (const token of entry.values(item)) expect(offered, `${entry.id} ${item.ref}`).toContain(token)
        }
    })

    it("gives a calculation with no program no version token, so a version filter never matches it", () => {
        const noProgram = items.find((item) => item.ref === "c_sp2")!
        expect(facet("version").values(noProgram)).toEqual([])
        expect(refs("version", ["ORCA 6"])).toEqual(["c_sp1"])
    })

    it("filters on a missing program by the none value", () => {
        expect(refs("program", ["~none"])).toEqual(["c_sp2"])
    })

    it("counts the calculations of each option", () => {
        expect(facet("kind").options(items).map((option) => [option.id, countOf(items, "kind", option)])).toEqual([["opt", 1], ["freq", 1], ["sp", 2]])
        expect(facet("level").options(items).map((option) => [option.id, countOf(items, "level", option)]).sort()).toEqual([["b3lyp/cc-pvtz", 2], ["b3lyp/def2tzvp", 2]])
    })
})

describe("the words of a ticked value no calculation has", () => {
    it("are the words it was last offered with", () => {
        const names = new Map([[optionNameKey("level", "lot_gone"), "ccsd(t)/cc-pvtz"]])
        expect(orphanLabel("level", "lot_gone", names)).toBe("ccsd(t)/cc-pvtz")
    })

    it("say the value is not on this shape, without printing a ref, when nothing named it", () => {
        expect(orphanLabel("level", "lot_gone", new Map())).toBe("a level not on this shape")
        expect(orphanLabel("kind", "irc", new Map())).toBe("IRC")
    })
})

describe("the version facet", () => {
    const releases = shapeItems([{ observationRef: "co_1", foundBy: [], energies: [
        energy("c1", -1, { program: "Q-Chem 5.4", programName: "Q-Chem", programVersion: "5.4" }),
        energy("c2", -1, { program: "Q-Chem 6.1", programName: "Q-Chem", programVersion: "6.1" }),
        energy("c3", -1, { program: "Q-Chem", programName: "Q-Chem", programVersion: null }),
        energy("c4", -1, { program: "ORCA 6.1.0", programName: "ORCA", programVersion: "6.1.0" }),
        energy("c5", -1, { program: "ORCA 6.1", programName: "ORCA", programVersion: "6.1" }),
        energy("c6", -1, { program: "Gaussian 16", programName: "Gaussian", programVersion: "Gaussian 16" }),
    ] }])
    const labels = (id: string) => facet(id).options(releases).map((option) => option.label).sort()

    it("keys by name and version, so ORCA 6.1 and Q-Chem 6.1 never merge and ORCA 6.1.0 is ORCA 6.1", () => {
        expect(labels("version")).toEqual(["Gaussian 16", "ORCA 6.1", "Q-Chem (version not recorded)", "Q-Chem 5.4", "Q-Chem 6.1"])
        expect(countOf(releases, "version", facet("version").options(releases).find((option) => option.label === "ORCA 6.1")!)).toBe(2)
        expect(facet("version").more).toBe(true)
    })

    it("reads an old bare version as the tokens of every program at that version", () => {
        const legacy = facet("version").legacy!
        expect([...legacy(releases, "6.1", null)].sort()).toEqual(["ORCA 6.1", "Q-Chem 6.1"])
        expect([...legacy(releases, "6.1.0", null)].sort()).toEqual(["ORCA 6.1", "Q-Chem 6.1"])
        expect(legacy(releases, "16", null)).toEqual(["Gaussian 16"])
        expect(legacy(releases, "~none", null)).toEqual(["Q-Chem"])
        expect(legacy(releases, "9.9", null)).toEqual([])
    })

    it("rewrites an old version so it filters the same calculations", () => {
        const legacy = facet("version").legacy!
        const tokens = legacy(releases, "6.1", null)
        expect(keeping(releases, "version", tokens).map((item) => item.ref)).toEqual(["c2", "c4", "c5"])
    })
})

describe("shapeFacetsFor", () => {
    const other = shapeItems([{ observationRef: "co_2", foundBy: [], energies: [
        energy("o1", -1, { levelRef: "lot_c", level: level("lot_c", "cc-pvqz", { method_name: "CCSD(T)", basis_name: "cc-pVQZ" }), levelLabel: "ccsd(t)/cc-pvqz", program: "Molpro 2022", programName: "Molpro", programVersion: "2022", review: "approved" }),
    ] }])
    const facets = shapeFacetsFor(other)
    const named = (id: string) => facets.find((candidate) => candidate.id === id)!

    it("are the shape facets, with the same ids, words and order", () => {
        expect(facets.map((entry) => [entry.id, entry.label, entry.chipLabel, entry.more ?? false])).toEqual(SHAPE_FACETS.map((entry) => [entry.id, entry.label, entry.chipLabel, entry.more ?? false]))
    })

    it("list what the other shapes have beside what this shape has, in the same words", () => {
        const levels = named("level").options(items)
        expect(levels.map((option) => option.label).sort()).toEqual(["CCSD(T)/cc-pVQZ", "b3lyp/cc-pvtz", "b3lyp/def2tzvp"])
        expect(named("program").options(items).map((option) => option.id).sort()).toEqual(["Gaussian", "Molpro", "ORCA", "~none"])
    })

    it("leave this shape's own rows to say which values a calculation has", () => {
        expect(items.flatMap((item) => named("level").values(item))).toEqual(items.flatMap((item) => facet("level").values(item)))
    })

    it("read an older link's level ref against this shape and the others together", () => {
        expect(named("level").legacy?.(items, "lot_c", null)).toEqual([familyToken(other[0].level!)])
        expect(named("level").legacy?.(items, "lot_b", null)).toEqual(["b3lyp/cc-pvtz"])
    })

    it("name a ticked value no shape has without printing its ref", () => {
        expect(named("level").orphan?.("lot_gone")).toBe("a level not on this shape")
        expect(named("kind").orphan?.("irc")).toBe("IRC")
        expect(named("status").orphan?.("under_review")).not.toContain("under_review")
        expect(named("status").orphan?.("~none")).toBe("not recorded")
        expect(named("program").orphan?.("~none")).toBe("none recorded")
    })
})
