import { describe, expect, it } from "vitest"
import type { EnergyProfileRecord } from "../api/reactionEnergyProfileApi"
import type { ReactionKineticsEntry } from "../api/reactionKineticsApi"
import {
    groupKinetics, kineticsColumns, kineticsComparisons, kineticsCompareColumns, kineticsGuard, kineticsProvenanceRows, profileAtGroupLevel, profilesOfGroup, reactionRows,
    PER_PRESSURE, PER_TERM, NEEDS_PRESSURE,
} from "./reactionCompare"
import { arrheniusTermK } from "./kineticsTable"

const lotA = { method: "wb97xd", basis: "def2tzvp", level_of_theory_ref: "lot_a" }
const lotB = { method: "ccsdt", basis: "ccpvtz", level_of_theory_ref: "lot_b" }
const gaussian = { software: "Gaussian", version: "16" }
const orca = { software: "Orca", version: "6.0" }

type Over = Record<string, unknown>
const side = (...refs: string[]) => refs.map((ref) => ({ species_entry_ref: ref, stoichiometry: 1 }))
/** CH4 + OH -> CH3 + H2O, the rate of an entry written that way round. */
const asWritten = { consumes: side("spe_ch4", "spe_oh"), produces: side("spe_ch3", "spe_h2o"), basis: "entry_as_written", reaction_entry_ref: "rxe_one" }
/** The same species the other way round: the forward rate of an entry written CH3 + H2O = CH4 + OH. */
const mirrored = { consumes: side("spe_ch3", "spe_h2o"), produces: side("spe_ch4", "spe_oh"), basis: "entry_as_written", reaction_entry_ref: "rxe_two" }
const notStated = { consumes: null, produces: null, basis: "not_recorded", reaction_entry_ref: "rxe_one" }
const labels = new Map([["spe_ch4", "CH4"], ["spe_oh", "HO"], ["spe_ch3", "CH3"], ["spe_h2o", "H2O"]])
function entry(ref: string, over: Over = {}, levels: Over = { energy: lotA }, software: object | null = gaussian): ReactionKineticsEntry {
    return {
        entryRef: "rxe_one",
        entryPosition: 1,
        record: {
            kinetics_ref: ref, scientific_origin: "computed", model_kind: "modified_arrhenius", direction: "forward", rate_orientation: asWritten, reversible: null, review: { status: "not_reviewed" },
            parameters: { A: 1e10, A_units: "cm3_mol_s", n: 1, Ea_kj_mol: 40 }, is_third_body: false, uncertainty: {},
            temperature_coverage: { record_min_k: 300, record_max_k: 2000 },
            evidence_completeness: { score: 0, max: 9, checklist: {} },
            levels, provenance: { primary_software: software },
            ...over,
        },
    } as unknown as ReactionKineticsEntry
}

/** Species of each species entry: `spe_ch4_b` is a second entry of the species `spe_ch4` belongs to. */
const speciesOf = new Map([["spe_ch4", "spc_ch4"], ["spe_ch4_b", "spc_ch4"], ["spe_oh", "spc_oh"], ["spe_ch3", "spc_ch3"], ["spe_h2o", "spc_h2o"]])
const groupsOf = (...entries: ReactionKineticsEntry[]) => groupKinetics(kineticsColumns(entries, speciesOf))
const columnsOf = (...entries: ReactionKineticsEntry[]) => kineticsColumns(entries, speciesOf)
const row = (columns: ReturnType<typeof columnsOf>, key: string) => reactionRows(columns, labels).find((candidate) => candidate.key === key)

function profile(level: object, program: string, versions: (string | null)[], sameEnergiesFrom: object[] = []): EnergyProfileRecord {
    return { transition_state_entry_ref: "tse_one", level_of_theory: level, program, versions, same_energies_from: sameEnergiesFrom } as unknown as EnergyProfileRecord
}

describe("groups", () => {
    it("separates one level run with two programs, and two versions of one program", () => {
        const groups = groupsOf(entry("a"), entry("b", {}, { energy: lotA }, orca), entry("c", {}, { energy: lotA }, { software: "Gaussian", version: "09" }))
        expect(groups).toHaveLength(3)
    })

    it("falls back to the declared level and says so", () => {
        const [group] = groupsOf(entry("a", {}, { energy: null, declared_energy: lotB }))
        expect(group.level?.level_of_theory_ref).toBe("lot_b")
        expect(group.levelDeclared).toBe(true)
    })

    it("never puts rates of opposite directions in one group, and gives a rate with no direction its own", () => {
        const groups = groupsOf(
            entry("a"),
            entry("b", { rate_orientation: mirrored }),
            entry("c"),
            entry("d", { direction: null, rate_orientation: notStated }),
            entry("e", { direction: "reverse", rate_orientation: { ...mirrored, basis: "entry_reversed" } }),
        )
        expect(groups.map((group) => group.columns.map((column) => column.ref))).toEqual([["a", "c"], ["b", "e"], ["d"]])
        expect(groups.map((group) => group.rateKey)).toEqual(["1 spc_ch4+1 spc_oh>1 spc_ch3+1 spc_h2o", "1 spc_ch3+1 spc_h2o>1 spc_ch4+1 spc_oh", null])
    })

    it("keeps rates that consume one species through different species entries in one group", () => {
        const otherEntry = { ...asWritten, consumes: side("spe_ch4_b", "spe_oh") }
        const groups = groupsOf(entry("a"), entry("b", { rate_orientation: otherEntry }))
        expect(groups.map((group) => group.columns.map((column) => column.ref))).toEqual([["a", "b"]])
    })
})

describe("profile matching", () => {
    const [group] = groupsOf(entry("a"))
    const right = profile(lotA, "Gaussian", ["16"])

    it("keeps only the profile with the group's level, program and version", () => {
        const others = [
            profile(lotB, "Gaussian", ["16"]),
            profile(lotA, "Orca", ["16"]),
            profile(lotA, "Gaussian", ["09"]),
            profile(lotA, "Gaussian", [null]),
        ]
        expect(profilesOfGroup(group, [...others, right])).toEqual([right])
        expect(profilesOfGroup(group, others)).toHaveLength(0)
    })

    it("matches by level ref when both have one, not by label", () => {
        const sameLabelOtherRef = profile({ ...lotA, level_of_theory_ref: "lot_other" }, "Gaussian", ["16"])
        expect(profilesOfGroup(group, [sameLabelOtherRef])).toHaveLength(0)
    })

    it("also returns the profile that lists the group's level as giving the same energies", () => {
        const absorbing = profile(lotB, "Gaussian", ["16"], [{ level_of_theory: lotA, versions: ["16"], energy_types: ["optimization"], largest_difference_hartree: 0, calculations: [] }])
        expect(profilesOfGroup(group, [absorbing])).toEqual([absorbing])
        expect(profileAtGroupLevel(group, absorbing)).toBe(false)
        expect(profileAtGroupLevel(group, right)).toBe(true)
    })

    it("does not return a profile for a listed level of another version, program or level", () => {
        const listed = (level: object, versions: (string | null)[]) => [{ level_of_theory: level, versions, energy_types: ["optimization"], largest_difference_hartree: 0, calculations: [] }]
        expect(profilesOfGroup(group, [profile(lotB, "Gaussian", ["16"], listed(lotA, ["09"]))])).toHaveLength(0)
        expect(profilesOfGroup(group, [profile(lotB, "Orca", ["16"], listed(lotA, ["16"]))])).toHaveLength(0)
        expect(profilesOfGroup(group, [profile(lotB, "Gaussian", ["16"], listed({ ...lotA, level_of_theory_ref: "lot_other" }, ["16"]))])).toHaveLength(0)
    })

    it("matches nothing for a group without a level or program", () => {
        const [noLevel] = groupsOf(entry("a", {}, { energy: null }))
        expect(profilesOfGroup(noLevel, [right])).toHaveLength(0)
        const [noProgram] = groupsOf(entry("a", {}, { energy: lotA }, null))
        expect(profilesOfGroup(noProgram, [right])).toHaveLength(0)
    })
})

describe("the guard against a reference", () => {
    const guard = (a: ReactionKineticsEntry, b: ReactionKineticsEntry) => { const [x, y] = columnsOf(a, b); return kineticsGuard(x, y, labels) }
    const reverseOfMirror = { consumes: asWritten.consumes, produces: asWritten.produces, basis: "entry_reversed", reaction_entry_ref: "rxe_two" }

    it("is null for two records of one direction, level and unit", () => {
        expect(guard(entry("a"), entry("b"))).toBeNull()
    })

    it("lets two rates of one direction stored on entries written opposite ways round be compared", () => {
        expect(guard(entry("a"), entry("b", { direction: "reverse", rate_orientation: reverseOfMirror }))).toBeNull()
    })

    it("names an opposite direction, with the one reason and each side's words", () => {
        const found = guard(entry("a"), entry("b", { rate_orientation: mirrored }))
        expect(found).toEqual({ name: "direction", reference: "CH4 + HO → CH3 + H2O", other: "CH3 + H2O → CH4 + HO", because: "rates of opposite directions" })
    })

    it("checks the unit of A of a simple third-body rate, so a bimolecular A is never divided by a termolecular one", () => {
        const termolecular = entry("b", { is_third_body: true, parameters: { A: 1e15, A_units: "cm6_mol2_s", n: 0, Ea_kj_mol: 0 } })
        const found = guard(entry("a"), termolecular)
        expect(found?.name).toBe("unit of A")
        const columns = columnsOf(entry("a"), termolecular)
        const rows = reactionRows(columns)
        const grid = kineticsComparisons(rows, columns, 0, [null, kineticsGuard(columns[0], columns[1], labels)])
        expect(grid.every((cells) => cells[1] === null)).toBe(true)
    })

    it("names a direction that is not stated in either record", () => {
        const stated = { direction: null, rate_orientation: notStated }
        expect(guard(entry("a"), entry("b", stated))?.because).toBe("the direction must be stated in both records")
        expect(guard(entry("a", stated), entry("b"))?.because).toBe("the direction must be stated in both records")
        expect(guard(entry("a", stated), entry("b", stated))?.because).toBe("the direction must be stated in both records")
    })

    it("says the species entries differ, not that the directions are opposite, for one species through two entries", () => {
        const otherEntry = { ...asWritten, consumes: side("spe_ch4_b", "spe_oh") }
        expect(guard(entry("a"), entry("b", { rate_orientation: otherEntry }))?.because).toBe("rates between different versions of the same molecules")
    })

    it("names a different pressure, then a unit of A of another order, then a different T0, in that order", () => {
        expect(guard(entry("a"), entry("b", { pressure_context: "high_p_limit" }))).toMatchObject({ name: "pressure" })
        const at = (bar: number) => ({ pressure_context: "apparent_at_pressure", pressure_bar: bar })
        expect(guard(entry("a", at(1)), entry("b", at(10)))).toMatchObject({ name: "pressure", reference: "1 bar", other: "10 bar" })
        expect(guard(entry("a", at(1)), entry("b", at(1)))).toBeNull()
        const unimolecular = { parameters: { A: 1e10, A_units: "per_s", n: 1, Ea_kj_mol: 40 } }
        expect(guard(entry("a"), entry("b", unimolecular))).toMatchObject({ name: "unit of A", because: "the units of A are not of the same order" })
        const t0 = { parameters: { A: 1e10, A_units: "cm3_mol_s", n: 1, Ea_kj_mol: 40, T0_k: 298 } }
        expect(guard(entry("a"), entry("b", t0))).toMatchObject({ name: "reference temperature T0", reference: "1 K", other: "298 K" })
        // Several differ at once: the first in the fixed order is the only one named.
        expect(guard(entry("a"), entry("b", { rate_orientation: mirrored, pressure_context: "high_p_limit", ...unimolecular }))?.name).toBe("direction")
        expect(guard(entry("a"), entry("b", { pressure_context: "high_p_limit", ...unimolecular }))?.name).toBe("pressure")
    })

    it("lets a unit of A of the same order through, to be converted", () => {
        expect(guard(entry("a"), entry("b", { parameters: { A: 1e10, A_units: "m3_mol_s", n: 1, Ea_kj_mol: 40 } }))).toBeNull()
    })

    it("does not name a unit mismatch for a record that needs a pressure", () => {
        expect(guard(entry("a"), entry("p", { model_kind: "plog", parameters: {}, plog_entries: [{ pressure_bar: 1, A: 1, n: 0, Ea_kj_mol: 0 }] }))).toBeNull()
    })

    it("refuses a unit that is not recorded in both", () => {
        expect(guard(entry("a"), entry("b", { parameters: { A: 1e10, n: 1, Ea_kj_mol: 40 } }))?.name).toBe("unit of A")
    })
})

describe("comparisons against a reference", () => {
    const setup = (...entries: ReactionKineticsEntry[]) => {
        const columns = columnsOf(...entries)
        const rows = reactionRows(columns, labels)
        const guards = columns.map((column, index) => (index === 0 ? null : kineticsGuard(columns[0], column, labels)))
        return { columns, rows, guards, grid: kineticsComparisons(rows, columns, 0, guards) }
    }
    const at = (state: ReturnType<typeof setup>, key: string) => state.grid[state.rows.findIndex((candidate) => candidate.key === key)]
    const params = (A: number, n: number, Ea: number, units = "cm3_mol_s") => ({ parameters: { A, A_units: units, n, Ea_kj_mol: Ea } })

    it("forms a ratio for A and for k, and a difference for n and Ea", () => {
        const state = setup(entry("a", params(1e10, 1, 40)), entry("b", params(3e10, 1.5, 42.5)))
        expect(at(state, "a")[1]).toMatchObject({ ratio: true, text: "3" })
        expect(at(state, "n")[1]).toMatchObject({ sign: "+", text: "0.5", full: "0.5" })
        expect(at(state, "ea")[1]).toMatchObject({ sign: "+", text: "2.50" })
        const expected = (arrheniusTermK(3e10, 1.5, 42.5, 500) / arrheniusTermK(1e10, 1, 40, 500))
        const k = at(state, "k-500")[1]
        expect(k?.ratio).toBe(true)
        expect(Number(k?.full)).toBeCloseTo(expected, 9)
    })

    it("forms nothing for the reference itself, nor for a setting", () => {
        const state = setup(entry("a"), entry("b", { tunneling_model: "eckart" }))
        for (const [index, candidate] of state.rows.entries()) {
            expect(state.grid[index][0], candidate.key).toBeNull()
            if (!["a", "n", "ea"].includes(candidate.key) && !candidate.key.startsWith("k-")) expect(state.grid[index][1], candidate.key).toBeNull()
        }
    })

    it("has no comparison anywhere without a reference", () => {
        const columns = columnsOf(entry("a"), entry("b"))
        const rows = reactionRows(columns, labels)
        expect(kineticsComparisons(rows, columns, null, [null, null]).flat().every((cell) => cell === null)).toBe(true)
    })

    it("takes the other record's A into the reference's unit before the ratio, and the same for k", () => {
        const state = setup(entry("a", params(1e10, 1, 40)), entry("b", params(1e10, 1, 40, "m3_mol_s")))
        expect(at(state, "a")[1]).toMatchObject({ ratio: true, text: "1.00", exponent: "6" })
        expect(Number(at(state, "a")[1]?.full)).toBeCloseTo(1e6, 3)
        expect(Number(at(state, "k-500")[1]?.full)).toBeCloseTo(1e6, 3)
    })

    it("forms nothing for a record the guard rules out, in any row", () => {
        const state = setup(entry("a"), entry("b", { rate_orientation: mirrored }))
        expect(state.guards[1]?.because).toBe("rates of opposite directions")
        expect(state.grid.map((cells) => cells[1]).every((cell) => cell === null)).toBe(true)
    })

    it("forms nothing where either side states no number, and no ratio for a PLOG record", () => {
        const plog = entry("p", { model_kind: "plog", parameters: {} })
        const state = setup(entry("a"), entry("b"), plog)
        expect(at(state, "a")[2]).toBeNull()
        expect(at(state, "k-500")[2]).toBeNull()
        expect(at(state, "k-500")[1]).not.toBeNull()
        expect(state.rows.find((candidate) => candidate.key === "k-500")?.cells[2]).toEqual({ kind: "absent", words: NEEDS_PRESSURE })
    })

    it("has no per-row delta and no 'No difference' wording in any row", () => {
        for (const candidate of reactionRows(columnsOf(entry("a"), entry("b")), labels)) {
            expect(candidate).not.toHaveProperty("deltas")
            expect(JSON.stringify(candidate)).not.toMatch(/No difference/)
        }
    })

    it("carries the stored k in each k cell, so a ratio and a chart read the same number", () => {
        const cell = row(columnsOf(entry("a"), entry("b")), "k-500")?.cells[0]
        expect(cell?.kind === "value" && cell.value.raw).toBe(arrheniusTermK(1e10, 1, 40, 500))
    })
})

describe("the columns as the compare shell names them", () => {
    it("takes a catalogue spelling of the level, the record's status and a link to its own page", () => {
        const [column] = kineticsCompareColumns([entry("a", {}, { energy: { ...lotA, method_name: "ωB97X-D", basis_name: "def2-TZVP" } })], speciesOf)
        expect(column.method.roles.find((role) => role.role === "energy")?.level).toMatchObject({ method_name: "ωB97X-D" })
        expect(column.review).toBe("not_reviewed")
        expect(column.to).toBe("/reaction-entries/rxe_one#kinetics-a")
        expect(column.key).toBe("kinetics-a")
    })

    it("says the deposit date is not sent when the record has no created_at, and the date when it has", () => {
        const [bare, dated] = kineticsCompareColumns([entry("a"), entry("b", { created_at: "2026-07-29T08:26:29" })], speciesOf)
        const cells = kineticsProvenanceRows([bare, dated], labels).find((candidate) => candidate.key === "deposited")?.cells
        expect(cells?.map((cell) => cell.text)).toEqual(["not sent by the archive", "2026-07-29"])
    })

    it("lists what differs between records: model kind, tunnelling, pressure, range, and flags only the rows that do", () => {
        const columns = kineticsCompareColumns([entry("a", { tunneling_model: "wigner" }), entry("b", { tunneling_model: "eckart", temperature_coverage: { record_min_k: 300, record_max_k: 1000 } })], speciesOf)
        const rows = kineticsProvenanceRows(columns, labels)
        const differs = rows.filter((candidate) => candidate.differs).map((candidate) => candidate.key)
        expect(differs).toContain("tunnelling")
        expect(differs).toContain("range")
        expect(differs).not.toContain("model")
        expect(rows.find((candidate) => candidate.key === "range")?.cells.map((cell) => cell.text)).toEqual(["300–2000 K", "300–1000 K"])
    })
})

describe("rows", () => {
    it.each([
        ["already applied", { value: 3, convention: "already_applied" }, undefined],
        ["not applied", { value: 3, convention: "not_applied" }, "k excludes reaction-path degeneracy g = 3"],
        ["unknown", { value: 3, convention: "unknown" }, "whether k includes reaction-path degeneracy g = 3 is not stated"],
        ["absent", null, undefined],
    ])("notes degeneracy in the k cell: %s", (_name, degeneracy, note) => {
        const cell = row(columnsOf(entry("a", { reaction_path_degeneracy: degeneracy }), entry("b")), "k-500")?.cells[0]
        expect(cell?.kind === "value" ? cell.note : "absent").toBe(note)
    })

    it("writes what each rate consumes and produces with a one-way arrow, and says reversibility only in its own row", () => {
        const groups = columnsOf(
            entry("a", { reversible: true }),
            entry("b", { rate_orientation: mirrored, reversible: false }),
            entry("c", { direction: "reverse", rate_orientation: { ...mirrored, basis: "entry_reversed", reaction_entry_ref: "rxe_one" } }),
        )
        const cells = row(groups, "rate-of")?.cells.map((cell) => (cell.kind === "value" ? cell.value.value : cell.words))
        expect(cells).toEqual(["CH4 + HO → CH3 + H2O", "CH3 + H2O → CH4 + HO", "CH3 + H2O → CH4 + HO"])
        const reversible = row(groups, "reversible")?.cells.map((cell) => (cell.kind === "value" ? cell.value.value : cell.words))
        expect(reversible).toEqual(["Yes", "No", "Not stated"])
        expect(reactionRows(groups, labels).map((candidate) => candidate.key)).not.toContain("direction")
    })

    it("has a rate-treatment row only when a record has no saddle point, and says nothing for the others", () => {
        const treated = { method: "phase_space_theory", potential_exponent: 6, path_points: [] }
        const groups = columnsOf(entry("a"), entry("b", { barrierless: treated }))
        expect(row(groups, "rate-treatment")?.cells).toEqual([
            { kind: "absent", words: "No barrierless treatment stated" },
            { kind: "value", value: { label: "Rate treatment", kind: "text", value: "Barrierless: phase space theory, V(r) = −C/rⁿ with n = 6", unit: null } },
        ])
        expect(row(groups, "rate-treatment")?.wrap).toBe(true)
        expect(row(columnsOf(entry("a"), entry("c")), "rate-treatment")).toBeUndefined()
    })

    it("states the rate, pressure context and degeneracy, with the absence said when not stated", () => {
        const groups = columnsOf(entry("a", { direction: null, rate_orientation: notStated, pressure_context: "high_p_limit", reaction_path_degeneracy: { value: 2, convention: "not_applied" } }))
        expect(row(groups, "rate-of")?.cells[0]).toEqual({ kind: "absent", words: "Direction not stated" })
        expect(row(groups, "pressure-context")?.cells[0]).toMatchObject({ kind: "value", value: { value: "High-pressure limit" } })
        expect(row(groups, "degeneracy")?.cells[0]).toMatchObject({ kind: "value", value: { value: "2" } })
        expect(row(groups, "degeneracy-in-k")?.cells[0]).toMatchObject({ value: { value: "Not included in the reported k" } })
    })

    it("leaves out a setting no record states and keeps it, with the others' words, once one does", () => {
        const none = columnsOf(entry("a"), entry("b"))
        for (const key of ["reversible", "pressure-context", "pressure", "degeneracy", "degeneracy-in-k"]) expect(row(none, key), key).toBeUndefined()
        const some = columnsOf(entry("a"), entry("b", { pressure_context: "high_p_limit", reaction_path_degeneracy: { value: 2, convention: "not_applied" } }))
        expect(row(some, "pressure-context")?.cells[0]).toEqual({ kind: "absent", words: "Not stated" })
        expect(row(some, "degeneracy")?.cells[0]).toEqual({ kind: "absent", words: "Not stated" })
        expect(row(some, "reversible")).toBeUndefined()
        // The numbers stay even when absent in both: that is a fact about the records.
        expect(row(none, "n")).toBeDefined()
    })

    it("says the k excludes degeneracy where it is not applied, without changing the number", () => {
        const plain = row(columnsOf(entry("a"), entry("b")), "k-500")?.cells[0]
        const [first, second] = [entry("a", { reaction_path_degeneracy: { value: 3, convention: "not_applied" } }), entry("b")]
        const cell = row(columnsOf(first, second), "k-500")?.cells[0]
        expect(cell).toMatchObject({ kind: "value", note: "k excludes reaction-path degeneracy g = 3" })
        expect(cell?.kind === "value" && cell.value.value).toBe(plain?.kind === "value" ? plain.value.value : "")
    })

    it("words the parameters of multi-term and pressure-dependent records, never Not recorded", () => {
        const multi = entry("m", { model_kind: "multi_arrhenius", parameters: {}, multi_arrhenius: [{ entry_index: 0, A: 1e9, n: 0, Ea_kj_mol: 5, A_units: "cm3_mol_s" }] })
        const plog = entry("p", { model_kind: "plog", parameters: {} })
        const groups = columnsOf(multi, plog)
        for (const key of ["a", "n", "ea"]) {
            expect(row(groups, key)?.cells[0]).toEqual({ kind: "absent", words: PER_TERM })
            expect(row(groups, key)?.cells[1]).toEqual({ kind: "absent", words: PER_PRESSURE })
        }
    })

    it("gives no k for pressure-dependent records, and says it needs a pressure", () => {
        const rows = reactionRows(columnsOf(entry("a"), entry("b"), entry("p", { model_kind: "plog", parameters: {} })))
        expect(rows.find((candidate) => candidate.key === "k-500")?.cells[2]).toEqual({ kind: "absent", words: NEEDS_PRESSURE })
    })

    it("offers a temperature only where two or more records have it inside their range", () => {
        const narrow = { temperature_coverage: { record_min_k: 300, record_max_k: 400 } }
        const one = reactionRows(columnsOf(entry("a"), entry("b", narrow))).map((candidate) => candidate.key)
        expect(one).toContain("k-300")
        expect(one).not.toContain("k-500")
        const two = reactionRows(columnsOf(entry("a"), entry("b", { temperature_coverage: { record_min_k: 450, record_max_k: 600 } }))).map((candidate) => candidate.key)
        expect(two).toContain("k-500")
        expect(two).not.toContain("k-300")
    })
})
