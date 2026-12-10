import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { loadCalculation } from "./calculationApi"
import { loadConformerGroup } from "./conformerGroupApi"
import { loadConformerObservation } from "./conformerObservationApi"
import { loadGeometry } from "./geometryApi"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

const LICENSE = { identifier: "CC-BY-NC-4.0", notice_key: "orca-eula-2025-06", derived_from_programs: ["ORCA"] }
const NOTICES = { "orca-eula-2025-06": "ORCA notice text" }
const review = { status: "not_reviewed" }

const calculation = (license?: unknown) => ({
    calculation: { calculation_ref: "calc_a", type: "opt", created_at: "2026-07-21T12:06:50", review, ...(license === undefined ? {} : { license }) },
    owner: { kind: "species_entry" },
    provenance: { has_result: true, geometry_validation_status: "not_present", scf_stability_status: "not_present" },
    available_sections: {
        has_results: true, has_dependencies: true, has_parameters: true, has_constraints: true, has_artifacts: true,
        has_input_geometries: true, has_output_geometries: true, has_geometry_validation: true, has_scf_stability: true,
        has_wavefunction_diagnostic: true, has_spin_diagnostic: true, has_freq_modes: true, has_hessian: true,
        has_scan: false, has_irc: false, has_path_search: false, has_execution_environment: false, has_energy_corrections: true,
    },
})
const geometry = (license?: unknown) => ({
    geometry_ref: "geom_a", natoms: 1, geom_hash: "h", format: "xyz", coordinate_units: "angstrom", created_at: "2026-07-21T12:06:50",
    ...(license === undefined ? {} : { license }),
})
const group = (license?: unknown) => ({
    conformer_group: { conformer_group_ref: "cg_a", label: null, review, ...(license === undefined ? {} : { license }) },
    species: { species_ref: "spc_a", species_entry_ref: "spe_a" },
    observations_summary: { total: 0, by_scientific_origin: {} },
    evidence_summary: { calculation_count: 0, optimization_chain_count: 0, geometry_count: 0, evidence_coverage: { opt: 0, freq: 0, sp: 0 } },
})
const observation = (license?: unknown) => ({
    conformer_observation: { conformer_observation_ref: "co_a", review, ...(license === undefined ? {} : { license }) },
    conformer_group: null,
    species: { species_ref: "spc_a", species_entry_ref: "spe_a" },
    evidence_summary: {
        calculation_count: 0, has_opt: false, has_freq: false, has_sp: false, has_geometry_validation: false, has_scf_stability: false,
        geometry_count: 0, levels_of_theory: {},
    },
    available_sections: { has_observations: false, has_selections: false, has_calculations: false, has_geometries: false, has_review: false },
})

describe("licence blocks on calculation, geometry and conformer reads", () => {
    it("parses a calculation with and without a licence block and notices", async () => {
        server.use(http.get("/api/v1/scientific/calculations/calc_a", () => HttpResponse.json({ record: calculation(LICENSE), license_notices: NOTICES })))
        const withLicence = await loadCalculation("calc_a")
        expect(withLicence.calculation.license).toMatchObject({ identifier: "CC-BY-NC-4.0", notice_key: "orca-eula-2025-06" })
        server.use(http.get("/api/v1/scientific/calculations/calc_a", () => HttpResponse.json({ record: calculation() })))
        expect((await loadCalculation("calc_a")).calculation.license).toBeUndefined()
    })

    it("parses a geometry with and without a licence block and notices", async () => {
        server.use(http.get("/api/v1/scientific/geometries/geom_a", () => HttpResponse.json({ ...geometry(LICENSE), license_notices: NOTICES })))
        const withLicence = await loadGeometry("geom_a")
        expect(withLicence.license).toMatchObject({ identifier: "CC-BY-NC-4.0" })
        expect(withLicence.license_notices).toEqual(NOTICES)
        server.use(http.get("/api/v1/scientific/geometries/geom_a", () => HttpResponse.json(geometry())))
        expect((await loadGeometry("geom_a")).license).toBeUndefined()
    })

    it("parses a conformer group with and without a licence block and notices", async () => {
        server.use(http.get("/api/v1/scientific/conformer-groups/cg_a", () => HttpResponse.json({ record: group(LICENSE), license_notices: NOTICES })))
        expect((await loadConformerGroup("cg_a")).conformer_group.license).toMatchObject({ identifier: "CC-BY-NC-4.0" })
        server.use(http.get("/api/v1/scientific/conformer-groups/cg_a", () => HttpResponse.json({ record: group() })))
        expect((await loadConformerGroup("cg_a")).conformer_group.license).toBeUndefined()
    })

    it("parses a conformer observation with and without a licence block and notices", async () => {
        server.use(http.get("/api/v1/scientific/conformer-observations/co_a", () => HttpResponse.json({ record: observation(LICENSE), license_notices: NOTICES })))
        expect((await loadConformerObservation("co_a")).conformer_observation.license).toMatchObject({ identifier: "CC-BY-NC-4.0" })
        server.use(http.get("/api/v1/scientific/conformer-observations/co_a", () => HttpResponse.json({ record: observation() })))
        expect((await loadConformerObservation("co_a")).conformer_observation.license).toBeUndefined()
    })

    it("refuses a licence block with no identifier", async () => {
        server.use(http.get("/api/v1/scientific/geometries/geom_a", () => HttpResponse.json(geometry({ notice_key: "x" }))))
        await expect(loadGeometry("geom_a")).rejects.toThrow()
    })
})
