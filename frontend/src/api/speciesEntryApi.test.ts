import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { loadEntryConformerPage, loadEntryConformers, loadSpeciesEntry } from "./speciesEntryApi"
import { ScientificApiError } from "./scientificApi"

const entryRef = "spe_bcbdjwkip75yoziblpntwzblzu"
const server = setupServer()

const entryPayload = {
    records: [{
        species_ref: "spc_atp56uqux2ajao7hvckx7gx7ca",
        canonical_smiles: "[CH3]",
        inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N",
        formula: "CH3",
        charge: 0,
        multiplicity: 2,
        entries: [{
            species_entry_ref: entryRef,
            species_entry_kind: "minimum",
            electronic_state_kind: "ground",
            review: { status: "not_reviewed" },
            availability: {
                has_thermo: true,
                has_statmech: true,
                has_transport: false,
                has_conformers: true,
                calculation_count: 14,
            },
        }],
    }],
}

const conformerPayload = {
    records: [{
        conformer_group: {
            conformer_group_ref: "cg_rsoqvj37biuvkucdr6dpaba6iy",
            label: "conformer_1",
        },
        observations_summary: { total: 4 },
        evidence_summary: {
            calculation_count: 14,
            optimization_chain_count: 4,
            geometry_count: 2,
            evidence_coverage: { opt: 4, freq: 4, sp: 3 },
            levels_of_theory: {
                opt: [{ method: "b3lyp", basis: "def2tzvp", display: "b3lyp/def2tzvp" }],
            },
        },
        observations: [],
        calculations: [],
        geometries: [],
    }],
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

describe("species-entry API", () => {
    it("requests the entry and conformer projections with ordered repeated includes", async () => {
        server.use(
            http.get("/api/v1/scientific/species/search", ({ request }) => {
                const query = new URL(request.url).searchParams
                expect(query.get("species_entry_ref")).toBe(entryRef)
                expect(query.getAll("include")).toEqual(["thermo", "statmech", "transport", "conformers"])
                return HttpResponse.json(entryPayload)
            }),
            http.get("/api/v1/scientific/conformers/search", ({ request }) => {
                const query = new URL(request.url).searchParams
                expect(query.get("species_entry_ref")).toBe(entryRef); expect(query.get("limit")).toBe("50")
                expect(query.getAll("include")).toEqual(["observations", "observation_details", "calculations", "geometries"])
                return HttpResponse.json(conformerPayload)
            }),
        )
        await expect(loadSpeciesEntry(entryRef)).resolves.toMatchObject({
            speciesRef: "spc_atp56uqux2ajao7hvckx7gx7ca",
            multiplicity: 2,
        })
        await expect(loadEntryConformers(entryRef)).resolves.toHaveLength(1)
    })

    it("reads a rejected entry back with the rejected flag lifted, keeping the includes", async () => {
        const urls: URL[] = []
        server.use(http.get("/api/v1/scientific/species/search", ({ request }) => {
            const url = new URL(request.url)
            urls.push(url)
            if (url.searchParams.get("include_rejected") !== "true") {
                return HttpResponse.json({
                    records: [{ ...entryPayload.records[0], entries: [] }],
                    request: { hidden_by_default: { counts: { rejected: 1, deprecated: 0 }, include_with: { rejected: "include_rejected=true", deprecated: "include_deprecated=true" }, counted: "species_entries" } },
                })
            }
            const [record] = entryPayload.records
            return HttpResponse.json({ records: [{ ...record, entries: [{ ...record.entries[0], review: { status: "rejected", note: "Wrong spin." } }] }] })
        }))
        await expect(loadSpeciesEntry(entryRef)).resolves.toMatchObject({
            species_entry_ref: entryRef, revealed: ["rejected"], review: { status: "rejected", note: "Wrong spin." },
        })
        expect(urls).toHaveLength(2)
        expect(urls[1].searchParams.getAll("include")).toEqual(["thermo", "statmech", "transport", "conformers"])
        expect(urls[1].searchParams.has("include_deprecated")).toBe(false)
    })

    it("answers null after one read when the reference is not there and nothing was hidden", async () => {
        let reads = 0
        server.use(http.get("/api/v1/scientific/species/search", () => { reads += 1; return HttpResponse.json({ records: [] }) }))
        await expect(loadSpeciesEntry(entryRef)).resolves.toBeNull()
        expect(reads).toBe(1)
    })

    it("parses a conformer group's fingerprint when the archive includes one", async () => {
        server.use(http.get("/api/v1/scientific/conformers/search", () => HttpResponse.json({
            records: [{
                ...conformerPayload.records[0],
                conformer_group: {
                    ...conformerPayload.records[0].conformer_group,
                    fingerprint: {
                        rotor_count: 2,
                        bin_width_deg: 15,
                        torsions: [
                            { rotor_key: "R_8_10", quantized_bin: 23, raw_torsion_deg: 359.9994, folded_torsion_deg: 359.9994 },
                            { rotor_key: "R_9_10", quantized_bin: 3, raw_torsion_deg: 59.8254, folded_torsion_deg: 59.8254 },
                        ],
                    },
                },
            }],
        })))
        const [conformer] = await loadEntryConformers(entryRef)
        expect(conformer.conformer_group.fingerprint).toEqual({
            rotor_count: 2,
            bin_width_deg: 15,
            torsions: [
                { rotor_key: "R_8_10", quantized_bin: 23, raw_torsion_deg: 359.9994, folded_torsion_deg: 359.9994 },
                { rotor_key: "R_9_10", quantized_bin: 3, raw_torsion_deg: 59.8254, folded_torsion_deg: 59.8254 },
            ],
        })
    })

    it("reads how many constrained geometries the list left out, and says none when the archive does not", async () => {
        server.use(http.get("/api/v1/scientific/conformers/search", () => HttpResponse.json({ ...conformerPayload, constrained_groups_omitted: 7 })))
        await expect(loadEntryConformerPage(entryRef)).resolves.toMatchObject({ constrainedOmitted: 7 })
        server.use(http.get("/api/v1/scientific/conformers/search", () => HttpResponse.json(conformerPayload)))
        await expect(loadEntryConformerPage(entryRef)).resolves.toMatchObject({ constrainedOmitted: 0 })
    })

    it("leaves fingerprint undefined/null when the archive omits it (default projection)", async () => {
        // `conformerPayload` (used by the ordered-includes test above) never
        // sets `fingerprint` -- this pins that the schema does not require
        // or fabricate one when the archive's default projection omits it.
        server.use(http.get("/api/v1/scientific/conformers/search", () => HttpResponse.json(conformerPayload)))
        const [conformer] = await loadEntryConformers(entryRef)
        expect(conformer.conformer_group.fingerprint ?? null).toBeNull()
    })

    it("returns null when a valid entry search is empty", async () => {
        server.use(http.get("/api/v1/scientific/species/search", () => HttpResponse.json({ records: [] })))
        await expect(loadSpeciesEntry(entryRef)).resolves.toBeNull()
    })

    it("rejects malformed successful entry and conformer responses", async () => {
        server.use(http.get("/api/v1/scientific/species/search", () => (
            HttpResponse.json({ records: [{ species_ref: "spc_bad" }] })
        )))
        await expect(loadSpeciesEntry(entryRef)).rejects.toEqual(
            expect.objectContaining<Partial<ScientificApiError>>({ status: 200 }),
        )
        server.use(http.get("/api/v1/scientific/conformers/search", () => (
            HttpResponse.json({ records: [{ conformer_group: {} }] })
        )))
        await expect(loadEntryConformers(entryRef)).rejects.toEqual(
            expect.objectContaining<Partial<ScientificApiError>>({ status: 200 }),
        )
    })

    it("surfaces HTTP failure details", async () => {
        server.use(http.get("/api/v1/scientific/species/search", () => (
            HttpResponse.json({ detail: "archive unavailable" }, { status: 503 })
        )))
        await expect(loadSpeciesEntry(entryRef)).rejects.toEqual(
            expect.objectContaining<Partial<ScientificApiError>>({
                status: 503,
                message: "archive unavailable",
            }),
        )
    })
})
