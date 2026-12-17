import { describe, expect, it } from "vitest"
import type { EnergyProfileRecord } from "../api/reactionEnergyProfileApi"
import type { ReactionKineticsEntry } from "../api/reactionKineticsApi"
import { programLabel, deltaNames, deltaReason, groupDifference, groupKinetics, kineticsColumns, profileAtGroupLevel, profilesOfGroup, reactionRows, PER_PRESSURE, PER_TERM, NEEDS_PRESSURE } from "./reactionCompare"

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
/** Two records forced into one group, as a caller that does not group by direction would hand them over. */
const paired = (a: ReactionKineticsEntry, b: ReactionKineticsEntry) => ({ ...groupsOf(a)[0], columns: kineticsColumns([a, b], speciesOf) })
const row = (groups: ReturnType<typeof groupsOf>, key: string) => reactionRows(groups, labels).find((candidate) => candidate.key === key)

function profile(level: object, program: string, versions: (string | null)[], sameEnergiesFrom: object[] = []): EnergyProfileRecord {
    return { transition_state_entry_ref: "tse_one", level_of_theory: level, program, versions, same_energies_from: sameEnergiesFrom } as unknown as EnergyProfileRecord
}

describe("groups", () => {
    it("separates one level run with two programs, and two versions of one program", () => {
        const groups = groupsOf(entry("a"), entry("b", {}, { energy: lotA }, orca), entry("c", {}, { energy: lotA }, { software: "Gaussian", version: "09" }))
        expect(groups).toHaveLength(3)
        expect(groupDifference(groups)).toBe("programs")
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
        // One level and one program: the groups differ in neither.
        expect(groupDifference(groups)).toBeNull()
    })

    it("keeps rates that consume one species through different species entries in one group", () => {
        const otherEntry = { ...asWritten, consumes: side("spe_ch4_b", "spe_oh") }
        const groups = groupsOf(entry("a"), entry("b", { rate_orientation: otherEntry }))
        expect(groups.map((group) => group.columns.map((column) => column.ref))).toEqual([["a", "b"]])
    })

    it("names what the groups differ in", () => {
        expect(groupDifference(groupsOf(entry("a"), entry("b", {}, { energy: lotB })))).toBe("methods")
        expect(groupDifference(groupsOf(entry("a"), entry("b", {}, { energy: lotB }, orca)))).toBe("both")
        expect(groupDifference(groupsOf(entry("a")))).toBeNull()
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

describe("difference", () => {
    const ea = (groups: ReturnType<typeof groupsOf>) => row(groups, "ea")?.deltas

    it("is formed for a group of exactly two matching records", () => {
        const groups = groupsOf(entry("a"), entry("b", { parameters: { A: 2e10, A_units: "cm3_mol_s", n: 1, Ea_kj_mol: 42.5 } }))
        const cell = ea(groups)?.[0]
        expect(cell?.kind === "value" && cell.value.value).toBe("+2.50")
        expect(deltaNames(groups[0])).toEqual(["b", "a"])
    })

    it("is not formed for one record or for three, and names nobody", () => {
        for (const entries of [[entry("a")], [entry("a"), entry("b"), entry("c")]]) {
            const groups = groupsOf(...entries)
            expect(ea(groups)?.[0]).toBeNull()
            expect(deltaNames(groups[0])).toBeNull()
        }
    })

    it.each([
        ["direction not stated", { direction: null, rate_orientation: notStated }, "Direction is not stated in both records"],
        // Both records say "forward", each of its own entry; the entries are written opposite ways round.
        ["forward rates of entries written opposite ways round", { direction: "forward", rate_orientation: mirrored }, "The records are rates of opposite directions"],
    ])("refuses a pair handed over ungrouped: %s", (_name, over, reason) => {
        expect(deltaReason(paired(entry("a"), entry("b", over as Over)))).toBe(reason)
    })

    it("says the species entries differ, not that the directions are opposite, for one species through two entries", () => {
        const otherEntry = { ...asWritten, consumes: side("spe_ch4_b", "spe_oh") }
        const groups = groupsOf(entry("a"), entry("b", { rate_orientation: otherEntry }))
        expect(deltaReason(groups[0])).toBe("The records are rates between different entries of the same species")
        const cell = ea(groups)?.[0]
        expect(cell?.kind === "absent" && cell.words).toBe("The records are rates between different entries of the same species")
    })

    it("forms the difference for two rates of one direction stored on entries written opposite ways round", () => {
        const reverseOfMirror = { consumes: asWritten.consumes, produces: asWritten.produces, basis: "entry_reversed", reaction_entry_ref: "rxe_two" }
        const groups = groupsOf(entry("a"), entry("b", { direction: "reverse", rate_orientation: reverseOfMirror, parameters: { A: 2e10, A_units: "cm3_mol_s", n: 1, Ea_kj_mol: 42.5 } }))
        expect(groups).toHaveLength(1)
        expect(deltaReason(groups[0])).toBeNull()
        const cell = ea(groups)?.[0]
        expect(cell?.kind === "value" && cell.value.value).toBe("+2.50")
    })

    it.each([
        ["different model kinds", { model_kind: "arrhenius" }, /different model kinds/],
        ["different T0", { parameters: { A: 1e10, A_units: "cm3_mol_s", n: 1, Ea_kj_mol: 40, T0_k: 298 } }, /reference temperatures/],
        ["different units of A", { parameters: { A: 1e10, A_units: "m3_mol_s", n: 1, Ea_kj_mol: 40 } }, /different units/],
        ["different pressure contexts", { pressure_context: "high_p_limit" }, /pressure contexts/],
    ])("says why there is none for %s", (_name, over, reason) => {
        const groups = groupsOf(entry("a"), entry("b", over as Over))
        expect(deltaReason(groups[0])).toMatch(reason)
        for (const cell of ea(groups) ?? []) expect(cell?.kind === "absent" && cell.words).toMatch(reason)
    })

    it("is not formed for apparent rates at different pressures, and says so", () => {
        const at = (bar: number) => ({ pressure_context: "apparent_at_pressure", pressure_bar: bar })
        const groups = groupsOf(entry("a", at(1)), entry("b", at(10)))
        expect(deltaReason(groups[0])).toMatch(/different pressure contexts/)
        const cell = ea(groups)?.[0]
        expect(cell?.kind === "absent" && cell.words).toMatch(/pressure contexts/)
        expect(deltaReason(groupsOf(entry("a", at(1)), entry("b", at(1)))[0])).toBeNull()
    })

    it("gives a pair of multi-term records the single-term reason, not a missing-value one", () => {
        const multi = { model_kind: "multi_arrhenius", parameters: {}, multi_arrhenius: [{ entry_index: 0, A: 1e9, n: 0, Ea_kj_mol: 5, A_units: "cm3_mol_s" }] }
        const groups = groupsOf(entry("a", multi), entry("b", multi))
        expect(deltaReason(groups[0])).toBe("Differences are formed only for single-term records")
        const cell = ea(groups)?.[0]
        expect(cell?.kind === "absent" && cell.words).toBe("Differences are formed only for single-term records")
    })

    it("fills every row of a two-record group, never blank", () => {
        const groups = groupsOf(entry("a"), entry("b"))
        for (const candidate of reactionRows(groups)) expect(candidate.deltas?.[0], candidate.key).not.toBeNull()
    })
})

describe("program label", () => {
    it("says energy calculation only when every record cites its energy calculation", () => {
        const cited = { provenance: { primary_software: gaussian, ts_sp_calculation_ref: "calc_1" } }
        expect(programLabel(groupsOf(entry("a", cited), entry("b", cited))[0])).toBe("Program of the energy calculation")
        expect(programLabel(groupsOf(entry("a", cited), entry("b"))[0])).toBe("Program of the source calculation")
        expect(programLabel(groupsOf(entry("a"))[0])).toBe("Program of the source calculation")
    })
})

describe("rows", () => {
    it.each([
        ["already applied", { value: 3, convention: "already_applied" }, undefined],
        ["not applied", { value: 3, convention: "not_applied" }, "k excludes reaction-path degeneracy g = 3"],
        ["unknown", { value: 3, convention: "unknown" }, "whether k includes reaction-path degeneracy g = 3 is not stated"],
        ["absent", null, undefined],
    ])("notes degeneracy in the k cell: %s", (_name, degeneracy, note) => {
        const cell = row(groupsOf(entry("a", { reaction_path_degeneracy: degeneracy }), entry("b")), "k-500")?.cells[0]
        expect(cell?.kind === "value" ? cell.note : "absent").toBe(note)
    })

    it("writes what each rate consumes and produces with a one-way arrow, and says reversibility only in its own row", () => {
        const groups = groupsOf(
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
        const groups = groupsOf(entry("a"), entry("b", { barrierless: treated }))
        expect(row(groups, "rate-treatment")?.cells).toEqual([
            { kind: "absent", words: "No barrierless treatment stated" },
            { kind: "value", value: { label: "Rate treatment", kind: "text", value: "Barrierless: phase space theory, V(r) = −C/rⁿ with n = 6", unit: null } },
        ])
        expect(row(groups, "rate-treatment")?.wrap).toBe(true)
        expect(row(groupsOf(entry("a"), entry("c")), "rate-treatment")).toBeUndefined()
    })

    it("states the rate, pressure context and degeneracy, with the absence said when not stated", () => {
        const groups = groupsOf(entry("a", { direction: null, rate_orientation: notStated, pressure_context: "high_p_limit", reaction_path_degeneracy: { value: 2, convention: "not_applied" } }))
        expect(row(groups, "rate-of")?.cells[0]).toEqual({ kind: "absent", words: "Direction not stated" })
        expect(row(groups, "reversible")?.cells[0]).toEqual({ kind: "absent", words: "Not stated" })
        expect(row(groups, "pressure-context")?.cells[0]).toMatchObject({ kind: "value", value: { value: "High-pressure limit" } })
        expect(row(groups, "degeneracy")?.cells[0]).toMatchObject({ kind: "value", value: { value: "2" } })
        expect(row(groups, "degeneracy-in-k")?.cells[0]).toMatchObject({ value: { value: "Not included in the reported k" } })
    })

    it("says the k excludes degeneracy where it is not applied, without changing the number", () => {
        const plain = row(groupsOf(entry("a"), entry("b")), "k-500")?.cells[0]
        const [first, second] = [entry("a", { reaction_path_degeneracy: { value: 3, convention: "not_applied" } }), entry("b")]
        const cell = row(groupsOf(first, second), "k-500")?.cells[0]
        expect(cell).toMatchObject({ kind: "value", note: "k excludes reaction-path degeneracy g = 3" })
        expect(cell?.kind === "value" && cell.value.value).toBe(plain?.kind === "value" ? plain.value.value : "")
    })

    it("words the parameters of multi-term and pressure-dependent records, never Not recorded", () => {
        const multi = entry("m", { model_kind: "multi_arrhenius", parameters: {}, multi_arrhenius: [{ entry_index: 0, A: 1e9, n: 0, Ea_kj_mol: 5, A_units: "cm3_mol_s" }] })
        const plog = entry("p", { model_kind: "plog", parameters: {} })
        const groups = groupsOf(multi, plog)
        for (const key of ["a", "n", "ea"]) {
            expect(row(groups, key)?.cells[0]).toEqual({ kind: "absent", words: PER_TERM })
            expect(row(groups, key)?.cells[1]).toEqual({ kind: "absent", words: PER_PRESSURE })
        }
    })

    it("gives no k for pressure-dependent records, and says it needs a pressure", () => {
        const rows = reactionRows(groupsOf(entry("a"), entry("b"), entry("p", { model_kind: "plog", parameters: {} })))
        expect(rows.find((candidate) => candidate.key === "k-500")?.cells[2]).toEqual({ kind: "absent", words: NEEDS_PRESSURE })
    })

    it("offers a temperature only where two or more records have it inside their range", () => {
        const narrow = { temperature_coverage: { record_min_k: 300, record_max_k: 400 } }
        const one = reactionRows(groupsOf(entry("a"), entry("b", narrow))).map((candidate) => candidate.key)
        expect(one).toContain("k-300")
        expect(one).not.toContain("k-500")
        const two = reactionRows(groupsOf(entry("a"), entry("b", { temperature_coverage: { record_min_k: 450, record_max_k: 600 } }))).map((candidate) => candidate.key)
        expect(two).toContain("k-500")
        expect(two).not.toContain("k-300")
    })
})
