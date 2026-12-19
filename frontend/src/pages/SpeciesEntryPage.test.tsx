import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import App from "../App"
import { resetAllRequestCaches } from "../api/requestCache"
import { numberAnchor } from "../domain/entryNumbers"
import { bySummaryText } from "../test/disclosureQueries"
import { titleHasKind } from "../test/routeTitleKinds"
import { expectDepositorTextOnlyInNotes } from "../test/depositorSentinel"

// ---------------------------------------------------------------------------
// Two DISTINCT conformer groups, each with its own observations and its own
// non-overlapping calculation/geometry refs -- a fixture with only one conformer can prove that the selector renders
// SOMETHING, never that it renders the SELECTED conformer's own evidence.
// Group "conformer_1" additionally carries two observations (one with no SP
// calculation, one with TWO), so the "1 / 4 / many" conformer-count story,
// the "multiple deposits stay multiple" rule, and a real multi-SP-per-
// observation case all have fixture coverage.
//
// Thermo and statmech each carry THREE records: one linked to the SELECTED
// conformer, one linked to the OTHER named conformer, and one with no
// conformer link at all -- the exact three-way shape
// `partitionByConformerLink` (`domain/conformerEvidence.ts`) exists to
// express, and the exact shape a binary matched/unmatched split gets wrong
// in the middle case (mislabeling "linked to a different conformer" as "no
// link").
// ---------------------------------------------------------------------------

const entryRef = "spe_bcbdjwkip75yoziblpntwzblzu"
const groupOneRef = "cg_one"
const groupTwoRef = "cg_two"
const lot = { method: "b3lyp", basis: "def2tzvp", display: "b3lyp/def2tzvp", level_of_theory_ref: "lot_a" }
const lotB = { method: "ccsd(t)", basis: "cc-pvtz", display: "ccsd(t)/cc-pvtz", level_of_theory_ref: "lot_b" }
const gaussian = { software_release_ref: "srel_1", software: "Gaussian", version: "Gaussian 16" }
const orca = { software_release_ref: "srel_2", software: "ORCA", version: "ORCA 6.0" }
// `App` mounts `AuthProvider`, which probes `GET /auth/me` regardless of
// route -- see `App.test.tsx`'s identical handler for why this default
// (signed-out) has to be here for every test in this file that renders
// `<App />`.
const server = setupServer(http.get("/api/v1/auth/me", () => new HttpResponse(null, { status: 401 })))

type HandlerOptions = {
    empty?: boolean
    malformed?: boolean
    status?: number
    noConformers?: boolean
    // The N2-shaped case: every `availability` flag false, so nothing at
    // all is recorded for this entry -- not conformers, not thermo, not
    // statmech, not transport. Distinct from `noConformers` (which only
    // empties the conformer list while the OTHER sections still carry
    // real records and their own tabs still work).
    noEvidence?: boolean
    singleConformer?: boolean
    // How many groups of constrained geometries (points along a reaction path) the list says it left out.
    constrainedOmitted?: number
    // Every group of the entry is a constrained geometry: the list is empty and no section has anything else, but the
    // entry still owns calculations (it is not bare).
    onlyConstrained?: boolean
    statmechConformersIncludeFails?: boolean
    // The archive orders `conformers/search` by review rank, not by label
    // number, so wire order and display order genuinely differ live. The
    // default fixture happens to return conformer_1 first, which makes the
    // two indistinguishable -- this option is what lets a test tell them
    // apart.
    reversedOrder?: boolean
    spEnergiesFail?: boolean
    // calc_sp_1b is computed at a second level of theory.
    twoLevels?: boolean
    // What the relative-energies read answers for the second shape.
    energyAnswer?: "value" | "absent" | "disagree" | "reference_unavailable" | "multiple_recipes" | "two_calculations"
    // calc_sp_3 (the second shape's energy) was run with ORCA, the reference's with Gaussian.
    twoPrograms?: boolean
    optFails?: boolean
    // The single-point read succeeds but leaves out calc_sp_1b.
    omitSp1b?: boolean
    // Only the (slow) optimisation read carries a second level of theory.
    optSecondLevel?: boolean
    usageFails?: boolean
    // Planted into the second group's typed label.
    typedLabel?: string
}

let fixtureFlags: { twoLevels?: boolean; typedLabel?: string } = {}

function conformerRecords() {
    const records = baseConformerRecords()
    if (fixtureFlags.twoLevels) {
        const calc = records[0].observations?.[0].calculations?.find((candidate) => candidate.calculation_ref === "calc_sp_1b")
        if (calc) calc.level_of_theory = lotB
    }
    if (fixtureFlags.typedLabel) records[1].conformer_group.label = fixtureFlags.typedLabel
    return records
}

function baseConformerRecords() {
    return [
        {
            conformer_group: { conformer_group_ref: groupOneRef, label: "conformer_1" },
            observations_summary: { total: 2 },
            evidence_summary: {
                calculation_count: 7,
                optimization_chain_count: 2,
                geometry_count: 2,
                // Real semantics: the number of OBSERVATIONS having at least
                // one calculation of that type, never more than
                // observations_summary.total (2 here). Both co_1 and co_2
                // have an opt calc (opt: 2); both have a freq calc (freq:
                // 2); only co_1 has an sp calc (sp: 1). A prior fixture bug
                // used the raw calculation count instead (opt: 3, which is
                // impossible against total: 2) and enshrined it in an
                // assertion -- fixed here, the one place someone would look
                // this semantics up.
                evidence_coverage: { opt: 2, freq: 2, sp: 1 },
                levels_of_theory: { opt: [lot], freq: [lot], sp: [lot] },
            },
            observations: [
                {
                    // TWO sp calculations on one observation -- proves the
                    // SP tab renders every one of an observation's sp
                    // calculations, not just the first.
                    conformer_observation: { conformer_observation_ref: "co_1" },
                    calculations: [
                        { calculation_ref: "calc_opt_1a", type: "opt", level_of_theory: lot },
                        { calculation_ref: "calc_opt_1b", type: "opt", level_of_theory: lot },
                        { calculation_ref: "calc_freq_1", type: "freq", level_of_theory: lot },
                        {
                            calculation_ref: "calc_sp_1", type: "sp", level_of_theory: lot,
                            software_release: { software_release_ref: "srel_1", software: "Gaussian", version: "Gaussian 16" },
                            workflow_tool_release: { workflow_tool_release_ref: "wfr_1", workflow_tool: "ARC", version: "1.1.0" },
                        },
                        {
                            calculation_ref: "calc_sp_1b", type: "sp", level_of_theory: lot,
                            software_release: { software_release_ref: "srel_1", software: "Gaussian", version: "Gaussian 16" },
                        },
                    ],
                },
                {
                    // No SP calculation on this observation -- mirrors CH3's
                    // live fourth observation (sp coverage 1/2, not 2/2).
                    conformer_observation: { conformer_observation_ref: "co_2" },
                    calculations: [
                        { calculation_ref: "calc_opt_2", type: "opt", level_of_theory: lot },
                        { calculation_ref: "calc_freq_2", type: "freq", level_of_theory: lot },
                    ],
                },
            ],
            calculations: [
                { calculation_ref: "calc_opt_1a", type: "opt" }, { calculation_ref: "calc_opt_1b", type: "opt" },
                { calculation_ref: "calc_freq_1", type: "freq" }, { calculation_ref: "calc_sp_1", type: "sp" },
                { calculation_ref: "calc_sp_1b", type: "sp" },
                { calculation_ref: "calc_opt_2", type: "opt" }, { calculation_ref: "calc_freq_2", type: "freq" },
            ],
            geometries: [
                { calculation_ref: "calc_opt_1a", geometry: { geometry_ref: "geom_g1", geom_hash: "hashg1000000", natoms: 4, role: "final" } },
                { calculation_ref: "calc_opt_1b", geometry: { geometry_ref: "geom_g1", geom_hash: "hashg1000000", natoms: 4, role: "final" } },
                { calculation_ref: "calc_opt_2", geometry: { geometry_ref: "geom_g2", geom_hash: "hashg2000000", natoms: 4, role: "final" } },
            ],
        },
        {
            conformer_group: { conformer_group_ref: groupTwoRef, label: "conformer_2" },
            observations_summary: { total: 1 },
            evidence_summary: {
                calculation_count: 3,
                optimization_chain_count: 1,
                geometry_count: 1,
                evidence_coverage: { opt: 1, freq: 1, sp: 1 },
                levels_of_theory: { opt: [lot], freq: [lot], sp: [lot] },
            },
            observations: [{
                conformer_observation: { conformer_observation_ref: "co_3" },
                calculations: [
                    { calculation_ref: "calc_opt_3", type: "opt", level_of_theory: lot },
                    { calculation_ref: "calc_freq_3", type: "freq", level_of_theory: lot },
                    { calculation_ref: "calc_sp_3", type: "sp", level_of_theory: lot },
                ],
            }],
            calculations: [
                { calculation_ref: "calc_opt_3", type: "opt" }, { calculation_ref: "calc_freq_3", type: "freq" },
                { calculation_ref: "calc_sp_3", type: "sp" },
            ],
            geometries: [
                { calculation_ref: "calc_opt_3", geometry: { geometry_ref: "geom_g3", geom_hash: "hashg3000000", natoms: 4, role: "final" } },
            ],
        },
    ]
}

function thermoRecords() {
    return [
        {
            // Linked to the conformer that's selected by default (cg_one).
            thermo_ref: "thm_one",
            scientific_origin: "computed", model_kind: "nasa",
            review: { status: "not_reviewed", reviewed_at: null, reviewer_kind: null },
            supersession: null,
            h298_kj_mol: 143.9, s298_j_mol_k: 194.4, h298_uncertainty_kj_mol: null, s298_uncertainty_j_mol_k: null,
            nasa: null, nasa9: null, wilhoit: null, points: null, temperature_coverage: null,
            evidence_completeness: {
                score: 6, max: 8,
                checklist: {
                    has_source_calculations: true, has_statmech_source: true, has_frequency_evidence: true,
                    has_sp_or_energy_evidence: true, has_temperature_dependent_model: true, has_uncertainty: false,
                    has_geometry_validation: true, has_scf_stability: false,
                },
            },
            provenance: {
                primary_calculation: {
                    calculation_ref: "calc_sp_1",
                    calculation_type: "sp",
                    converged: null,
                    geometry_validation_status: "not_present",
                    scf_stability_status: "not_present",
                    level_of_theory: lot,
                    software: { software_release_ref: "srel_1", software: "Gaussian", version: "Gaussian 16" },
                },
                level_of_theory: lot,
                software_release: null,
                workflow_tool_release: null,
                statmech_ref: "sm_1",
                freq_calculation_ref: "calc_freq_1",
                sp_calculation_ref: "calc_sp_1",
                conformer_observation_ref: "co_1",
                conformer_group_ref: groupOneRef,
            },
            group_additivity: null,
        },
        {
            // Population B: no resolvable primary calculation, Arkane
            // software, no conformer link -- the real archive shape
            // (thermo id 4, spe_dfcw4tvy6tkqxnyittmn6d3vdu).
            thermo_ref: "thm_two",
            scientific_origin: "computed", model_kind: "nasa",
            review: { status: "not_reviewed", reviewed_at: null, reviewer_kind: null },
            supersession: null,
            h298_kj_mol: 192.4, s298_j_mol_k: 380.3, h298_uncertainty_kj_mol: null, s298_uncertainty_j_mol_k: null,
            nasa: null, nasa9: null, wilhoit: null, points: null, temperature_coverage: null,
            evidence_completeness: { score: 3, max: 8, checklist: { has_source_calculations: false, has_statmech_source: true } },
            provenance: {
                primary_calculation: null,
                level_of_theory: null,
                software_release: { software_release_ref: "srel_arkane", software: "Arkane", version: "1.1.0" },
                workflow_tool_release: null,
                statmech_ref: null,
                freq_calculation_ref: null,
                sp_calculation_ref: null,
                conformer_observation_ref: null,
                conformer_group_ref: null,
            },
            group_additivity: null,
        },
        {
            // Linked to the OTHER named conformer (cg_two) -- the exact
            // shape a binary matched/unmatched split gets wrong: this
            // record IS linked to a basin, just not the one selected by
            // default. Must render under "From conformer_2", never lumped
            // into "no conformer link".
            thermo_ref: "thm_three",
            scientific_origin: "computed", model_kind: "nasa",
            review: { status: "not_reviewed", reviewed_at: null, reviewer_kind: null },
            supersession: null,
            h298_kj_mol: 150.1, s298_j_mol_k: 200.2, h298_uncertainty_kj_mol: null, s298_uncertainty_j_mol_k: null,
            nasa: null, nasa9: null, wilhoit: null, points: null, temperature_coverage: null,
            evidence_completeness: { score: 8, max: 8, checklist: {} },
            provenance: {
                primary_calculation: {
                    calculation_ref: "calc_sp_3", calculation_type: "sp", converged: null,
                    geometry_validation_status: "not_present", scf_stability_status: "not_present",
                    level_of_theory: lot, software: null,
                },
                level_of_theory: lot,
                software_release: null,
                workflow_tool_release: null,
                statmech_ref: "sm_3",
                freq_calculation_ref: "calc_freq_3",
                sp_calculation_ref: "calc_sp_3",
                conformer_observation_ref: "co_3",
                conformer_group_ref: groupTwoRef,
            },
            group_additivity: null,
        },
    ]
}

function statmechRecord(ref: string, withConformers: boolean, conformers: Array<{ conformer_group_ref: string; label: string }>) {
    return {
        statmech: {
            statmech_ref: ref, scientific_origin: "computed", statmech_treatment: "rrho",
            rigid_rotor_kind: "asymmetric_top", point_group: "D3h", external_symmetry: 6, is_linear: false,
            uses_projected_frequencies: null, optical_isomers: 1, rotational_constant_a_cm1: null,
            rotational_constant_b_cm1: null, rotational_constant_c_cm1: null,
            frequency_scale_factor_value: 0.999, note: null, created_at: "2026-07-29T08:26:29.315550",
            review: { status: "not_reviewed", reviewed_at: null, reviewer_kind: null },
        },
        supersession: null,
        species: {
            species_ref: "spc_atp56uqux2ajao7hvckx7gx7ca", species_entry_ref: entryRef,
            species_entry_label: null, canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N",
            charge: 0, multiplicity: 2,
        },
        transition_state: null,
        frequency_scale_factor: null,
        software_release: { software_release_ref: "srel_arkane", software: "Arkane", version: "1.1.0" },
        workflow_tool_release: null, literature: null,
        evidence_summary: {
            source_calculation_count: 3, has_opt_calculation: true, has_freq_calculation: true,
            has_sp_calculation: true, sp_from_optimization: false, has_rotor_scans: false,
            torsion_count: 0, has_frequency_scale_factor: true, has_conformer_context: true,
        },
        available_sections: {
            has_source_calculations: true, has_torsions: false, has_electronic_levels: false,
            has_frequencies: true, has_conformers: true, has_review: true,
        },
        ...(withConformers ? { conformers } : {}),
    }
}

function statmechRecords(withConformers: boolean) {
    return [
        statmechRecord("sm_1", withConformers, [{ conformer_group_ref: groupOneRef, label: "conformer_1" }]),
        statmechRecord("sm_2", withConformers, []),
        statmechRecord("sm_3", withConformers, [{ conformer_group_ref: groupTwoRef, label: "conformer_2" }]),
    ]
}

const relativeEnergyBodies: unknown[] = []

/** The card whose own label (not a select option, table row or note) is `label`. */
function cardFor(label: string): HTMLElement {
    const node = Array.from(document.querySelectorAll(".conformer-card-label")).find((candidate) => candidate.textContent === label)
    if (!node) throw new Error(`No card labelled ${label}`)
    return node.closest(".conformer-card") as HTMLElement
}

const cardLabels = () => Array.from(document.querySelectorAll(".conformer-card-label")).map((node) => node.textContent)

function handlers(options: HandlerOptions = {}) {
    fixtureFlags = { twoLevels: options.twoLevels, typedLabel: options.typedLabel }
    return [
        http.get("/api/v1/scientific/species/search", () => {
            if (options.status) return HttpResponse.json({ detail: "archive unavailable" }, { status: options.status })
            if (options.malformed) return HttpResponse.json({ records: [{ species_ref: "spc_bad" }] })
            if (options.empty) return HttpResponse.json({ records: [] })
            return HttpResponse.json({ records: [{
                species_ref: "spc_atp56uqux2ajao7hvckx7gx7ca",
                canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", formula: "CH3",
                charge: 0, multiplicity: 2,
                entries: [{
                    species_entry_ref: entryRef, species_entry_kind: "minimum", electronic_state_kind: "ground",
                    review: { status: "not_reviewed" },
                    availability: options.noEvidence
                        ? { has_thermo: false, has_statmech: false, has_transport: false, has_conformers: false, calculation_count: 0 }
                        : options.onlyConstrained
                            ? { has_thermo: false, has_statmech: false, has_transport: false, has_conformers: false, calculation_count: 10 }
                            : { has_thermo: true, has_statmech: true, has_transport: false, has_conformers: true, calculation_count: 10 },
                }],
            }] })
        }),
        http.get("/api/v1/scientific/conformers/search", () => {
            if (options.status) return HttpResponse.json({ detail: "archive unavailable" }, { status: options.status })
            if (options.onlyConstrained) return HttpResponse.json({ records: [], constrained_groups_omitted: options.constrainedOmitted ?? 7 })
            if (options.noConformers || options.noEvidence) {
                return HttpResponse.json({ records: [], constrained_groups_omitted: options.constrainedOmitted })
            }
            if (options.singleConformer) {
                return HttpResponse.json({ records: [conformerRecords()[0]], constrained_groups_omitted: options.constrainedOmitted })
            }
            // `conformers/search` orders by review rank, not by label number, so
            // the archive really can return conformer_2 ahead of conformer_1 --
            // measured on spe_mbdqifmaclaakukr7agxbuq3wa, which returns 3, 2, 1.
            if (options.reversedOrder) return HttpResponse.json({ records: [...conformerRecords()].reverse() })
            return HttpResponse.json({ records: conformerRecords(), constrained_groups_omitted: options.constrainedOmitted })
        }),
        http.get(`/api/v1/scientific/species-entries/${entryRef}/thermo`, () => HttpResponse.json({
            species_entry_ref: entryRef,
            review_summary: { approved: 0, under_review: 0, not_reviewed: 3, deprecated: 0, rejected: 0, total: 3 },
            records: thermoRecords(),
            pagination: { offset: 0, limit: 50, returned: 3, total: 3 },
        })),
        http.get(`/api/v1/scientific/species-entries/${entryRef}/statmech`, ({ request }) => {
            const includesConformers = new URL(request.url).searchParams.getAll("include").includes("conformers")
            if (includesConformers && options.statmechConformersIncludeFails) {
                return HttpResponse.json({ detail: "conformer include unavailable" }, { status: 503 })
            }
            return HttpResponse.json({
                review_summary: { approved: 0, under_review: 0, not_reviewed: 3, deprecated: 0, rejected: 0, total: 3 },
                records: statmechRecords(includesConformers),
                pagination: { offset: 0, limit: 50, returned: 3, total: 3 },
            })
        }),
        http.get(`/api/v1/scientific/species-entries/${entryRef}/transport`, () => HttpResponse.json({
            review_summary: { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 },
            records: [],
            pagination: { offset: 0, limit: 50, returned: 0, total: 0 },
        })),
        // Distinct energies per sp calculation ref -- a fixture where every
        // row shares one value cannot prove this page joins by the row's
        // OWN calculation_ref rather than always showing the first energy
        // it fetched.
        http.get("/api/v1/scientific/species-calculations/search", async ({ request }) => {
            const type = new URL(request.url).searchParams.get("calculation_type")
            if (type === "opt") {
                if (options.optSecondLevel) await new Promise((resolve) => setTimeout(resolve, 400))
                if (options.optFails) return HttpResponse.json({ detail: "archive unavailable" }, { status: 503 })
                const opt = (ref: string, hartree: number) => ({
                    calculation: { calculation_ref: ref, calculation_type: "opt" }, energy: { energy_hartree: hartree, energy_kind: "final_energy" },
                    level_of_theory: options.optSecondLevel && ref === "calc_opt_3" ? lotB : lot, software_release: gaussian,
                })
                return HttpResponse.json({ records: [opt("calc_opt_1a", -75.9), opt("calc_opt_1b", -75.8), opt("calc_opt_2", -75.95), opt("calc_opt_3", -76.0)] })
            }
            if (options.spEnergiesFail) return HttpResponse.json({ detail: "archive unavailable" }, { status: 503 })
            return HttpResponse.json({
                records: [
                    { calculation: { calculation_ref: "calc_sp_1", calculation_type: "sp" }, energy: { energy_hartree: -76.111111, energy_kind: "electronic_energy" }, level_of_theory: lot, software_release: gaussian },
                    ...(options.omitSp1b ? [] : [{ calculation: { calculation_ref: "calc_sp_1b", calculation_type: "sp" }, energy: { energy_hartree: -76.222222, energy_kind: "electronic_energy" }, level_of_theory: options.twoLevels ? lotB : lot, software_release: gaussian }]),
                    { calculation: { calculation_ref: "calc_sp_3", calculation_type: "sp" }, energy: { energy_hartree: -76.333333, energy_kind: "electronic_energy" }, level_of_theory: lot, software_release: options.twoPrograms ? orca : gaussian },
                ],
            })
        }),
        http.get(`/api/v1/scientific/species-entries/${entryRef}/conformer-usage`, () => (
            options.usageFails
                ? HttpResponse.json({ detail: "unavailable" }, { status: 503 })
                : HttpResponse.json({
                    species_entry_ref: entryRef,
                    request: { hidden_by_default: { counts: { rejected: 2 }, counted: "records" } },
                    ensemble_thermo_refs: ["thm_ensemble"],
                    groups: [
                        { conformer_group_ref: groupOneRef, merged_into_conformer_group_ref: null, thermo: [{ thermo_ref: "thm_one", declared_by: "depositor" }], kinetics: [] },
                        {
                            conformer_group_ref: groupTwoRef, merged_into_conformer_group_ref: groupOneRef, thermo: [],
                            kinetics: [{
                                kinetics_ref: "kin_one", reaction_entry_ref: "rxe_one", role: "reactant", subject_key: "r1",
                                conformer_selection_kind: "single", ensemble_policy: "single_structure",
                            }],
                        },
                    ],
                })
        )),
        http.post(`/api/v1/scientific/species-entries/${entryRef}/conformers/relative-energies`, async ({ request }) => {
            relativeEnergyBodies.push(await request.json())
            const member = (extra: Record<string, unknown>) => ({
                conformer_ref: groupTwoRef, status: "present", relative_energy_kj_mol: 12.345, value_hartree: -76.33,
                energy_calculation_refs: ["calc_sp_3"], absent_reason: null, alternates: [], detail: [], ...extra,
            })
            const second = options.energyAnswer === "absent"
                ? member({ status: "absent", relative_energy_kj_mol: null, value_hartree: null, energy_calculation_refs: [], absent_reason: "no_structure_determination" })
                : options.energyAnswer === "multiple_recipes"
                    ? member({ status: "absent", relative_energy_kj_mol: null, value_hartree: null, energy_calculation_refs: [], absent_reason: "multiple_recipes_at_level" })
                    : options.energyAnswer === "reference_unavailable"
                        ? member({ relative_energy_kj_mol: null, detail: ["reference_unavailable"] })
                        : options.energyAnswer === "two_calculations"
                            ? member({ energy_calculation_refs: ["calc_sp_3", "calc_sp_1b"] })
                        : options.energyAnswer === "disagree"
                            ? member({
                                status: "unresolved", relative_energy_kj_mol: null, value_hartree: null, absent_reason: "repeat_values_disagree",
                                energy_calculation_refs: [], determination_refs: ["d1", "d2"],
                                alternates: [{ determination_ref: "d1", value_hartree: -76.1 }, { determination_ref: "d2", value_hartree: -76.2 }],
                            })
                            : member({})
            const first = options.energyAnswer === "reference_unavailable"
                ? { conformer_ref: groupOneRef, status: "absent", relative_energy_kj_mol: null, value_hartree: null, energy_calculation_refs: [], absent_reason: "no_value_at_requested_level", alternates: [], detail: [] }
                : { conformer_ref: groupOneRef, status: "reference", relative_energy_kj_mol: 0, value_hartree: -76.1, energy_calculation_refs: ["calc_sp_1"], absent_reason: null, alternates: [], detail: [] }
            return HttpResponse.json({
                outcome: options.energyAnswer === "reference_unavailable" ? "reference_unavailable" : options.energyAnswer === "multiple_recipes" ? "multiple_recipes_at_level" : "relative_energies",
                basis: "stated",
                reference: { conformer_ref: groupOneRef, status: first.status, absent_reason: first.absent_reason },
                members: [first, second],
            })
        }),
        http.get("/api/v1/scientific/geometries/:ref", ({ params }) => HttpResponse.json({
            geometry_ref: params.ref, natoms: 2, geom_hash: "h", format: "cartesian", coordinate_units: "angstrom", created_at: "2026-01-01",
            atoms: [
                { atom_index: 1, element: "C", x: 0, y: 0, z: 0 },
                { atom_index: 2, element: "H", x: 1.1, y: 0, z: 0 },
            ],
            xyz_text: "2\n\nC 0 0 0\nH 1.1 0 0",
        })),
        http.get("/api/v1/scientific/networks/search", () => HttpResponse.json({ records: [], pagination: { offset: 0, limit: 1, returned: 0, total: 0 } })),
        http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json({ records: [], pagination: { offset: 0, limit: 1, returned: 0, total: 0 } })),
    ]
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); relativeEnergyBodies.length = 0; cleanup(); window.history.replaceState({}, "", "/") })
afterAll(() => server.close())

/** Links to one record, found by their target; the link text is words, never the ref. */
const linksTo = (href: string) => waitFor(() => {
    const found = Array.from(document.querySelectorAll(`a[href="${href}"]`))
    expect(found.length).toBeGreaterThan(0)
    return found
})
const linksNow = (href: string) => Array.from(document.querySelectorAll(`a[href="${href}"]`))

describe("species-entry page: identity and errors", () => {
    it("renders the CH3 identity without the removed availability card grid", async () => {
        const user = userEvent.setup()
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        // The molecule is named by its SMILES; the formula is a field of the molecule page only.
        const heading = await screen.findByRole("heading", { level: 1, name: "[CH3]" })
        expect(heading).toBeVisible()
        await waitFor(() => expect(titleHasKind(document.title, "/species-entries/:ref")).toBe(true))
        expect(document.title).toBe("[CH3] · Molecule · TCKDB")
        expect(heading.querySelector("sub")).toBeNull()
        const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" })
        expect(within(crumbs).getByRole("link", { name: "[CH3]" })).toHaveAttribute("href", "/species/spc_atp56uqux2ajao7hvckx7gx7ca")
        expect(crumbs.querySelector("sub")).toBeNull()
        expect(screen.queryByText("Formula", { exact: true })).not.toBeInTheDocument()
        expect(document.querySelector(".species-face-formula")).toBeNull()
        expect(screen.getByText("0 / doublet (2)")).toBeVisible()
        expect(screen.getByText("Conformers · Thermochemistry · Statistical mechanics")).toBeVisible()

        // SMILES and InChIKey are ALWAYS visible chemistry identifiers in
        // the identity header -- never behind the References disclosure.
        // Labeled explicitly (and honestly: this record only carries an
        // InChIKey, never a full InChI, so the label says "InChIKey").
        // These render in `RecordIdentityHeader`'s own shared `dl.kv-list.record-identity-
        // facts`, the same primitive every other record page's identity
        // tier uses (see `SpeciesEntrySummary.tsx`'s own comment).
        const facts = document.querySelector("dl.kv-list.record-identity-facts") as HTMLElement
        expect(facts).not.toBeNull()
        expect(within(facts).getByText("SMILES").nextElementSibling).toHaveTextContent("[CH3]")
        expect(within(facts).getByText("InChIKey").nextElementSibling).toHaveTextContent("WCYWZMWISLQXQU-UHFFFAOYSA-N")
        expect(within(facts).queryByText("InChI", { exact: true })).not.toBeInTheDocument()

        // Public refs are collapsed by default (References disclosure) but
        // present, visible, and copyable once opened -- never hidden by
        // substituting a label for the ref itself. Only the RELATED parent
        // species ref lives here now -- InChIKey moved to the always-
        // visible identifiers row above, and this entry's OWN ref
        // (`species_entry_ref`) is no longer in this list at all: it
        // renders first, inline, in the identity header's own-ref fact
        // instead (see `RefsDisclosure.tsx`'s own docstring), so
        // References has 1 row.
        expect(screen.queryByText("spc_atp56uqux2ajao7hvckx7gx7ca")).not.toBeVisible()
        // Scoped to the entry hero -- other RefsDisclosures on this page
        // (e.g. a conformer card's own) can carry the same "References (1)"
        // count coincidentally.
        const hero = document.querySelector(".entry-hero") as HTMLElement
        await user.click(within(hero).getByText(bySummaryText("References (1)")))
        expect(within(hero).getByRole("link", { name: "spc_atp56uqux2ajao7hvckx7gx7ca" })).toHaveAttribute(
            "href", "/species/spc_atp56uqux2ajao7hvckx7gx7ca",
        )
        const refsPanel = within(hero).getByText(bySummaryText("References (1)")).closest("details") as HTMLElement
        expect(within(refsPanel).queryByText("InChIKey")).not.toBeInTheDocument()

        // This entry's own ref: first fact in the identity block, at rest,
        // with the data face and a copy button -- never inside References.
        expect(within(facts).getByText("Entry ref")).toBeVisible()
        const ownRefValue = within(facts).getByText(entryRef)
        expect(ownRefValue).toBeVisible()
        expect(ownRefValue.tagName).toBe("CODE")
        expect(ownRefValue).toHaveClass("data")
        expect(Array.from(facts.children)[0]).toHaveTextContent("Entry ref")
        expect(within(facts).getByRole("button", { name: /copy entry ref/i })).toBeVisible()
        expect(within(refsPanel).queryByText(entryRef)).not.toBeInTheDocument()

        // The availability card grid ("Available in this entry" / "View
        // record section") is gone -- plain navigation replaced it.
        expect(screen.queryByText("Available in this entry")).not.toBeInTheDocument()
        expect(screen.queryByText("Unavailable in this entry")).not.toBeInTheDocument()
        expect(screen.queryByRole("link", { name: "View record section" })).not.toBeInTheDocument()
    })

    // Item 5 (findability PR): "Transition states for reactions of this
    // species" links to the TS browse with `participant_smiles` prefilled
    // to this entry's own canonical SMILES. Also pins its PLACEMENT: it must
    // not render above the breadcrumb-adjacent identity
    // block. It must render AFTER the
    // heading in document order (`PageShell` renders `identity` before
    // `children`), which a DOM-order check on `compareDocumentPosition`
    // catches and a same-page `getByRole` presence check would not.
    it('links "Transition states for reactions of this molecule" to the TS browse with participant_smiles prefilled, placed after the identity heading', async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        const heading = await screen.findByRole("heading", { name: "[CH3]" })

        const link = screen.getAllByRole("link", { name: "Transition states for reactions of this molecule" })[0]
        // Points at the canonical `/transition-states` path now (its own
        // route, per the per-kind browse paths change), not the legacy
        // `/species?kind=transition_state`.
        expect(link).toHaveAttribute(
            "href",
            `/transition-states?participant_smiles=${encodeURIComponent("[CH3]")}`,
        )

        // DOCUMENT_POSITION_FOLLOWING (4) means `link` comes AFTER
        // `heading` in the DOM -- below the identity block, not above it.
        expect(heading.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

        // It is not a bare `<p><Link>` with no class -- `index.css`'s
        // `a { color: inherit; text-decoration: none }` would make it read as a
        // stray, unstyled heading. It renders through `.note`
        // (the house muted-line primitive, `.note a` gives the link
        // itself the accent/underline treatment), placed with the identity
        // block via `SpeciesEntrySummary.tsx`'s `EntryIdentity`.
        const wrappingParagraph = link.closest("p") as HTMLElement
        expect(wrappingParagraph.className.split(" ")).toContain("note")
    })

    it("distinguishes empty, malformed-success, HTTP error, and loading states", async () => {
        // Three separate simulated page loads for the SAME `entryRef` --
        // `useSpeciesEntry`'s requests are cached across a real remount
        // (see `api/requestCache.ts`, added for the tab/Back-navigation
        // fix), which is exactly right for a browser session where the
        // archive's answer for one ref doesn't change mid-visit. It is
        // wrong for this test's technique of replaying THREE different
        // server states against one ref, so each scenario below clears the
        // cache first -- otherwise scenario 2 would just see scenario 1's
        // cached (successful, empty) result and never reach its own
        // handler.
        server.use(...handlers({ empty: true }))
        // Hold the entry lookup so the loading state is still on screen when
        // asserted; a resolver that returns nothing falls through to the
        // `empty` handler once released. `findBy`, not `getBy`: the page is
        // lazy-loaded, so the Suspense fallback can render first.
        let releaseLookup: () => void = () => {}
        const lookupHeld = new Promise<void>((resolve) => { releaseLookup = resolve })
        server.use(http.get("/api/v1/scientific/species/search", async () => { await lookupHeld }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        expect(await screen.findByRole("heading", { name: "Loading species entry" })).toBeVisible()
        releaseLookup()
        expect(await screen.findByRole("heading", { name: "Entry not found" })).toBeVisible()
        cleanup()
        resetAllRequestCaches()
        server.use(...handlers({ malformed: true }))
        render(<App />)
        expect(await screen.findByRole("alert")).toHaveTextContent("Entry data could not be read")
        cleanup()
        resetAllRequestCaches()
        server.use(...handlers({ status: 503 }))
        render(<App />)
        expect(await screen.findByRole("alert")).toHaveTextContent("Entry unavailable")
    })

    it("canonicalizes an unrecognized section path segment to the default tab's own path", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}/calculations`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        await waitFor(() => expect(window.location.pathname).toBe(`/species-entries/${entryRef}/geometry`))
        expect(screen.getByRole("tab", { name: "Geometry" })).toHaveAttribute("aria-selected", "true")
    })
})

describe("species-entry page: conformer picker", () => {
    it("defaults to the FIRST CARD AS DISPLAYED even when the archive returns a different order", async () => {
        // The wire hands back conformer_2 first (review rank), the cards render
        // conformer_1 first (label order). A default of `conformers[0]` would
        // highlight the second card -- which reads as a bug, not a ranking.
        server.use(...handlers({ reversedOrder: true }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        // The heading renders before the cards do, and the selection self-heal
        // writes the URL a tick after that -- so both must be waited for, not
        // sampled once. This raced in CI roughly one run in six.
        await waitFor(() => expect(document.querySelectorAll(".conformer-card")).toHaveLength(2))
        const cards = document.querySelectorAll(".conformer-card")
        await waitFor(() => expect(
            within(cards[0] as HTMLElement).getByRole("button", { name: /Conformer Group 1/ }),
        ).toHaveAttribute("aria-pressed", "true"))
        expect(within(cards[1] as HTMLElement).getByRole("button", { name: /Conformer Group 2/ })).toHaveAttribute("aria-pressed", "false")
        // The self-heal must be bound to DISPLAY order too, not just the
        // highlighted card: a default that highlighted the first card but
        // still wrote the archive's own first-returned ref (conformer_2)
        // into the URL would pass the two assertions above while still
        // being wrong -- the address bar would name a different conformer
        // than the one visibly selected.
        await waitFor(() => expect(new URLSearchParams(window.location.search).get("conformer")).toBe(groupOneRef))
    })

    it("shows one basin card per conformer, each with its own distinct counts, and defaults to selecting the first", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        // "conformer_1"/"conformer_2" are the ARCHIVE'S deposited labels
        // (auto-numbered basins); the page renders them as "Conformer
        // Group N" -- see `conformerLabel` (domain/conformerEvidence.ts).
        const conformerOne = cardFor("Conformer Group 1")
        const conformerTwo = cardFor("Conformer Group 2")
        expect(within(conformerOne).getByRole("button", { name: /Conformer Group 1/ })).toHaveAttribute("aria-pressed", "true")
        expect(within(conformerTwo).getByRole("button", { name: /Conformer Group 2/ })).toHaveAttribute("aria-pressed", "false")
        // Counts stay distinct: observations, calculation rows (with their
        // own opt/freq/sp breakdown), and coverage are three DIFFERENT
        // units, never conflated -- checked on BOTH cards, not just the
        // first (a mutation reading every card's coverage off
        // conformers[0] would still pass a first-card-only check). The
        // breakdown (3 opt/2 freq/2 sp on card one) is the raw calculation
        // count per stage; the coverage line below it (2/2 obs, a
        // DIFFERENT number) is how many OBSERVATIONS have that stage --
        // labeling both as "obs" makes the coverage line's unit explicit,
        // never letting a reader sum it against calculation rows.
        expect(within(conformerOne).getByText("Found by 7 calculations: 3 geometry optimisations, 2 frequencies, 2 single-point energies.")).toBeVisible()
        expect(within(conformerTwo).getByText("Found by 3 calculations: 1 geometry optimisation, 1 frequency, 1 single-point energy.")).toBeVisible()
        // The URL becomes addressable for the default selection (reload
        // survives it). `waitFor`, not a bare expect: the self-heal runs in
        // an effect AFTER the render that paints the cards, so a synchronous
        // read here is a race -- it won locally and lost on CI, which is the
        // worst way for a timing bug to present.
        await waitFor(() => {
            expect(new URLSearchParams(window.location.search).get("conformer")).toBe(groupOneRef)
        })
    })

    it("renders the evidence-linkage panel under the picker, scoped to the SELECTED conformer, and updates it when the selection changes", async () => {
        // No page-level test exercised this panel before -- removing the
        // `<ConformerEvidenceLinkage>` line from `SpeciesEntryPage.tsx`, or
        // wiring it to the wrong conformer, passed every other test. This
        // is that coverage: the panel must be present under the picker,
        // must reflect conformer ONE's own numbers by default, and must
        // switch to conformer TWO's own (different) numbers once selected
        // -- never staying pinned to whichever conformer loaded first.
        const user = userEvent.setup()
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })

        const panelHeading = () => screen.getByRole("heading", { name: /^Evidence for / })
        const stepFor = (kind: "observations" | "calculations" | "geometries") =>
            document.querySelector(`[data-linkage-step="${kind}"]`) as HTMLElement
        // The step figures live inside a collapsed-by-default `<details>`
        // (the "mechanics", one click away from the prose story) -- open it
        // once; it stays open across the conformer switch below since
        // re-selecting a conformer re-renders the panel's CONTENT, not the
        // `<details>` element's own open/closed state.
        const openMechanics = () => user.click(screen.getByText(/^How this evidence connects/))

        expect(panelHeading()).toHaveTextContent("Evidence for Conformer Group 1")
        await openMechanics()
        expect(within(stepFor("observations")).getByText("2")).toBeVisible()
        expect(within(stepFor("calculations")).getByText("7")).toBeVisible()
        expect(within(stepFor("geometries")).getByText("2")).toBeVisible()

        await user.click(within(cardFor("Conformer Group 2"))
            .getByRole("button", { name: /Conformer Group 2/ }))

        expect(await screen.findByRole("heading", { name: "Evidence for Conformer Group 2" })).toBeVisible()
        const details = screen.getByText(/^How this evidence connects/).closest("details") as HTMLDetailsElement
        if (!details.open) await openMechanics()
        expect(within(stepFor("observations")).getByText("1")).toBeVisible()
        expect(within(stepFor("calculations")).getByText("3")).toBeVisible()
        expect(within(stepFor("geometries")).getByText("1")).toBeVisible()
    })

    it("collapses each conformer card's own ref behind a References disclosure, keeping the basin label visible outside it", async () => {
        const user = userEvent.setup()
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        const conformerOne = cardFor("Conformer Group 1")
        expect(within(conformerOne).getByText("Conformer Group 1")).toBeVisible()
        expect(within(conformerOne).getByText(bySummaryText("References (1)"))).toBeInTheDocument()
        expect(within(conformerOne).queryByText(groupOneRef)).not.toBeVisible()
        await user.click(within(conformerOne).getByText(bySummaryText("References (1)")))
        expect(within(conformerOne).getByRole("link", { name: groupOneRef })).toBeVisible()
    })

    it("states honestly when the entry has no projected conformer basins, while entry-level tabs still work", async () => {
        const user = userEvent.setup()
        server.use(...handlers({ noConformers: true }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        expect(await screen.findByRole("heading", { name: "Its 3D shapes" })).toBeVisible()
        expect(screen.getByText("No conformers are recorded for this entry.")).toBeVisible()
        expect(screen.getByText("No conformers are recorded for this entry, so there is no geometry evidence to show.")).toBeVisible()
        // Thermo/statmech/transport are entry-scoped lists, independent of
        // whether any conformer basin is projected -- they still render.
        await user.click(screen.getByRole("tab", { name: "Thermochemistry" }))
        expect(await within(await screen.findByRole("tabpanel")).findByText("thm_one")).toBeInTheDocument()
        expect(within(screen.getByRole("tabpanel")).getByText("thm_two")).toBeInTheDocument()
    })

    it("says under the shapes heading how many constrained geometries are not listed as conformers", async () => {
        server.use(...handlers({ constrainedOmitted: 7 }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        expect(await screen.findByRole("heading", { name: "Its 3D shapes" })).toBeVisible()
        expect(screen.getByText("7 constrained geometries, such as points along a reaction path, are not listed as conformers.")).toBeVisible()
        expect(document.querySelectorAll(".conformer-card")).toHaveLength(2)
    })

    it("uses the singular wording for one constrained geometry", async () => {
        server.use(...handlers({ constrainedOmitted: 1 }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        expect(await screen.findByText("1 constrained geometry, such as a point along a reaction path, is not listed as a conformer.")).toBeVisible()
    })

    it("says nothing about constrained geometries when none were left out", async () => {
        server.use(...handlers({ constrainedOmitted: 0 }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        expect(await screen.findByRole("heading", { name: "Its 3D shapes" })).toBeVisible()
        await waitFor(() => expect(cardLabels()).toHaveLength(2))
        expect(screen.queryByText(/constrained geometr/)).not.toBeInTheDocument()
    })

    it("keeps the sentence with the empty list when every shape was left out", async () => {
        server.use(...handlers({ noConformers: true, constrainedOmitted: 7 }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        expect(await screen.findByText("No conformers are recorded for this entry.")).toBeVisible()
        expect(screen.getByText("7 constrained geometries, such as points along a reaction path, are not listed as conformers.")).toBeVisible()
    })

    it("still shows the sentence for an entry whose only groups are constrained geometries", async () => {
        server.use(...handlers({ onlyConstrained: true }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        expect(await screen.findByRole("heading", { name: "Its 3D shapes" })).toBeVisible()
        expect(await screen.findByText("No conformers are recorded for this entry.")).toBeVisible()
        expect(screen.getByText("7 constrained geometries, such as points along a reaction path, are not listed as conformers.")).toBeVisible()
    })

    it("shows ONE empty state and no tab strip when the entry has nothing recorded at all (the N2 case)", async () => {
        server.use(...handlers({ noEvidence: true }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        expect(await screen.findByRole("heading", { name: "Its 3D shapes" })).toBeVisible()
        expect(screen.getByText("No conformers are recorded for this entry.")).toBeVisible()
        // Exactly one empty-state sentence on the page -- not the picker's
        // own message, a separate evidence panel, AND a tab-panel fallback
        // all saying the same thing three different ways.
        expect(screen.getAllByText(/no conformers are recorded/i)).toHaveLength(1)
        // No tab strip at all when there is nothing to switch between.
        expect(screen.queryByRole("tablist")).not.toBeInTheDocument()
        expect(screen.queryByRole("tab", { name: "Geometry" })).not.toBeInTheDocument()
        expect(screen.queryByRole("tab", { name: /^Transport/ })).not.toBeInTheDocument()
        // Nor the "Evidence for <conformer>" panel, which has no conformer
        // to be evidence for.
        expect(screen.queryByText(/^Evidence for /)).not.toBeInTheDocument()
    })

    it("still reaches the reported values of an entry whose only records are reference tier", async () => {
        const user = userEvent.setup()
        const reference = { thermo_ref: "thm_ref_a", scientific_origin: "experimental", model_kind: "scalar", review: { status: "not_reviewed", reviewed_at: null, reviewer_kind: null }, h298_kj_mol: 99.9, tier: "reference", reported_as: "experimental", evidence_basis: "none" }
        const asked: string[] = []
        server.use(
            http.get(`/api/v1/scientific/species-entries/${entryRef}/thermo`, ({ request }) => {
                const url = new URL(request.url)
                const shown = url.searchParams.get("include_reference") === "true"
                if (shown) asked.push(url.search)
                return HttpResponse.json({
                    species_entry_ref: entryRef,
                    review_summary: { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 },
                    records: [],
                    pagination: { offset: 0, limit: 50, returned: 0, total: 0 },
                    request: { reference_tier: { not_shown: 1, include_with: "include_reference=true", counted: "records", mode: "offset" } },
                    ...(shown ? {
                        reference_records: [reference],
                        reference_pagination: { offset: 0, limit: 50, returned: 1, total: 1, mode: "offset", next_cursor: null },
                    } : {}),
                })
            }),
            ...handlers({ noEvidence: true }),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        const group = await screen.findByRole("group", { name: "Reference thermo records" })
        expect(within(group).getByText("1 reference record not shown")).toBeVisible()
        expect(screen.queryByRole("tablist")).not.toBeInTheDocument()
        await user.click(within(group).getByRole("button", { name: "Show" }))
        expect(await screen.findByRole("region", { name: "Reported values (not TCKDB scientific record)" })).toBeVisible()
        expect(await screen.findByText("Reported thermo value 1")).toBeVisible()
        expect(asked).toHaveLength(1)
    })

    it("keeps the shapes heading and says so plainly when there is exactly one basin", async () => {
        server.use(...handlers({ singleConformer: true }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        expect(await screen.findByRole("heading", { name: "Its 3D shapes" })).toBeVisible()
        expect(document.querySelector(".conformer-picker-note")).toBeNull()
        expect(document.querySelector(".shape-energy-controls")).toBeNull()
        expect(document.querySelector(".shape-card-energy")).toBeNull()
        expect(document.querySelector(".shape-energy-table")).toBeNull()
        expect(screen.queryByText(/Not shown until you choose a level/)).not.toBeInTheDocument()
        expect(document.querySelectorAll(".conformer-card")).toHaveLength(1)
    })
})

describe("species-entry page: tabs are a real, keyboard-operable ARIA tablist", () => {
    it("has tablist/tab/tabpanel roles wired together (including aria-controls), and ArrowRight moves focus without stealing selection", async () => {
        const user = userEvent.setup()
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        const tablist = screen.getByRole("tablist", { name: "Conformer evidence" })
        const geometryTab = within(tablist).getByRole("tab", { name: "Geometry" })
        const spTab = within(tablist).getByRole("tab", { name: "Single-point energy" })
        expect(geometryTab).toHaveAttribute("aria-selected", "true")
        expect(geometryTab).toHaveAttribute("aria-controls", "panel-geometry")
        expect(spTab).not.toHaveAttribute("aria-controls")
        expect(geometryTab).toHaveAttribute("tabIndex", "0")
        expect(spTab).toHaveAttribute("tabIndex", "-1")
        expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", geometryTab.id)
        expect(screen.getByRole("tabpanel")).toHaveAttribute("id", "panel-geometry")

        geometryTab.focus()
        await user.keyboard("{ArrowRight}")
        expect(document.activeElement).toBe(spTab)
        // Focus moved; selection (the active tab/panel) did not change yet --
        // manual-activation pattern.
        expect(geometryTab).toHaveAttribute("aria-selected", "true")
    })

    it("never renders one tab's content on another tab (thermo and statmech panels stay distinct)", async () => {
        const user = userEvent.setup()
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })

        await user.click(screen.getByRole("tab", { name: "Thermochemistry" }))
        expect(await within(screen.getByRole("tabpanel")).findByText("thm_one")).toBeInTheDocument()
        // Only one tabpanel is ever mounted at a time -- the statmech
        // record's own heading text must not appear on the thermo panel.
        expect(within(screen.getByRole("tabpanel")).queryByText("Statistical mechanics")).not.toBeInTheDocument()

        await user.click(screen.getByRole("tab", { name: "Statistical mechanics" }))
        // The record's card is found by its own heading id.
        await waitFor(() => expect(screen.getByRole("tabpanel").querySelector("#statmech-heading-sm_1")).not.toBeNull())
        expect(within(screen.getByRole("tabpanel")).queryByText("thm_one")).not.toBeInTheDocument()
        expect(within(screen.getByRole("tabpanel")).queryByText("Thermochemistry")).not.toBeInTheDocument()
    })

    it("shows the live transport empty state, not a hypothetical placeholder", async () => {
        const user = userEvent.setup()
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        await user.click(screen.getByRole("tab", { name: /^Transport/ }))
        expect(await screen.findByText(
            "No transport records are deposited for this entry. This is the archive's own answer — not a failed request — so nothing further will load if you retry.",
        )).toBeVisible()
    })

    it("marks tabs that have content using the entry's own availability, leaving the empty Transport tab undotted", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        const tablist = screen.getByRole("tablist", { name: "Conformer evidence" })
        // Default fixture: has_conformers/has_thermo/has_statmech true,
        // has_transport false.
        for (const name of ["Geometry", "Single-point energy", "Thermochemistry", "Statistical mechanics"]) {
            const tab = within(tablist).getByRole("tab", { name })
            expect(tab.querySelector(".entry-tab-dot")).not.toBeNull()
        }
        const transportTab = within(tablist).getByRole("tab", { name: /^Transport/ })
        expect(transportTab.querySelector(".entry-tab-dot")).toBeNull()
    })
})

describe("species-entry page: the Networks section", () => {
    const networkRow = (ref: string, surfaceKey: string) => ({
        network: { network_ref: ref, name: "typed by the depositor", surface_key: surfaceKey, review: { status: "not_reviewed" } },
        evidence_summary: { species_count: 11, reaction_count: 6, state_count: 7, channel_count: 21, solve_count: 1, kinetics_count: 21 },
    })

    it("lists the networks the entry is in, and the map node says N found and opens the section", async () => {
        server.use(...handlers())
        server.use(http.get("/api/v1/scientific/networks/search", () => HttpResponse.json({
            records: [networkRow("net_one", "H3N2.q0"), networkRow("net_two", "H4N2.q0")],
            pagination: { offset: 0, limit: 50, returned: 2, total: 2 },
        })))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        const first = await screen.findByRole("link", { name: "Network H3N2" })
        const section = screen.getByRole("heading", { name: "Networks" }).closest("section") as HTMLElement
        expect(first).toHaveAttribute("href", "/networks/net_one")
        expect(within(section).getByRole("link", { name: "Network H4N2" })).toHaveAttribute("href", "/networks/net_two")
        expect(document.body.textContent).not.toContain("typed by the depositor")
        const nodeLinks = await waitFor(() => {
            const found = screen.getAllByRole("list", { name: "Connected records" })
                .flatMap((list) => within(list).queryAllByRole("link", { name: /^Networks/ }))
            expect(found.length).toBeGreaterThan(0)
            return found
        })
        for (const link of nodeLinks) {
            expect(link.getAttribute("href")).toMatch(/#entry-networks$/)
            expect(link.closest("li")).toHaveTextContent("2 found")
            expect(link.closest("li")).not.toHaveTextContent("not listed yet")
        }
        expect(document.getElementById("entry-networks")).not.toBeNull()
    })

    it("has no Networks section for an entry in no network", async () => {
        let answered = false
        server.use(...handlers())
        server.use(http.get("/api/v1/scientific/networks/search", () => {
            answered = true
            return HttpResponse.json({ records: [], pagination: { offset: 0, limit: 50, returned: 0, total: 0 } })
        }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        await waitFor(() => expect(answered).toBe(true))
        // Let the answer reach the page; the section and its contents-list entry must still be absent.
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)) })
        expect(screen.queryByRole("heading", { name: "Networks" })).not.toBeInTheDocument()
        expect(screen.queryByText(/Loading the networks/)).not.toBeInTheDocument()
        expect(document.getElementById("entry-networks")).toBeNull()
        expect(document.querySelector('a[href$="#entry-networks"]')).toBeNull()
    })
})

describe("species-entry page: selecting a conformer scopes geometry, single-point, thermo and statmech to it", () => {
    it("keeps a link fragment when the page picks its default shape, and drops it when the reader picks another shape", async () => {
        const user = userEvent.setup()
        const scrollIntoView = vi.fn()
        Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, writable: true, value: scrollIntoView })
        try {
            server.use(...handlers())
            window.history.replaceState({}, "", `/species-entries/${entryRef}#shape-calculations`)
            render(<App />)
            await screen.findByRole("heading", { name: "Its 3D shapes" })
            await waitFor(() => expect(new URLSearchParams(window.location.search).get("conformer")).toBe(groupOneRef))
            expect(window.location.hash).toBe("#shape-calculations")
            expect(document.getElementById("shape-calculations")).not.toBeNull()
            scrollIntoView.mockClear()

            await user.click(within(cardFor("Conformer Group 2")).getByRole("button", { name: /Conformer Group 2/ }))
            await waitFor(() => expect(new URLSearchParams(window.location.search).get("conformer")).toBe(groupTwoRef))
            expect(window.location.hash).toBe("")
            expect(scrollIntoView).not.toHaveBeenCalled()
            expect(document.activeElement?.id).not.toBe("shape-calculations")
        } finally {
            delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView
        }
    })

    it("switches Geometry/SP tab content to the newly selected conformer's own evidence, and the choice survives via the URL", async () => {
        const user = userEvent.setup()
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        await waitFor(() => expect(document.querySelector('a[href="/geometries/geom_g1"]')).not.toBeNull())
        expect(document.querySelector('a[href="/geometries/geom_g3"]')).toBeNull()

        await user.click(within(cardFor("Conformer Group 2")).getByRole("button", { name: /Conformer Group 2/ }))
        await waitFor(() => expect(document.querySelector('a[href="/geometries/geom_g3"]')).not.toBeNull())
        expect(document.querySelector('a[href="/geometries/geom_g1"]')).toBeNull()
        expect(new URLSearchParams(window.location.search).get("conformer")).toBe(groupTwoRef)

        await user.click(screen.getByRole("tab", { name: "Single-point energy" }))
        expect((await linksTo("/calculations/calc_sp_3")).length).toBeGreaterThan(0)
        // The conformer choice is still the query param after a tab switch.
        expect(new URLSearchParams(window.location.search).get("conformer")).toBe(groupTwoRef)
    })

    it("lists every observation on the Single-point tab -- including one with TWO sp calculations and one with none", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}/sp`)
        render(<App />)
        // co_1 has two sp calculations -- both must render as their OWN row
        // (two "co_1" observation links), not just the first.
        expect(await linksTo("/conformer-observations/co_1")).toHaveLength(2)
        expect(linksNow("/conformer-observations/co_2").length).toBeGreaterThan(0)
        expect(linksNow("/calculations/calc_sp_1").length).toBeGreaterThan(0)
        expect(linksNow("/calculations/calc_sp_1b").length).toBeGreaterThan(0)
        expect(screen.getByText("no single-point calculation recorded")).toBeVisible()
    })

    it("surfaces the single-point energy VALUE on the entry page, not just a link to the calculation", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}/sp`)
        render(<App />)
        await linksTo("/calculations/calc_sp_1")
        // Two DIFFERENT calculations on the same observation must show
        // their OWN energy, not one value copied onto both rows.
        expect((await screen.findAllByText("-76.111111")).length).toBeGreaterThan(0)
        expect(screen.getAllByText("-76.222222").length).toBeGreaterThan(0)
    })

    it("reads the single-point energies once for the shapes and the single-point tab together, and never blocks the entry on them", async () => {
        let energyRequests = 0
        server.use(
            http.get("/api/v1/scientific/species-calculations/search", ({ request }) => {
                const params = new URL(request.url).searchParams
                if (params.get("limit") !== "1" && params.get("calculation_type") === "sp") energyRequests += 1
                return HttpResponse.json({ records: [], pagination: { offset: 0, limit: 200, returned: 0, total: 0 } })
            }),
            ...handlers(),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}/geometry`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        await waitFor(() => expect(energyRequests).toBe(1))
        fireEvent.click(screen.getByRole("tab", { name: /Single-point energy/ }))
        await screen.findByRole("heading", { name: "Single-point energy" })
        expect(energyRequests).toBe(1)
    })

    it("shows the entry while the energies are still on their way, and says they are", async () => {
        server.use(
            http.get("/api/v1/scientific/species-calculations/search", async () => {
                await new Promise((resolve) => setTimeout(resolve, 400))
                return HttpResponse.json({ records: [], pagination: { offset: 0, limit: 200, returned: 0, total: 0 } })
            }),
            ...handlers(),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}/sp`)
        render(<App />)
        expect((await linksTo("/calculations/calc_sp_1")).length).toBeGreaterThan(0)
        expect(screen.getByText(/still being read from the archive/)).toBeVisible()
        await waitFor(() => expect(screen.queryByText(/still being read from the archive/)).not.toBeInTheDocument())
    })

    it("says could not be read in the energy cell, not not recorded, when the single-point read fails", async () => {
        server.use(...handlers({ spEnergiesFail: true }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}/sp`)
        render(<App />)
        expect((await linksTo("/calculations/calc_sp_1")).length).toBeGreaterThan(0)
        await waitFor(() => expect(screen.queryByText(/still being read from the archive/)).not.toBeInTheDocument())
        const table = screen.getByRole("table", { name: "Single-point energies" })
        const cells = () => Array.from(table.querySelectorAll("tbody tr td:nth-of-type(2)")).map((cell) => cell.textContent)
        expect(cells()).toContain("could not be read")
        expect(cells()).not.toContain("not recorded")
        expect(screen.getAllByText("The single-point energies could not be read.").length).toBeGreaterThan(0)
    })

    it("renders 'not recorded' for a calculation the successful read leaves out, rather than dropping its row", async () => {
        server.use(...handlers({ omitSp1b: true }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}/sp`)
        render(<App />)
        expect((await linksTo("/calculations/calc_sp_1b")).length).toBeGreaterThan(0)
        await waitFor(() => expect(screen.queryByText(/still being read from the archive/)).not.toBeInTheDocument())
        const table = screen.getByRole("table", { name: "Single-point energies" })
        const cells = Array.from(table.querySelectorAll("tbody tr td:nth-of-type(2)")).map((cell) => cell.textContent)
        expect(cells.filter((text) => text === "not recorded")).toHaveLength(1)
        expect(cells).not.toContain("could not be read")
    })

    it("shows how many optimization calculations each observation has, on the Geometry tab", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        // co_1 has TWO opt calculations (calc_opt_1a, calc_opt_1b); co_2 has one.
        expect(await screen.findByText((_, element) => (
            element?.tagName === "LI" && element.textContent === "Observation 1 — 2 optimization calculations"
        ))).toBeVisible()
        expect(screen.getByText((_, element) => (
            element?.tagName === "LI" && element.textContent === "Observation 2 — 1 optimization calculation"
        ))).toBeVisible()
    })

    it("renders thermo three ways: this conformer, the OTHER named conformer, and no conformer link -- never as an error", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}/thermo`)
        render(<App />)
        expect(await within(await screen.findByRole("tabpanel")).findByText("thm_one")).toBeInTheDocument()
        expect(within(screen.getByRole("tabpanel")).getByText("thm_two")).toBeInTheDocument()
        // thm_three is linked to a DIFFERENT conformer than the one
        // selected -- present (never deleted) but demoted into the
        // collapsed "other conformers" disclosure, so it's in the document
        // without being visible until opened.
        expect(within(screen.getByRole("tabpanel")).getByText("thm_three")).toBeInTheDocument()
        expect(screen.queryByRole("alert")).not.toBeInTheDocument()

        const otherDetails = document.querySelector(".conformer-attribution-other") as HTMLDetailsElement
        expect(otherDetails.open).toBe(false)
        fireEvent.click(within(otherDetails).getByText(/records? from other conformers/))

        const groupHeadings = screen.getAllByRole("heading", { level: 3 })
            .filter((node) => node.className === "conformer-evidence-group-heading")
        expect(groupHeadings.map((node) => node.textContent)).toEqual(["From Conformer Group 1", "From Conformer Group 2", "No conformer link"])

        const fromOne = groupHeadings[0].closest(".conformer-evidence-group") as HTMLElement
        const fromTwo = groupHeadings[1].closest(".conformer-evidence-group") as HTMLElement
        const noLink = groupHeadings[2].closest(".conformer-evidence-group") as HTMLElement
        expect(within(fromOne).getByText("thm_one")).toBeInTheDocument()
        expect(within(fromOne).queryByText("thm_two")).not.toBeInTheDocument()
        expect(within(fromOne).queryByText("thm_three")).not.toBeInTheDocument()
        // thm_three is linked to Conformer Group 2, NOT the selected Conformer Group 1
        // -- it must land under its own named group, never under "No
        // conformer link" (the exact regression this replaced).
        expect(within(fromTwo).getByText("thm_three")).toBeInTheDocument()
        expect(within(fromTwo).queryByText("thm_one")).not.toBeInTheDocument()
        expect(within(fromTwo).queryByText("thm_two")).not.toBeInTheDocument()
        expect(within(noLink).getByText("thm_two")).toBeInTheDocument()
        expect(within(noLink).queryByText("thm_one")).not.toBeInTheDocument()
        expect(within(noLink).queryByText("thm_three")).not.toBeInTheDocument()
    })

    it("gives every id on the page once, and numberAnchor names the row of the Numbers table", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}/thermo`)
        render(<App />)
        await within(await screen.findByRole("tabpanel")).findByText("thm_one")
        // The shape's calculations table is on the page beside the thermo records.
        await waitFor(() => expect(document.querySelector('tr[id^="calc-"]')).not.toBeNull())
        const ids = [...document.querySelectorAll("[id]")].map((node) => node.id)
        expect(ids.filter((id, index) => ids.indexOf(id) !== index)).toEqual([])
        const row = document.getElementById(numberAnchor("thermo", "thm_one"))
        expect(row?.tagName).toBe("TR")
        expect(row?.closest("table")).toHaveClass("record-table")
        expect(row?.closest("tbody")).not.toBeNull()
    })

    // `SpeciesEntryPage.tsx` has exactly ONE `<h2>` in its own file -- a
    // per-file scan would wrongly deny this page a table of contents. Its
    // real sections live in child components (`ConformerSelector`,
    // `ConformerEvidenceLinkage`, `EntryThermoSection`, `ThermoCpChart`),
    // each registering itself at runtime (`SectionHeading`,
    // `components/PageSections.tsx`) -- this is the case a naive,
    // file-scoped implementation fails, using the SAME unmodified thermo
    // fixture the test above already exercises (2 conformers, 3 thermo
    // records), not a fixture rigged to hit a round section count.
    it("shows a table of contents even though the page's own file declares only one <h2>", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}/thermo`)
        render(<App />)
        await within(await screen.findByRole("tabpanel")).findByText("thm_one")

        const toc = await screen.findByRole("navigation", { name: "Sections on this page" })
        // Entries register from effects after the commit that shows them, so wait for all of them.
        await waitFor(() => {
            const labels = within(toc).getAllByRole("link").map((link) => link.textContent)
            expect(labels).toContain("Its 3D shapes")
            expect(labels).toContain("Thermochemistry")
            expect(labels).toContain("Heat capacity vs. temperature")
            expect(labels.length).toBeGreaterThanOrEqual(4)
        })
    })

    it("renders the evidence-completeness rubric as a compact score plus chips for only the FAILED checks, not eight prose lines", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}/thermo`)
        render(<App />)
        await within(await screen.findByRole("tabpanel")).findByText("thm_one")
        // thm_one: score 6/8, two false checks (uncertainty, SCF stability).
        expect(screen.getByText("Evidence completeness (6 / 8)")).toBeVisible()
        expect(screen.getByText("uncertainty")).toBeVisible()
        expect(screen.getByText("SCF stability check")).toBeVisible()
        // The six PASSING checks are not enumerated by default -- they
        // still exist inside the full-checklist disclosure (collapsed), so
        // this checks visibility, not absence from the DOM.
        const sourceCalcsRow = screen.getByText((_, element) => (
            element?.tagName === "LI" && element.textContent === "Present — source calculations"
        ))
        expect(sourceCalcsRow).not.toBeVisible()
        // thm_three: every check true -- reads as fully satisfied, no chips.
        // It's linked to a different conformer than the one selected, so it
        // sits inside the collapsed "other conformers" disclosure -- open
        // it before checking visibility.
        fireEvent.click(screen.getByText(/records? from other conformers/))
        expect(screen.getByText("Every evidence-completeness check is satisfied.")).toBeVisible()
        // The full checklist stays reachable behind its own disclosure.
        expect(screen.getAllByText(/^Full checklist \(/).length).toBeGreaterThan(0)
    })

    it("renders statmech the same three ways, using its real include=conformers link -- sm_1 this conformer, sm_3 the other, sm_2 no link, never swapped", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}/statmech`)
        render(<App />)
        // The flat (ungrouped) list renders immediately while the
        // include=conformers refetch is in flight -- wait for the
        // ATTRIBUTED groups specifically, not just any "sm_1" text.
        await screen.findByRole("heading", { name: "From Conformer Group 1" })
        const groupHeadings = screen.getAllByRole("heading", { level: 3 })
            .filter((node) => node.className === "conformer-evidence-group-heading")
        expect(groupHeadings.map((node) => node.textContent)).toEqual(["From Conformer Group 1", "From Conformer Group 2", "No conformer link"])

        const fromOne = groupHeadings[0].closest(".conformer-evidence-group") as HTMLElement
        const fromTwo = groupHeadings[1].closest(".conformer-evidence-group") as HTMLElement
        const noLink = groupHeadings[2].closest(".conformer-evidence-group") as HTMLElement
        expect(fromOne.querySelector("#statmech-heading-sm_1")).not.toBeNull()
        expect(fromOne.querySelector("#statmech-heading-sm_2")).toBeNull()
        expect(fromOne.querySelector("#statmech-heading-sm_3")).toBeNull()
        expect(fromTwo.querySelector("#statmech-heading-sm_3")).not.toBeNull()
        expect(fromTwo.querySelector("#statmech-heading-sm_1")).toBeNull()
        expect(noLink.querySelector("#statmech-heading-sm_2")).not.toBeNull()
        expect(noLink.querySelector("#statmech-heading-sm_1")).toBeNull()
        expect(noLink.querySelector("#statmech-heading-sm_3")).toBeNull()
    })

    it("shows every statmech record ungrouped, with a status line, when the conformers include fails -- never zero records for a nonzero count", async () => {
        // Probed shape from the review: base list 200s (3 records), the
        // include=conformers refetch 503s. The count line must still say 3
        // records, and all 3 must still render.
        server.use(...handlers({ statmechConformersIncludeFails: true }))
        window.history.replaceState({}, "", `/species-entries/${entryRef}/statmech`)
        render(<App />)
        // The base list resolves independently of (and faster than) the
        // include=conformers refetch -- wait for the ERROR-specific text,
        // not the count line, which would pass even mid-flight.
        expect(await screen.findByText(
            /Showing every record on this page, ungrouped, until the conformer link resolves\./,
        )).toBeVisible()
        expect(screen.getByText((_, element) => element?.textContent === "3 records · review: 3 not reviewed")).toBeVisible()
        for (const ref of ["sm_1", "sm_2", "sm_3"]) expect(document.getElementById(`statmech-heading-${ref}`)).not.toBeNull()
    })
})

// ---------------------------------------------------------------------------
// Clicking a tab must not make "the whole
// page load" -- and only the FIRST tab click after landing on the
// sectionless entry URL, never the ones after. Root cause (App.tsx): the
// sectionless route (`/species-entries/:entryRef`) rendered `<SpeciesEntryPage
// />` directly while the `:section` route rendered the DIFFERENT
// `<SpeciesEntrySectionRoute />` wrapper, so the first tab click -- which
// moves the URL from one route to the other -- forced React Router to
// unmount and remount `SpeciesEntryPage`, throwing away `useSpeciesEntry`'s
// already-loaded state and refiring its three requests from scratch. Every
// later tab click stayed within the `:section` route (same element type on
// both sides already), so it never remounted -- exactly the "first time
// only" shape reported.
//
// Bug #2 compounds this: a burst of needless re-fetches (one per tab click,
// plus one per Back navigation across the route boundary) was enough to trip
// the anonymous-read budget (`rate_limit_anon_read_per_minute`,
// `backend/app/api/config.py`), and a 429 rendered as the generic "Entry
// unavailable" state with no retry (see `scientificTransport.rateLimit.test.ts`
// for the 429-handling fix itself). Fewer redundant requests here is part of
// making that budget hard to hit through ordinary browsing.
// ---------------------------------------------------------------------------
describe("species-entry page: tab clicks and Back are client-side, no re-fetch (bug #1 / #2 regression)", () => {
    function countingHandlers(counts: { species: number; conformers: number }) {
        return [
            http.get("/api/v1/scientific/species/search", ({ request }) => {
                // The "other versions" read asks by `species_ref`; only the entry lookup counts here.
                // The map's one-row probe has no include tokens either.
                if (new URL(request.url).searchParams.has("include")) counts.species += 1
                return HttpResponse.json({ records: [{
                    species_ref: "spc_atp56uqux2ajao7hvckx7gx7ca",
                    canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", formula: "CH3",
                    charge: 0, multiplicity: 2,
                    entries: [{
                        species_entry_ref: entryRef, species_entry_kind: "minimum", electronic_state_kind: "ground",
                        review: { status: "not_reviewed" },
                        availability: { has_thermo: true, has_statmech: true, has_transport: false, has_conformers: true, calculation_count: 10 },
                    }],
                }] })
            }),
            http.get("/api/v1/scientific/conformers/search", ({ request }) => {
                if (new URL(request.url).searchParams.get("limit") !== "1") counts.conformers += 1
                return HttpResponse.json({ records: conformerRecords() })
            }),
            http.get(`/api/v1/scientific/species-entries/${entryRef}/thermo`, () => HttpResponse.json({
                species_entry_ref: entryRef,
                review_summary: { approved: 0, under_review: 0, not_reviewed: 3, deprecated: 0, rejected: 0, total: 3 },
                records: thermoRecords(),
                pagination: { offset: 0, limit: 50, returned: 3, total: 3 },
            })),
            http.get(`/api/v1/scientific/species-entries/${entryRef}/statmech`, () => HttpResponse.json({
                species_entry_ref: entryRef,
                review_summary: { approved: 0, under_review: 0, not_reviewed: 3, deprecated: 0, rejected: 0, total: 3 },
                records: statmechRecords(false),
                pagination: { offset: 0, limit: 50, returned: 3, total: 3 },
            })),
            http.get(`/api/v1/scientific/species-entries/${entryRef}/transport`, () => HttpResponse.json({
                species_entry_ref: entryRef,
                review_summary: { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 },
                records: [], pagination: { offset: 0, limit: 50, returned: 0, total: 0 },
            })),
            http.get("/api/v1/scientific/species-calculations/search", () => HttpResponse.json({ records: [] })),
        ]
    }

    // `findByRole("heading", ...)`, not `findByText`: the picker's own
    // heading text ("Choose a conformer") is ALSO the label the
    // table-of-contents nav renders for that section once it registers
    // (`components/TableOfContents.tsx`) -- a plain text query becomes
    // ambiguous ("multiple elements") the moment both exist, which a test
    // that waits any amount of time before its first query (as these two
    // do, via the request-count assertions and tab clicks below) reliably
    // hits. Scoping to the heading role sidesteps it.
    const findConformerHeading = () => screen.findByRole("heading", { name: "Its 3D shapes" })

    it("does not re-show the full-page loading state or refetch the entry on the first tab click, or on any later one", async () => {
        const user = userEvent.setup()
        const counts = { species: 0, conformers: 0 }
        server.use(...countingHandlers(counts))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await findConformerHeading()
        expect(counts).toEqual({ species: 1, conformers: 1 })

        // The request-count assertions below are necessary but NOT
        // sufficient to catch the remount on their own: `dedupedFetch`
        // (`api/requestCache.ts`) would mask a reintroduced remount by
        // serving the SAME cached response instead of hitting the
        // counting handlers again, letting `counts` stay `{1, 1}` even
        // if `SpeciesEntryPage` were unmounted and remounted. The DOM
        // node identity check below is what actually isolates the
        // App.tsx routing fix: React only creates a NEW `.entry-page`
        // element when the matched Route's element type changes (a
        // remount); switching between two `:section` URLs that already
        // share one element type never does, cache or no cache.
        const entryPageNodeBefore = document.querySelector(".entry-page")
        expect(entryPageNodeBefore).not.toBeNull()

        // The FIRST click: sectionless URL -> `:section` URL. This is the one
        // that would remount the page.
        await user.click(screen.getByRole("tab", { name: "Single-point energy" }))
        expect((await linksTo("/calculations/calc_sp_1")).length).toBeGreaterThan(0)
        expect(screen.queryByRole("heading", { name: "Loading species entry" })).not.toBeInTheDocument()
        expect(counts).toEqual({ species: 1, conformers: 1 })
        expect(document.querySelector(".entry-page")).toBe(entryPageNodeBefore)

        // A LATER click: `:section` URL -> a different `:section` URL. This
        // already worked before the fix -- kept here so a regression that
        // reintroduces the asymmetry in the other direction is caught too.
        await user.click(screen.getByRole("tab", { name: "Thermochemistry" }))
        expect(await within(await screen.findByRole("tabpanel")).findByText("thm_one")).toBeInTheDocument()
        expect(screen.queryByRole("heading", { name: "Loading species entry" })).not.toBeInTheDocument()
        expect(counts).toEqual({ species: 1, conformers: 1 })
        expect(document.querySelector(".entry-page")).toBe(entryPageNodeBefore)
    })

    it("does not refetch the entry when Back returns across the route boundary (sectioned -> sectionless)", async () => {
        const user = userEvent.setup()
        const counts = { species: 0, conformers: 0 }
        server.use(...countingHandlers(counts))
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await findConformerHeading()
        expect(counts).toEqual({ species: 1, conformers: 1 })

        await user.click(screen.getByRole("tab", { name: "Single-point energy" }))
        await linksTo("/calculations/calc_sp_1")
        expect(counts).toEqual({ species: 1, conformers: 1 })
        // See the node-identity comment in the test above: this is what
        // actually isolates the routing fix from the caching fix.
        const entryPageNodeBeforeBack = document.querySelector(".entry-page")
        expect(entryPageNodeBeforeBack).not.toBeNull()

        // Back: `:section` URL -> the sectionless URL that pushed it.
        window.history.back()
        await waitFor(() => expect(window.location.pathname).toBe(`/species-entries/${entryRef}`))
        await findConformerHeading()
        expect(screen.queryByRole("heading", { name: "Loading species entry" })).not.toBeInTheDocument()
        expect(counts).toEqual({ species: 1, conformers: 1 })
        expect(document.querySelector(".entry-page")).toBe(entryPageNodeBeforeBack)
    })

    // Isolates `api/requestCache.ts` specifically, independent of the
    // App.tsx routing fix above. `TabPanelBody` (`SpeciesEntryPage.tsx`)
    // renders a DIFFERENT component per section, so `EntryThermoSection`
    // itself genuinely unmounts when you switch away from Thermochemistry
    // and remounts when you switch back -- no route-element mismatch
    // needed to trigger it, and the App.tsx fix alone does nothing for
    // this case. Without `dedupedFetch`, `useEntryThermo`'s own request
    // (`GET .../thermo`) would refire on every revisit.
    it("caches a per-section list request (thermo) across leaving and revisiting its own tab", async () => {
        const user = userEvent.setup()
        let thermoRequests = 0
        server.use(
            http.get("/api/v1/scientific/species/search", () => HttpResponse.json({ records: [{
                species_ref: "spc_atp56uqux2ajao7hvckx7gx7ca",
                canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", formula: "CH3",
                charge: 0, multiplicity: 2,
                entries: [{
                    species_entry_ref: entryRef, species_entry_kind: "minimum", electronic_state_kind: "ground",
                    review: { status: "not_reviewed" },
                    availability: { has_thermo: true, has_statmech: true, has_transport: false, has_conformers: true, calculation_count: 10 },
                }],
            }] })),
            http.get("/api/v1/scientific/conformers/search", () => HttpResponse.json({ records: conformerRecords() })),
            http.get(`/api/v1/scientific/species-entries/${entryRef}/thermo`, ({ request }) => {
                // The numbers table reads the list without include tokens; only the tab's own read counts.
                if (new URL(request.url).searchParams.has("include")) thermoRequests += 1
                return HttpResponse.json({
                    species_entry_ref: entryRef,
                    review_summary: { approved: 0, under_review: 0, not_reviewed: 3, deprecated: 0, rejected: 0, total: 3 },
                    records: thermoRecords(),
                    pagination: { offset: 0, limit: 50, returned: 3, total: 3 },
                })
            }),
            http.get(`/api/v1/scientific/species-entries/${entryRef}/statmech`, () => HttpResponse.json({
                species_entry_ref: entryRef,
                review_summary: { approved: 0, under_review: 0, not_reviewed: 3, deprecated: 0, rejected: 0, total: 3 },
                records: statmechRecords(false),
                pagination: { offset: 0, limit: 50, returned: 3, total: 3 },
            })),
            http.get("/api/v1/scientific/species-calculations/search", () => HttpResponse.json({ records: [] })),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await findConformerHeading()

        await user.click(screen.getByRole("tab", { name: "Thermochemistry" }))
        await within(await screen.findByRole("tabpanel")).findByText("thm_one")
        expect(thermoRequests).toBe(1)

        // Leave the tab -- `EntryThermoSection` unmounts (`TabPanelBody`
        // renders a different component for "statmech").
        await user.click(screen.getByRole("tab", { name: "Statistical mechanics" }))
        await screen.findByRole("heading", { name: "From Conformer Group 1" })
        expect(within(screen.getByRole("tabpanel")).queryByText("thm_one")).not.toBeInTheDocument()

        // Revisit Thermochemistry -- `EntryThermoSection` remounts. Without
        // the cache, this is a second `GET .../thermo`.
        await user.click(screen.getByRole("tab", { name: "Thermochemistry" }))
        expect(await within(await screen.findByRole("tabpanel")).findByText("thm_one")).toBeInTheDocument()
        expect(thermoRequests).toBe(1)
    })
})

// ---------------------------------------------------------------------------
// Paging. An entry with more conformer basins than one page holds shows
// a sign that the list was cut.
// ---------------------------------------------------------------------------

function manyConformers(total: number) {
    const [template] = conformerRecords()
    return Array.from({ length: total }, (_, index) => ({
        ...template,
        conformer_group: { conformer_group_ref: `cg_many_${index + 1}`, label: `conformer_${index + 1}` },
        observations: [],
    }))
}

function pagedConformerHandler(total: number, seen: string[] = []) {
    return http.get("/api/v1/scientific/conformers/search", ({ request }) => {
        const params = new URL(request.url).searchParams
        const offset = Number(params.get("offset") ?? 0)
        const limit = Number(params.get("limit") ?? 50)
        seen.push(`${offset}:${limit}`)
        const wantedRef = params.get("conformer_group_ref")
        const everyone = manyConformers(total)
        const records = wantedRef
            ? everyone.filter((record) => record.conformer_group.conformer_group_ref === wantedRef)
            : everyone.slice(offset, offset + limit)
        return HttpResponse.json({
            request: {
                filter: {},
                sort: { kind: "display_order", keys: [{ key: "review_rank", direction: "asc", meaning: "review status: approved first; others after" }] },
                hidden_by_default: { counts: { rejected: 3 }, include_with: { rejected: "include_rejected=true" }, counted: "records" },
            },
            records,
            pagination: { offset, limit, returned: records.length, total: wantedRef ? records.length : total },
        })
    })
}

describe("species-entry page: paging the conformer basins", () => {
    it("says the list is longer than a page, and the count it states is the archive's total, not the page's", async () => {
        const seen: string[] = []
        server.use(pagedConformerHandler(120, seen), ...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        expect(await screen.findByText("Showing 1–50 of 120 shapes.")).toBeVisible()
        expect(document.querySelectorAll(".conformer-card")).toHaveLength(50)
        expect(screen.getByText(/120 shapes\. Choose one\./)).toBeVisible()
        // What the server said about the list is passed on, not dropped.
        expect(screen.getByText("Not listed by default: 3 rejected shapes.")).toBeVisible()
        expect(screen.getByText(/^Approved first\./)).toBeVisible()
        // One note states both orders; the pager adds no second one.
        const section = document.querySelector(".conformer-picker")!
        expect(section.querySelectorAll(".order-note, .list-pager-order")).toHaveLength(1)
        expect(section.textContent).not.toMatch(/Display order:/)
        expect(section.textContent).not.toMatch(/basin/i)
        expect(seen[0]).toBe("0:50")
    })

    it("Next shows the following 50 basins, fetched by offset, and the first page's basins are gone", async () => {
        const user = userEvent.setup()
        const seen: string[] = []
        server.use(pagedConformerHandler(120, seen), ...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByText("Showing 1–50 of 120 shapes.")
        expect(cardLabels()).not.toContain("Conformer Group 51")
        await user.click(screen.getByRole("button", { name: "Next" }))
        expect(await screen.findByText("Showing 51–100 of 120 shapes.")).toBeVisible()
        expect(seen).toContain("50:50")
        await waitFor(() => expect(cardLabels()).toContain("Conformer Group 51"))
        expect(cardLabels()).not.toContain("Conformer Group 1")
        await user.click(screen.getByRole("button", { name: "Next" }))
        expect(await screen.findByText("Showing 101–120 of 120 shapes.")).toBeVisible()
        expect(screen.getByRole("button", { name: "Next" })).toBeDisabled()
    })

    it("a list that fits one page shows no paging buttons", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        expect(screen.queryByRole("button", { name: "Next" })).not.toBeInTheDocument()
    })
})

describe("species-entry page: what the conformer picker says about its own order and default", () => {
    it("states that the card order is a display order and not a preference", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        expect(screen.getByText(/cards by conformer number\./i)).toBeVisible()
        expect(screen.getAllByText(/This order is not a recommendation\./).length).toBeGreaterThan(0)
    })

    it("says a selection the page made by itself is only the first listed, not a preference", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        expect(await screen.findByText(/Conformer Group 1 is selected only because it is listed first/)).toBeVisible()
    })

    it("drops that statement once the reader chooses a basin, even the same one", async () => {
        const user = userEvent.setup()
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByText(/is selected only because it is listed first/)
        await user.click(screen.getByRole("button", { name: /Conformer Group 2/ }))
        await waitFor(() => expect(screen.queryByText(/is selected only because it is listed first/)).not.toBeInTheDocument())
    })

    it("makes no such statement for a basin the link named", async () => {
        server.use(...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}?conformer=${groupTwoRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        await waitFor(() => expect(screen.getByRole("button", { name: /Conformer Group 2/ })).toHaveAttribute("aria-pressed", "true"))
        expect(screen.queryByText(/is selected only because it is listed first/)).not.toBeInTheDocument()
    })
})

describe("species-entry page: the selected conformer does not depend on the page of the list", () => {
    it("paging leaves ?conformer= alone and the default note true", async () => {
        const user = userEvent.setup()
        server.use(pagedConformerHandler(120), ...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByText("Showing 1\u201350 of 120 shapes.")
        await waitFor(() => expect(new URLSearchParams(window.location.search).get("conformer")).toBe("cg_many_1"))
        expect(new URLSearchParams(window.location.search).get("selection")).toBe("default")
        await user.click(screen.getByRole("button", { name: "Next" }))
        await screen.findByText("Showing 51\u2013100 of 120 shapes.")
        expect(new URLSearchParams(window.location.search).get("conformer")).toBe("cg_many_1")
        expect(screen.getByText(/Conformer Group 1 is selected only because it is listed first/)).toBeVisible()
        expect(screen.getByText(/Conformer Group 1 is selected; it is on another page of this list/)).toBeVisible()
    })

    it("a link to a basin on a later page opens that basin, by its own ref, and keeps the link as written", async () => {
        const seen: string[] = []
        server.use(
            http.get("/api/v1/scientific/conformers/search", ({ request }) => {
                seen.push(new URL(request.url).searchParams.get("conformer_group_ref") ?? "")
                return undefined
            }),
            pagedConformerHandler(120),
            ...handlers(),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}?conformer=cg_many_80`)
        render(<App />)
        expect(await screen.findByText(/Conformer Group 80 is selected; it is on another page of this list/)).toBeVisible()
        expect(seen).toContain("cg_many_80")
        expect(new URLSearchParams(window.location.search).get("conformer")).toBe("cg_many_80")
        expect(new URLSearchParams(window.location.search).get("selection")).toBeNull()
        expect(screen.queryByText(/is selected only because it is listed first/)).not.toBeInTheDocument()
        expect(await screen.findByRole("heading", { name: /Evidence for Conformer Group 80/ })).toBeVisible()
    })

    it("after a reload the note still says the page made the pick", async () => {
        server.use(pagedConformerHandler(120), ...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}?conformer=cg_many_1&selection=default`)
        render(<App />)
        expect(await screen.findByText(/Conformer Group 1 is selected only because it is listed first/)).toBeVisible()
    })

    it("a ref that names no basin of this entry falls back to the default pick and says so", async () => {
        server.use(pagedConformerHandler(120), ...handlers())
        window.history.replaceState({}, "", `/species-entries/${entryRef}?conformer=cg_nope`)
        render(<App />)
        expect(await screen.findByText(/Conformer Group 1 is selected only because it is listed first/)).toBeVisible()
        await waitFor(() => expect(new URLSearchParams(window.location.search).get("conformer")).toBe("cg_many_1"))
    })

    it("a basin on a page the reader has not opened still has its label in thermo, not its raw ref", async () => {
        const [record] = thermoRecords()
        server.use(
            http.get(`/api/v1/scientific/species-entries/${entryRef}/thermo`, () => HttpResponse.json({
                species_entry_ref: entryRef,
                review_summary: { approved: 0, under_review: 0, not_reviewed: 1, deprecated: 0, rejected: 0, total: 1 },
                records: [{ ...record, provenance: { ...record.provenance, conformer_group_ref: "cg_many_100" } }],
                pagination: { offset: 0, limit: 50, returned: 1, total: 1 },
            })),
            pagedConformerHandler(120),
            ...handlers(),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}/thermo`)
        render(<App />)
        expect(await screen.findByRole("heading", { name: "From Conformer Group 100" })).toBeInTheDocument()
        expect(screen.queryByRole("heading", { name: "From cg_many_100" })).not.toBeInTheDocument()
    })
})

// ---------------------------------------------------------------------------
// The 3D shapes: cards, relative energies, "Used by", the stage and the calculations of the selected shape.
// ---------------------------------------------------------------------------

async function openEntry(options: HandlerOptions = {}, search = "") {
    server.use(...handlers(options))
    window.history.replaceState({}, "", `/species-entries/${entryRef}${search}`)
    render(<App />)
    await screen.findByRole("heading", { name: "Its 3D shapes" })
    await waitFor(() => expect(cardLabels()).toHaveLength(options.singleConformer ? 1 : 2))
}

describe("species-entry page: relative energies on the shape cards", () => {
    it("fills in the only level, says the first card is the reference only because it is listed first, and shows a signed value that links to its calculation", async () => {
        await openEntry()
        expect(await within(cardFor("Conformer Group 2")).findByText("+12.35")).toBeVisible()
        const sourceLink = within(cardFor("Conformer Group 2")).getByRole("link", { name: "Calculation" })
        expect(sourceLink).toHaveAttribute("href", "/calculations/calc_sp_3")
        expect(sourceLink.textContent).not.toContain("calc_sp_3")
        expect(within(cardFor("Conformer Group 1")).getByText(/the reference shape/)).toBeVisible()
        expect(screen.getByText(/Only level with energies\./)).toBeVisible()
        expect(screen.getByText(/Conformer Group 1 is the reference only because it is listed first/)).toBeVisible()
        expect(relativeEnergyBodies).toEqual([{
            reference_conformer_ref: groupOneRef, energy_kind: "electronic_energy",
            level: { level_of_theory_ref: "lot_a" }, certificate: "local_minimum_any_surface",
        }])
        // A table twin lists every card's energy.
        const table = screen.getByRole("table", { name: /Energy of each shape on this page relative to Conformer Group 1/ })
        expect(within(table).getAllByRole("row")).toHaveLength(3)
    })

    it("asks for no energies until the reader picks one of several levels, and then asks for that level alone", async () => {
        const user = userEvent.setup()
        await openEntry({ twoLevels: true })
        // The picker appears only once both energy reads have settled, so the zero below is measured after that.
        const picker = await screen.findByRole("combobox", { name: "Level of theory" })
        expect(picker).toHaveValue("")
        expect(relativeEnergyBodies).toHaveLength(0)
        expect(within(cardFor("Conformer Group 2")).getByText("Not shown until you choose a level.")).toBeVisible()
        await user.selectOptions(picker, "lot_b")
        await waitFor(() => expect(relativeEnergyBodies).toHaveLength(1))
        expect(relativeEnergyBodies[0]).toMatchObject({ level: { level_of_theory_ref: "lot_b" } })
        await user.selectOptions(picker, "lot_a")
        await waitFor(() => expect(relativeEnergyBodies).toHaveLength(2))
        expect(relativeEnergyBodies[1]).toMatchObject({ level: { level_of_theory_ref: "lot_a" } })
    })

    it("sends the reference the reader names instead of the default", async () => {
        const user = userEvent.setup()
        await openEntry()
        await waitFor(() => expect(relativeEnergyBodies).toHaveLength(1))
        await user.selectOptions(screen.getByRole("combobox", { name: "Reference shape" }), groupTwoRef)
        await waitFor(() => expect(relativeEnergyBodies).toHaveLength(2))
        expect(relativeEnergyBodies[1]).toMatchObject({ reference_conformer_ref: groupTwoRef })
        expect(screen.queryByText(/is the reference only because it is the first card listed/)).not.toBeInTheDocument()
    })

    it("says there is no value at this level when the archive has none, never a zero", async () => {
        await openEntry({ energyAnswer: "absent" })
        expect(await within(cardFor("Conformer Group 2")).findByText(/No value at this level/)).toBeVisible()
        expect(within(cardFor("Conformer Group 2")).queryByText(/^0/)).not.toBeInTheDocument()
    })

    it("shows no number when the shape and the reference were computed with different programs, and says which", async () => {
        await openEntry({ twoPrograms: true })
        const card = cardFor("Conformer Group 2")
        expect(await within(card).findByText("Computed with ORCA 6.0; the reference with Gaussian 16. Energies from different programs are not compared.")).toBeVisible()
        expect(within(card).queryByText("+12.35")).not.toBeInTheDocument()
        expect(within(cardFor("Conformer Group 1")).getByText(/the reference shape, Gaussian 16/)).toBeVisible()
    })

    it("writes the program beside each value and in the table caption", async () => {
        await openEntry()
        await waitFor(() => expect(cardFor("Conformer Group 2")).toHaveTextContent(/\+12\.35 kJ\/mol with Gaussian 16, from Calculation/))
        expect(screen.getByRole("table", { name: /relative to Conformer Group 1 at b3lyp\/def2tzvp with Gaussian 16/ })).toBeVisible()
    })

    it("numbers the calculations a value comes from when there are several, and names a single one plainly", async () => {
        await openEntry({ energyAnswer: "two_calculations" })
        const card = cardFor("Conformer Group 2")
        await waitFor(() => expect(card).toHaveTextContent(/from Calculation 1, Calculation 2/))
        expect(within(card).getByRole("link", { name: "Calculation 2" })).toHaveAttribute("href", "/calculations/calc_sp_1b")
        expect(within(cardFor("Conformer Group 1")).queryByRole("link", { name: /Calculation \d/ })).not.toBeInTheDocument()
    })

    it("words more than one recipe as not compared, never as a disagreement", async () => {
        await openEntry({ energyAnswer: "multiple_recipes" })
        expect(await within(cardFor("Conformer Group 2")).findByText("More than one recipe at this level; not compared.")).toBeVisible()
        expect(within(cardFor("Conformer Group 2")).queryByText(/Records disagree/)).not.toBeInTheDocument()
    })

    it("words a present value with no reference value as having a value but no difference", async () => {
        await openEntry({ energyAnswer: "reference_unavailable" })
        expect(await within(cardFor("Conformer Group 2")).findByText("Has a value at this level; the reference has none, so no difference is shown.")).toBeVisible()
    })

    it("says the records disagree, with the stored values, and picks neither", async () => {
        await openEntry({ energyAnswer: "disagree" })
        const card = cardFor("Conformer Group 2")
        expect(await within(card).findByText(/Records disagree\./)).toBeVisible()
        expect(card).toHaveTextContent(/Stored values: \u221276\.100000 hartree \(determination 1\), \u221276\.200000 hartree \(determination 2\)\./)
        // The determinations have no page of their own, so they are numbered words, not links, and no ref is printed.
        expect(within(card).queryByRole("link", { name: /determination/ })).not.toBeInTheDocument()
        expect(card.textContent).not.toMatch(/\bd1\b|\bd2\b/)
    })

    it("explains an unavailable reference instead of showing differences", async () => {
        await openEntry({ energyAnswer: "reference_unavailable" })
        expect(await screen.findByText(/The reference shape has no energy at this level/)).toBeVisible()
        expect(within(cardFor("Conformer Group 1")).getByText("No value at this level.")).toBeVisible()
    })
})

describe("species-entry page: which records use each shape", () => {
    it("states the ensemble thermo once above the cards, and lists thermo and rate records on the shapes that name them", async () => {
        await openEntry()
        expect(await screen.findByText(/Describes all shapes together:/)).toBeVisible()
        const ensemble = document.querySelector(`a[href="/species-entries/${entryRef}/thermo?conformer=${groupOneRef}#thermo-heading-thm_ensemble"]`) as HTMLElement
        expect(ensemble).toHaveAccessibleName("Thermo record")
        expect(ensemble.textContent).toBe("Thermo record")
        const one = within(cardFor("Conformer Group 1"))
        expect(await one.findByRole("link", { name: "Thermo record" })).toHaveAttribute("href", expect.stringContaining("/thermo?conformer=cg_one#thermo-heading-thm_one"))
        const two = within(cardFor("Conformer Group 2"))
        expect(await two.findByRole("link", { name: "Record" })).toHaveAttribute("href", "/reaction-entries/rxe_one#kinetics-kin_one")
        expect(two.getByText(/This shape was merged into/)).toBeVisible()
        expect(screen.getByText("Not listed by default: 2 rejected records.")).toBeVisible()
    })

    it("keeps the cards when the usage read fails", async () => {
        await openEntry({ usageFails: true })
        expect(await screen.findByText("Which records use each shape could not be read.")).toBeVisible()
        expect(cardLabels()).toHaveLength(2)
    })
})

describe("species-entry page: calculations of the selected shape", () => {
    const shapeSection = () => screen.getByRole("heading", { name: "Calculations of this shape" }).closest("section") as HTMLElement

    it("lists the calculations of the shape and every energy on it in one table, and states a spread only within one level and program", async () => {
        await openEntry({}, "?shape.group=level")
        const table = await screen.findByRole("region", { name: "Calculations on this geometry" })
        expect(screen.getAllByRole("region", { name: /Calculations on this geometry|Calculations that found|Energies on this|Spread of energies/ })).toHaveLength(1)
        expect(table.querySelectorAll('a[href="/calculations/calc_opt_1a"]:not(.value-link)')).toHaveLength(1)
        expect(table.querySelectorAll('a[href="/calculations/calc_opt_2"]').length).toBeGreaterThan(0)
        // Five distinct values on this shape: the first deposit's two single points and two optimisations, and the second deposit's optimisation.
        await waitFor(() => expect(within(table).getAllByRole("link", { name: /^[\u2212-]7\d\.\d+$/ })).toHaveLength(5))
        const valueOf = (ref: string) => table.querySelector(`a.value-link[href="/calculations/${ref}"]`)
        expect(["calc_opt_1a", "calc_opt_1b", "calc_sp_1", "calc_sp_1b"].map(valueOf).filter(Boolean)).toHaveLength(4)
        const optimisationRows = [...table.querySelectorAll("tbody tr")].filter((row) => row.querySelector("th[scope='row']")?.textContent?.startsWith("Optimisation") && row.querySelector("a.value-link"))
        expect(optimisationRows).toHaveLength(3)
        const headers = [...table.querySelectorAll("th[scope='rowgroup']")].map((cell) => cell.textContent ?? "")
        // The optimisations share a level, program and tool, so their spread is stated in that group's header.
        expect(headers.filter((text) => /spread of final energies of the optimisation.*: 393\.\d{2} kJ\/mol across 3/.test(text))).toHaveLength(1)
        expect(headers[0]).toMatch(/b3lyp\/def2tzvp · Gaussian 16/)
        // The two single points ran under different workflow tools, so they sit in different groups and are not compared.
        expect(headers.some((text) => /· ARC 1\.1\.0/.test(text))).toBe(true)
        expect(headers.join(" ")).not.toMatch(/spread of single-point/)
        expect(within(shapeSection()).getAllByText(/This order is not a recommendation/).length).toBeGreaterThan(0)
        expect(table.textContent ?? "").not.toMatch(/Calculations? \d/)
        const open = within(table).getAllByRole("link", { name: /^View calculation/ })
        expect(open.length).toBeGreaterThan(0)
        expect(new Set(open.map((link) => link.getAttribute("aria-label"))).size).toBe(open.length)
        expect(table.querySelector('a[href="/calculations/calc_opt_1a"]:not(.value-link)')).toHaveTextContent(/^View$/)
    })

    it("states no spread between energies at different levels", async () => {
        await openEntry({ twoLevels: true })
        const table = await screen.findByRole("region", { name: "Calculations on this geometry" })
        await waitFor(() => expect(within(table).getAllByRole("link", { name: /^[\u2212-]76\.\d+$/ })).toHaveLength(2))
        expect(table.textContent ?? "").not.toMatch(/spread of single-point/)
    })

    it("narrows the table to a kind from the filter bar and writes it to the address, keeping the other parameters", async () => {
        const user = userEvent.setup()
        await openEntry()
        const table = await screen.findByRole("region", { name: "Calculations on this geometry" })
        await waitFor(() => expect(within(table).getAllByRole("link", { name: /^[\u2212-]7\d\.\d+$/ })).toHaveLength(5))
        const before = new URLSearchParams(window.location.search)
        const toolbar = shapeSection().querySelector(".record-table-toolbar") as HTMLElement
        await user.click(within(toolbar).getByRole("button", { name: "Kind" }))
        await user.click(within(shapeSection()).getByRole("checkbox", { name: /Single-point energy/ }))
        const after = new URLSearchParams(window.location.search)
        expect(after.getAll("shape.kind")).toEqual(["sp"])
        for (const [name, value] of before) expect(after.get(name)).toBe(value)
        await waitFor(() => expect([...table.querySelectorAll("th[scope='row']")].every((cell) => /^Single-point/.test(cell.textContent ?? ""))).toBe(true))
        expect(within(table).getAllByRole("link", { name: /^[\u2212-]7\d\.\d+$/ })).toHaveLength(2)
        await user.click(within(shapeSection()).getByRole("button", { name: "Clear all" }))
        expect(window.location.search).not.toContain("shape.")
        await waitFor(() => expect(within(table).getAllByRole("link", { name: /^[\u2212-]7\d\.\d+$/ })).toHaveLength(5))
    })

    it("keeps a filter the selected shape has no value for when another shape is chosen, and says no calculation matches", async () => {
        const user = userEvent.setup()
        await openEntry({}, "?shape.level=lot_b")
        const table = await screen.findByRole("region", { name: "Calculations on this geometry" })
        expect(await within(table).findByText("No calculation matches these filters.")).toBeVisible()
        expect(within(shapeSection()).getByRole("button", { name: "Remove filter Level of theory: a level not on this shape" })).toBeVisible()
        const second = within(cardFor("Conformer Group 2")).getByRole("button", { name: /Conformer Group 2/ })
        await user.click(second)
        await waitFor(() => expect(second).toHaveAttribute("aria-pressed", "true"))
        expect(within(table).getByText("No calculation matches these filters.")).toBeVisible()
        expect(new URLSearchParams(window.location.search).getAll("shape.level")).toEqual(["lot_b"])
    })
})

describe("species-entry page: the stage and the keyboard", () => {
    it("draws one picture per shape card, none elsewhere, and links each card to its 3D view", async () => {
        await openEntry()
        await waitFor(() => expect(document.querySelectorAll("svg.mol-poster")).toHaveLength(2))
        expect(document.querySelectorAll(".conformer-card svg.mol-poster")).toHaveLength(2)
        expect(screen.queryByRole("button", { name: "Show in 3D" })).toBeNull()
        expect(screen.queryByRole("heading", { name: /in 3D$/ })).toBeNull()
        const links = screen.getAllByRole("link", { name: /^Open in 3D of Conformer Group [12]$/ })
        expect(links.map((link) => link.getAttribute("href"))).toEqual([`/conformer-groups/${groupOneRef}`, `/conformer-groups/${groupTwoRef}`])
    })

    it("selects a card with Enter and updates the calculations and the evidence", async () => {
        const user = userEvent.setup()
        await openEntry()
        const second = within(cardFor("Conformer Group 2")).getByRole("button", { name: /Conformer Group 2/ })
        second.focus()
        await user.keyboard("{Enter}")
        await waitFor(() => expect(second).toHaveAttribute("aria-pressed", "true"))
        expect(await screen.findByRole("heading", { name: "Evidence for Conformer Group 2" })).toBeVisible()
        const region = await screen.findByRole("region", { name: "Calculations on this geometry" })
        expect(region.querySelector('a[href="/calculations/calc_opt_3"]')).toBeVisible()
    })

    it("moves between the evidence tabs with the arrow keys", async () => {
        const user = userEvent.setup()
        await openEntry()
        const tablist = screen.getByRole("tablist", { name: "Conformer evidence" })
        within(tablist).getByRole("tab", { name: "Geometry" }).focus()
        await user.keyboard("{ArrowRight}")
        expect(document.activeElement).toBe(within(tablist).getByRole("tab", { name: "Single-point energy" }))
        await user.keyboard("{End}")
        expect(document.activeElement).toBe(within(tablist).getByRole("tab", { name: /^Transport/ }))
    })

    it("has no picture, and says so, for a shape with no stored geometry", async () => {
        server.use(
            http.get("/api/v1/scientific/conformers/search", () => HttpResponse.json({
                records: [{ ...baseConformerRecords()[1], geometries: [] }],
            })),
            ...handlers(),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        expect((await screen.findAllByText("No picture")).length).toBeGreaterThan(0)
        expect(screen.queryByRole("button", { name: "Show in 3D" })).not.toBeInTheDocument()
    })
})

describe("species-entry page: depositor text and request counts", () => {
    it("shows a depositor-written label only inside a depositor note", async () => {
        await openEntry({ typedLabel: "DEPOSITOR_SENTINEL_label_1" })
        expect(document.querySelectorAll(".depositor-note")).toHaveLength(1)
        expectDepositorTextOnlyInNotes()
    })

    it("reads usage once and geometries once per distinct geometry however many cards there are", async () => {
        const seen = { usage: 0, geometry: new Set<string>(), energies: 0 }
        server.use(
            http.get(`/api/v1/scientific/species-entries/${entryRef}/conformer-usage`, () => { seen.usage += 1; return undefined }),
            http.get("/api/v1/scientific/geometries/:ref", ({ params }) => { seen.geometry.add(String(params.ref)); return undefined }),
            http.post(`/api/v1/scientific/species-entries/${entryRef}/conformers/relative-energies`, () => { seen.energies += 1; return undefined }),
            pagedConformerHandler(50),
            ...handlers(),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByText(/50 shapes\. Choose one\./)
        await waitFor(() => expect(cardLabels()).toHaveLength(50))
        await waitFor(() => expect(seen.geometry.size).toBeGreaterThan(0))
        expect(seen.usage).toBe(1)
        expect(seen.geometry.size).toBeLessThanOrEqual(3)
        expect(seen.energies).toBeLessThanOrEqual(1)
    })
})

describe("species-entry page: failed energy reads, pictures and announcements", () => {
    it("says the single-point energies could not be read, instead of showing them as not recorded", async () => {
        await openEntry({ spEnergiesFail: true })
        const region = await screen.findByRole("region", { name: "Calculations on this geometry" })
        await waitFor(() => expect(screen.getAllByText("The single-point energies could not be read.").length).toBeGreaterThan(0))
        await waitFor(() => {
            expect(within(region).queryAllByText("Energy not recorded")).toHaveLength(0)
            expect(within(region).getAllByText("Could not be read").length).toBeGreaterThan(0)
        })
    })

    it("says the optimisation energies could not be read", async () => {
        await openEntry({ optFails: true })
        expect(await screen.findByText("The final energies of the optimisations could not be read.")).toBeVisible()
    })

    it("keeps a pre-filled level once both energy reads settle, rather than choosing before then", async () => {
        await openEntry()
        expect(await screen.findByRole("combobox", { name: "Level of theory" })).toHaveValue("lot_a")
    })

    it("waits for the energy reads before offering levels, so a level that only the slow read adds is not missed", async () => {
        await openEntry({ optSecondLevel: true })
        expect(screen.getByText("Reading the energies on this entry.")).toBeVisible()
        expect(relativeEnergyBodies).toHaveLength(0)
        const picker = await screen.findByRole("combobox", { name: "Level of theory" })
        expect(picker).toHaveValue("")
        expect(within(picker).getByRole("option", { name: "Choose a level" })).toBeInTheDocument()
        expect(within(picker).getAllByRole("option")).toHaveLength(3)
        expect(relativeEnergyBodies).toHaveLength(0)
    })

    it("announces a selection politely", async () => {
        const user = userEvent.setup()
        await openEntry()
        await user.click(within(cardFor("Conformer Group 2")).getByRole("button", { name: /Conformer Group 2/ }))
        await waitFor(() => expect(document.querySelector('[aria-live="polite"]')).toHaveTextContent("Conformer Group 2 selected; its picture and calculations are below."))
    })
})

describe("species-entry page: writing the default selection to the address", () => {
    it("loads once, keeps the same page, and never goes back to a loading screen", async () => {
        const counts = { entry: 0, conformers: 0 }
        server.use(
            http.get("/api/v1/scientific/species/search", ({ request }) => {
                if (new URL(request.url).searchParams.has("include")) counts.entry += 1
                return undefined
            }),
            http.get("/api/v1/scientific/conformers/search", ({ request }) => {
                if (new URL(request.url).searchParams.get("limit") !== "1") counts.conformers += 1
                return undefined
            }),
            ...handlers(),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        const loadingTexts = /Loading archive|Loading species entry/
        let loadingAgain = false
        // The nodes of the first loaded page, taken the moment it is drawn and before any address rewrite runs.
        let h1: HTMLElement | null = null
        let section: HTMLElement | null = null
        let loaded = false
        const watch = new MutationObserver(() => {
            if (!loaded) {
                section = screen.queryByRole("heading", { name: "Its 3D shapes" })
                if (section) {
                    loaded = true
                    h1 = screen.getByRole("heading", { level: 1 })
                }
            } else if (screen.queryByText(loadingTexts)) loadingAgain = true
        })
        watch.observe(document.body, { childList: true, subtree: true })
        render(<App />)
        await waitFor(() => expect(loaded).toBe(true))
        await waitFor(() => expect(window.location.search).toContain("selection=default"))
        await new Promise((resolve) => setTimeout(resolve, 300))
        watch.disconnect()
        expect(loadingAgain).toBe(false)
        expect(screen.queryByText(loadingTexts)).not.toBeInTheDocument()
        expect(screen.getByRole("heading", { level: 1 })).toBe(h1)
        expect(screen.getByRole("heading", { name: "Its 3D shapes" })).toBe(section)
        expect(counts).toEqual({ entry: 1, conformers: 1 })
    })
})

describe("species-entry page: pictures read geometries only when asked or near", () => {
    function manyWithOwnGeometries(total: number) {
        return Array.from({ length: total }, (_, index) => {
            const [template] = conformerRecords()
            return {
                ...template,
                conformer_group: { conformer_group_ref: `cg_pic_${index + 1}`, label: `conformer_${index + 1}` },
                observations: [],
                geometries: [{ calculation_ref: "calc_opt_1a", geometry: { geometry_ref: `geom_pic_${index + 1}`, natoms: 2, role: "final" } }],
            }
        })
    }

    const observers: Array<{ callback: IntersectionObserverCallback; target: Element }> = []
    // Once the viewport "shows everything", an element observed afterwards intersects at once, as in a browser.
    let everythingVisible = false
    const report = (callback: IntersectionObserverCallback, target: Element) =>
        callback([{ isIntersecting: true, target } as IntersectionObserverEntry], {} as IntersectionObserver)

    beforeEach(() => {
        observers.length = 0
        everythingVisible = false
        vi.stubGlobal("IntersectionObserver", class {
            private callback: IntersectionObserverCallback
            constructor(callback: IntersectionObserverCallback) { this.callback = callback }
            observe(target: Element) {
                observers.push({ callback: this.callback, target })
                if (everythingVisible) report(this.callback, target)
            }
            disconnect() {}
            unobserve() {}
        })
    })
    afterEach(() => { vi.unstubAllGlobals() })

    function intersectAll() {
        everythingVisible = true
        for (const { callback, target } of observers) report(callback, target)
    }

    it("reads no card's geometry before the card is near the viewport, then reads at most twelve, and a card past them waits to be asked", async () => {
        const user = userEvent.setup()
        const geometryReads: string[] = []
        server.use(
            http.get("/api/v1/scientific/geometries/:ref", ({ params }) => { geometryReads.push(String(params.ref)); return undefined }),
            http.get("/api/v1/scientific/conformers/search", ({ request }) => {
                const params = new URL(request.url).searchParams
                if (params.get("limit") === "1") return HttpResponse.json({ records: [], pagination: { offset: 0, limit: 1, returned: 0, total: 0 } })
                const records = manyWithOwnGeometries(20)
                return HttpResponse.json({ records, pagination: { offset: 0, limit: 50, returned: 20, total: 20 } })
            }),
            ...handlers(),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByText(/20 shapes\. Choose one\./)
        await waitFor(() => expect(cardLabels()).toHaveLength(20))
        // No card has intersected, and no stage reads a geometry: nothing is read yet.
        expect(geometryReads).toEqual([])
        act(() => intersectAll())
        await waitFor(() => expect(new Set(geometryReads).size).toBe(12))
        const asks = screen.getAllByRole("button", { name: "Show picture" })
        expect(asks).toHaveLength(8)
        const askedCard = asks[0].closest(".conformer-card") as HTMLElement
        await user.click(asks[0])
        expect(document.activeElement).toBe(within(askedCard).getAllByRole("button")[0])
        await waitFor(() => expect(new Set(geometryReads).size).toBe(13))
    })

    it("offers a retry after the archive was busy instead of leaving the picture unloaded for good", { timeout: 30000 }, async () => {
        const user = userEvent.setup()
        let allow = false
        server.use(
            http.get("/api/v1/scientific/geometries/geom_g3", () => (
                allow ? undefined : new HttpResponse(null, { status: 429, headers: { "Retry-After": "1" } })
            )),
            ...handlers(),
        )
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
        await screen.findByRole("heading", { name: "Its 3D shapes" })
        await waitFor(() => expect(cardLabels()).toContain("Conformer Group 2"))
        act(() => intersectAll())
        const retry = await screen.findByRole("button", { name: "Try the picture again" }, { timeout: 8000 })
        expect(within(cardFor("Conformer Group 2")).getByText("Picture not loaded yet")).toBeInTheDocument()
        allow = true
        await user.click(retry)
        expect(document.activeElement).toBe(within(cardFor("Conformer Group 2")).getByRole("button", { name: /Conformer Group 2/ }))
        await waitFor(() => expect(within(cardFor("Conformer Group 2")).queryByRole("button", { name: "Try the picture again" })).not.toBeInTheDocument(), { timeout: 8000 })
        await waitFor(() => expect(cardFor("Conformer Group 2").querySelector("svg.mol-poster")).not.toBeNull())
    })
})

describe("species-entry page: a rejected or deprecated entry still opens", () => {
    type Hidden = "rejected" | "deprecated"
    const speciesRef = "spc_atp56uqux2ajao7hvckx7gx7ca"
    const siblingRef = "spe_visiblesiblingentryabcdefghij"

    function entryRecord(ref: string, status: string, note?: string) {
        return {
            species_entry_ref: ref, species_entry_kind: "minimum", electronic_state_kind: "ground",
            review: note === undefined ? { status } : { status, note },
            availability: { has_thermo: false, has_statmech: false, has_transport: false, has_conformers: false, calculation_count: 1 },
        }
    }

    /** What the archive sends: the default read counts the hidden entry, the read that lifts its status returns it. */
    function hiddenEntry(status: Hidden, options: { note?: string; sibling?: boolean } = {}) {
        const reads: URLSearchParams[] = []
        const species = (entries: unknown[]) => ({
            species_ref: speciesRef, canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", formula: "CH3",
            charge: 0, multiplicity: 2, entries,
        })
        const sibling = entryRecord(siblingRef, "not_reviewed")
        server.use(http.get("/api/v1/scientific/species/search", ({ request }) => {
            const query = new URL(request.url).searchParams
            reads.push(query)
            if (query.get(`include_${status}`) === "true") {
                const hidden = entryRecord(entryRef, status, options.note)
                return HttpResponse.json({ records: [species(options.sibling ? [hidden, sibling] : [hidden])] })
            }
            // The molecule is still listed, with the hidden entry left out of it.
            const listed = options.sibling && !query.has("species_entry_ref") ? [sibling] : []
            return HttpResponse.json({
                records: [species(listed)],
                request: { hidden_by_default: { counts: { rejected: 0, deprecated: 0, [status]: 1 }, include_with: { rejected: "include_rejected=true", deprecated: "include_deprecated=true" }, counted: "species_entries" } },
            })
        }), ...handlers({ noEvidence: true }))
        return reads
    }
    const entryReads = (reads: URLSearchParams[]) => reads.filter((query) => query.has("species_entry_ref"))

    async function openEntry() {
        window.history.replaceState({}, "", `/species-entries/${entryRef}`)
        render(<App />)
    }

    it("shows a rejected entry under a banner with the curator's note", async () => {
        const reads = hiddenEntry("rejected", { note: "Wrong spin state for this geometry." })
        await openEntry()
        expect(await screen.findByText("This record was rejected")).toBeVisible()
        expect(screen.getByText(/Wrong spin state for this geometry\./)).toBeVisible()
        expect(screen.getByText(/left out of default lists/)).toBeVisible()
        expect(screen.getByRole("heading", { level: 1, name: "[CH3]" })).toBeVisible()
        expect(screen.queryByRole("heading", { name: "Entry not found" })).not.toBeInTheDocument()
        const lifted = entryReads(reads).filter((query) => query.has("include_rejected"))
        expect(lifted).toHaveLength(1)
        expect(entryReads(reads).some((query) => query.has("include_deprecated"))).toBe(false)
    })

    it("shows a deprecated entry under a banner and draws no note line when there is none", async () => {
        hiddenEntry("deprecated")
        await openEntry()
        expect(await screen.findByText("This record was deprecated")).toBeVisible()
        expect(screen.getByText(/left out of default lists/)).toBeVisible()
        expect(screen.queryByText(/Curator's note/)).not.toBeInTheDocument()
        expect(screen.queryByRole("heading", { name: "Entry not found" })).not.toBeInTheDocument()
    })

    it("opens a rejected entry whose molecule also lists a visible sibling", async () => {
        hiddenEntry("rejected", { note: "Duplicate of the sibling.", sibling: true })
        await openEntry()
        expect(await screen.findByText("This record was rejected")).toBeVisible()
        expect(screen.getByText(/Duplicate of the sibling\./)).toBeVisible()
        expect(screen.queryByRole("heading", { name: "Entry not found" })).not.toBeInTheDocument()
    })

    it("says not found after a single read when the reference does not exist", async () => {
        const reads: URLSearchParams[] = []
        server.use(http.get("/api/v1/scientific/species/search", ({ request }) => {
            reads.push(new URL(request.url).searchParams)
            return HttpResponse.json({ records: [], request: {} })
        }), ...handlers({ noEvidence: true }))
        await openEntry()
        expect(await screen.findByRole("heading", { name: "Entry not found" })).toBeVisible()
        expect(reads).toHaveLength(1)
        expect(reads[0].has("include_rejected") || reads[0].has("include_deprecated")).toBe(false)
    })

    it("makes no second read and draws no banner for a visible entry", async () => {
        const reads: URLSearchParams[] = []
        server.use(http.get("/api/v1/scientific/species/search", ({ request }) => {
            reads.push(new URL(request.url).searchParams)
            return HttpResponse.json({ records: [{
                species_ref: speciesRef, canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", formula: "CH3",
                charge: 0, multiplicity: 2, entries: [entryRecord(entryRef, "not_reviewed")],
            }] })
        }), ...handlers({ noEvidence: true }))
        await openEntry()
        expect(await screen.findByRole("heading", { level: 1, name: "[CH3]" })).toBeVisible()
        expect(screen.queryByText(/This record was/)).not.toBeInTheDocument()
        expect(reads.some((query) => query.has("include_rejected") || query.has("include_deprecated"))).toBe(false)
    })
})
