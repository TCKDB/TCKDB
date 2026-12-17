import { describe, expect, it } from "vitest"
import type { ReactionKineticsRecord } from "../../api/reactionEntryApi"
import { kineticsRows, type KineticsRow } from "../../domain/kineticsTable"
import { buildCalculationsByRef, buildDependencyEdgesByChildRef } from "../../domain/reactionKineticsLevels"
import { NONE_VALUE } from "./columns"
import { KINETICS_FACETS } from "./kineticsFacets"
import { RESERVED_KEYS } from "./useTableUrlState"

const lot = (ref: string, method: string, basis: string) => ({ method, basis, display: `${method}/${basis}`, level_of_theory_ref: ref })
const WB97 = lot("lot_w", "wb97xd", "def2tzvp")
const B3 = lot("lot_b", "b3lyp", "def2tzvp")
const orca = { software_release_ref: "s_orca", software: "ORCA", version: "6.0.0" }
const gaussian = { software_release_ref: "s_g16", software: "Gaussian", version: "16" }

function rate(ref: string, patch: Record<string, unknown> = {}, energy = WB97, program: unknown = orca): ReactionKineticsRecord {
    return {
        kinetics_ref: ref, scientific_origin: "computed", model_kind: "modified_arrhenius", review: { status: "not_reviewed" },
        parameters: { A: 1, A_units: "cm3_mol_s", n: 0, Ea_kj_mol: 10 }, uncertainty: {}, is_third_body: false, tunneling_model: "eckart",
        evidence_completeness: { score: 0, max: 0, checklist: {} },
        levels: { geometry: energy, frequency: energy, energy, energy_source: "sp", energy_software_release: program },
        provenance: { software_release: { software: "Arkane", version: "4.0.0" }, workflow_tool_release: null },
        ...patch,
    } as unknown as ReactionKineticsRecord
}

const build = (records: ReactionKineticsRecord[]): KineticsRow[] => kineticsRows(records, { calculationsByRef: buildCalculationsByRef([]), dependencyEdgesByChildRef: buildDependencyEdgesByChildRef([]) })
const facet = (id: string) => KINETICS_FACETS.find((candidate) => candidate.id === id)!
const counts = (id: string, rows: KineticsRow[]) => facet(id).options(rows).map((option) => [option.label, rows.filter((row) => facet(id).values(row).some((token) => option.tokens.includes(token))).length])

const ROWS = build([
    rate("a", { review: { status: "approved" }, pressure_context: "high_p_limit" }),
    rate("b", { model_kind: "arrhenius", tunneling_model: null, pressure_context: "apparent_at_pressure", pressure_bar: 1.01325 }, B3, gaussian),
    rate("c", { model_kind: "plog", parameters: {}, plog_entries: [{}], pressure_context: "pressure_dependent", tunneling_model: "wigner" }),
    rate("d", { barrierless: { method: "vrc_tst", potential_basis: "scanned_path", path_points: [], files: [] }, tunneling_model: "future_model" }),
])

describe("the kinetics facets", () => {
    it("offers the toolbar's filters in order, with rate treatment, tunnelling and program version under More filters", () => {
        expect(KINETICS_FACETS.map((candidate) => candidate.id)).toEqual(["status", "model", "level", "program", "fitting", "tool", "version", "pressure", "treatment", "tunnelling"])
        expect(KINETICS_FACETS.filter((candidate) => candidate.more).map((candidate) => candidate.id)).toEqual(["version", "treatment", "tunnelling"])
        expect(facet("fitting").label).toBe("Fit program")
    })

    it("lists the model kinds present, in words, with their counts", () => {
        expect(counts("model", ROWS)).toEqual([["Arrhenius", 1], ["Modified Arrhenius", 2], ["PLOG", 1]])
    })

    it("lists the pressure contexts, with one option for a record that states none", () => {
        expect(counts("pressure", ROWS)).toEqual([
            ["Apparent at a stated pressure", 1], ["High-pressure limit", 1], ["not stated", 1], ["Pressure dependent", 1],
        ].sort((a, b) => String(a[0]).localeCompare(String(b[0]), "en")))
        expect(facet("pressure").values(ROWS[3])).toEqual([NONE_VALUE])
    })

    it("lists the rate treatments: through a transition state, or the barrierless method in words", () => {
        expect(counts("treatment", ROWS)).toEqual([
            ["Barrierless: variable-reaction-coordinate transition state theory (VRC-TST)", 1], ["Through a transition state", 3],
        ])
    })

    it("lists the tunnelling models, an unknown code as its code and a record that states none as not stated", () => {
        expect(counts("tunnelling", ROWS)).toEqual([["Eckart", 1], ["future model", 1], ["not stated", 1], ["Wigner", 1]])
    })

    it("filters the level and the program of the record's stages, as the species tables do", () => {
        expect(counts("level", ROWS)).toEqual([["b3lyp/def2tzvp", 1], ["wb97xd/def2tzvp", 3]])
        expect(counts("program", ROWS)).toEqual([["Gaussian", 1], ["ORCA", 3]])
        expect(counts("fitting", ROWS)).toEqual([["Arkane", 4]])
        expect(counts("status", ROWS).map(([label]) => label)).toEqual(["approved", "not reviewed"])
    })

    it("uses no id a table's own URL key takes", () => {
        for (const candidate of KINETICS_FACETS.filter((item) => !["status", "level", "program", "fitting", "version", "tool"].includes(item.id))) {
            expect(RESERVED_KEYS as readonly string[]).not.toContain(candidate.id)
        }
    })
})
