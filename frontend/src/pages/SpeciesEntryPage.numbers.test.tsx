import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import App from "../App"
import { resetAllRequestCaches } from "../api/requestCache"
import { ADVERSARIAL, DEPOSITOR_SENTINEL, expectDepositorTextOnlyInNotes, expectNoAdversarialText, expectPlanted, plantSentinels, setAt } from "../test/depositorSentinel"

const entryRef = "spe_numbers"
const otherEntryRef = "spe_excited"
const speciesRef = "spc_numbers"
const lotA = { method: "wb97xd", basis: "def2tzvp", display: "wb97xd/def2tzvp", level_of_theory_ref: "lot_a" }
const lotB = { method: "ccsdt", basis: "ccpvtz", display: "ccsdt/ccpvtz", level_of_theory_ref: "lot_b" }
const server = setupServer(http.get("/api/v1/auth/me", () => new HttpResponse(null, { status: 401 })))

const summary = { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }
const sortEcho = {
    sort: {
        keys: [
            { key: "review_rank", direction: "asc", meaning: "review status" },
            { key: "created_at", direction: "desc", meaning: "newest deposited" },
            { key: "id", direction: "desc", meaning: "unique tie-breaker" },
        ],
    },
}

function thermo(ref: string, lot: typeof lotA | null, h298: number | null, target: unknown, review = "not_reviewed", group: string | null = null, kind = "nasa") {
    return {
        thermo_ref: ref,
        scientific_origin: "computed", model_kind: kind,
        review: { status: review },
        h298_kj_mol: h298, s298_j_mol_k: h298 === null ? null : 200.5,
        enthalpy_reference_kind: "formation_298k",
        thermodynamic_target: target,
        phase: "gas", reference_pressure_bar: 1,
        temperature_coverage: { record_min_k: 300, record_max_k: 2000, covers_requested_range: true, extrapolation_distance_k: 0 },
        levels: lot ? { geometry: lot, frequency: lot, energy: lot, energy_source: "opt" } : null,
        provenance: {
            software_release: { software_release_ref: "srel", software: "Arkane", version: "1.1.0" },
            conformer_group_ref: group,
        },
        note: "typed by the depositor",
    }
}

const ensemble = { kind: "equilibrium_ensemble", conformer_group_ref: null, declared_by: "depositor" }

function records() {
    return [
        thermo("thm_a1", lotA, 143.9, ensemble),
        thermo("thm_b1", lotB, -12.34, { kind: "single_conformer", conformer_group_ref: "cg_1", declared_by: "depositor" }),
        thermo("thm_a2", lotA, null, null, "approved"),
    ]
}

function statmech(ref: string, core: Record<string, unknown> = {}) {
    return {
        statmech: {
            statmech_ref: ref, scientific_origin: "computed", statmech_treatment: "rrho_1d", rigid_rotor_kind: "asymmetric_top",
            point_group: "C2v", external_symmetry: 6, optical_isomers: 1, is_linear: false, uses_projected_frequencies: null,
            rotational_constant_a_cm1: 9.5, rotational_constant_b_cm1: 0.00123,
            frequency_scale_factor_value: 0.9876,
            note: "typed by the depositor", created_at: "2026-07-29T08:26:29",
            review: { status: "not_reviewed" },
            ...core,
        },
        species: { species_ref: speciesRef, species_entry_ref: entryRef },
        software_release: { software_release_ref: "srel_g", software: "Gaussian", version: "16" },
        levels: { geometry: lotA, frequency: lotA, energy: lotB, energy_source: "sp" },
        evidence_summary: { source_calculation_count: 3, has_opt_calculation: true, has_freq_calculation: true, has_sp_calculation: true, has_rotor_scans: false, torsion_count: 0, has_frequency_scale_factor: true, has_conformer_context: false },
        available_sections: { has_source_calculations: true, has_torsions: false, has_electronic_levels: false, has_frequencies: true, has_conformers: false, has_review: true },
    }
}

const transportRecord = {
    transport: {
        transport_ref: "trn_1", scientific_origin: "computed", sigma_angstrom: 3.8, epsilon_over_k_k: 144, dipole_debye: 0,
        polarizability_angstrom3: 2.60, rotational_relaxation: 1.5, created_at: "2026-07-29T08:26:29", review: { status: "not_reviewed" },
    },
    species: { species_ref: speciesRef, species_entry_ref: entryRef },
    evidence_summary: { source_calculation_count: 1, has_source_calculations: true, has_lj_parameters: true, has_dipole_moment: true, has_polarizability: true, has_rotational_relaxation: true, has_literature_source: false },
    available_sections: { has_source_calculations: true, has_review: false },
    source_calculations: [{
        role: "dipole", calculation_ref: "calc_t1", calculation_type: "sp", created_at: "2026-07-29T08:26:29",
        review: { status: "not_reviewed" }, level_of_theory: lotB,
    }],
}

type Options = {
    echo?: boolean
    entries?: unknown[]
    /** What the by-molecule listing returns, when it differs from the entry lookup. */
    listing?: unknown[]
    thermoPages?: boolean
    endless?: boolean
    thermoRecords?: unknown[]
    statmechRecords?: unknown[]
    transportRecords?: unknown[]
    species?: unknown
    counts?: { thermo: number; statmech: number; transport: number; thermoLimits?: string[] }
}

function entrySummary(ref: string, state: string, calculations: number) {
    return {
        species_entry_ref: ref, species_entry_kind: "minimum", electronic_state_kind: state,
        species_entry_label: "typed label",
        review: { status: "not_reviewed" },
        availability: { has_thermo: true, has_statmech: true, has_transport: false, has_conformers: true, calculation_count: calculations },
    }
}

function handlers(options: Options = {}) {
    const all = options.thermoRecords ?? records()
    const stat = options.statmechRecords ?? [statmech("stm_1")]
    const transport = options.transportRecords ?? []
    const echo = options.echo === false ? {} : sortEcho
    return [
        http.get("/api/v1/scientific/species/search", ({ request }) => {
            const byMolecule = new URL(request.url).searchParams.has("species_ref")
            return HttpResponse.json(options.species ?? { records: [{
                species_ref: speciesRef, canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", formula: "CH3",
                charge: 0, multiplicity: 2,
                entries: (byMolecule ? options.listing : undefined) ?? options.entries ?? [entrySummary(entryRef, "ground", 10), entrySummary(otherEntryRef, "excited", 4)],
            }] })
        }),
        http.get("/api/v1/scientific/conformers/search", () => HttpResponse.json({ records: [{
            conformer_group: { conformer_group_ref: "cg_1", label: "conformer_1" },
            observations_summary: { total: 1 },
            evidence_summary: { calculation_count: 1, optimization_chain_count: 1, geometry_count: 1, evidence_coverage: { opt: 1, freq: 0, sp: 0 }, levels_of_theory: {} },
        }] })),
        http.get(`/api/v1/scientific/species-entries/${entryRef}/thermo`, ({ request }) => {
            if (options.counts) options.counts.thermo += 1
            const query = new URL(request.url).searchParams
            const offset = Number(query.get("offset") ?? 0)
            if (options.endless) {
                const size = Number(query.get("limit") ?? 50)
                const page = Array.from({ length: size }, (_, index) => thermo(`thm_${offset + index}`, lotA, offset + index, ensemble))
                options.counts?.thermoLimits?.push(String(size))
                return HttpResponse.json({ species_entry_ref: entryRef, review_summary: summary, records: page, pagination: { offset, limit: size, returned: size, total: 5000 } })
            }
            const size = options.thermoPages ? 2 : 50
            const page = all.slice(offset, offset + size)
            return HttpResponse.json({
                species_entry_ref: entryRef, review_summary: summary, records: page,
                pagination: { offset, limit: size, returned: page.length, total: all.length },
                request: echo,
            })
        }),
        http.get(`/api/v1/scientific/species-entries/${entryRef}/statmech`, ({ request }) => {
            // Only the plain list counts: a record's on-demand sections are their own reads.
            // The eager list asks only for trust and assessments; a section refetch adds a heavier token.
            if (options.counts && new URL(request.url).searchParams.getAll("include").every((token) => token === "trust" || token === "assessments")) options.counts.statmech += 1
            return HttpResponse.json({
                review_summary: summary, records: stat,
                pagination: { offset: 0, limit: 50, returned: stat.length, total: stat.length },
                request: echo,
            })
        }),
        http.get(`/api/v1/scientific/species-entries/${entryRef}/transport`, ({ request }) => {
            // The numbers table asks for the source calculations so it can show the levels the record ran at.
            const withSources = new URL(request.url).searchParams.getAll("include").includes("source_calculations")
            if (options.counts) options.counts.transport += 1
            return HttpResponse.json({
                review_summary: summary,
                records: transport.map((record) => ({ ...(record as object), ...(withSources ? {} : { source_calculations: null }) })),
                pagination: { offset: 0, limit: 50, returned: transport.length, total: transport.length },
                request: echo,
            })
        }),
        http.get("/api/v1/scientific/species-calculations/search", () => HttpResponse.json({ records: [] })),
        http.get(`/api/v1/scientific/species-entries/${entryRef}/conformer-usage`, () => HttpResponse.json({ species_entry_ref: entryRef, groups: [], ensemble_thermo_refs: [] })),
        http.get("/api/v1/scientific/geometries/:ref", () => HttpResponse.json({ detail: "none" }, { status: 404 })),
        http.get("/api/v1/scientific/networks/search", () => HttpResponse.json({ records: [] })),
        http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json({ records: [] })),
    ]
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup(); window.history.replaceState({}, "", "/") })
afterAll(() => server.close())

async function open(options: Options = {}, search = "") {
    server.use(...handlers(options))
    window.history.replaceState({}, "", `/species-entries/${entryRef}${search}`)
    render(<App />)
    await screen.findByRole("heading", { name: "Numbers for this entry" })
    return screen.findByRole("region", { name: "Numbers for this entry" })
}

/** The cell of a record row under the column whose header starts with `label`. */
function cell(row: HTMLElement, label: string): HTMLElement {
    const table = row.closest("table") as HTMLElement
    const heads = Array.from(table.querySelectorAll("thead th")).map((head) => head.textContent ?? "")
    const index = heads.findIndex((text) => text.startsWith(label))
    if (index < 0) throw new Error(`no column ${label}`)
    return row.querySelectorAll("th, td")[index] as HTMLElement
}

function heads(row: HTMLElement): string[] {
    return Array.from((row.closest("table") as HTMLElement).querySelectorAll("thead th")).map((head) => head.textContent ?? "")
}

function rowRefs(region: HTMLElement): string[] {
    return Array.from(region.querySelectorAll("tbody tr[id]")).map((row) => row.id)
}

describe("molecule page: header", () => {
    it("heads the page with real parents in the identity slot, a title that is not the ref, and a lede built from codes", async () => {
        await open()
        const identity = document.querySelector(".page-shell-identity") as HTMLElement
        const crumbs = within(within(identity).getByRole("navigation", { name: "Breadcrumb" }))
        expect(identity.firstElementChild).toBe(screen.getByRole("navigation", { name: "Breadcrumb" }))
        expect(crumbs.getByRole("link", { name: "Molecules" })).toHaveAttribute("href", "/species")
        expect(crumbs.getByRole("link", { name: "[CH3]" })).toHaveAttribute("href", `/species/${speciesRef}`)
        expect(crumbs.getByText("minimum · ground state")).toHaveAttribute("aria-current", "page")
        expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("[CH3]")
        expect(screen.getByText("One version of a molecule")).toBeVisible()
        expect(within(identity).getByText("Entry ref")).toBeVisible()
        expect(screen.getByText("Conformers · Thermochemistry · Statistical mechanics")).toBeVisible()
        expect(screen.queryByText("Entry kind / state")).toBeNull()
        expect(document.querySelector(".record-lede")).toHaveTextContent(
            "Charge 0, doublet, ground state, an energy minimum.",
        )
        await waitFor(() => expect(document.title).toBe("[CH3] · Molecule · TCKDB"))
    })
})

describe("molecule page: numbers for this entry", () => {
    it("lists every record across pages, thermochemistry first, then statistical mechanics, then transport", async () => {
        const region = await open({ thermoPages: true, transportRecords: [transportRecord] })
        await waitFor(() => expect(rowRefs(region)).toEqual(["thermo-thm_a1", "thermo-thm_b1", "thermo-thm_a2", "statmech-stm_1", "transport-trn_1"]))
        expect(within(region).getByText("143.90")).toBeVisible()
        expect(within(region).getByText("−12.34")).toBeVisible()
    })

    it("offers the molecule's compare page only when the entry holds two or more records", async () => {
        const region = await open()
        await waitFor(() => expect(rowRefs(region).length).toBeGreaterThan(1))
        expect(within(region).getByRole("link", { name: "Compare these values" })).toHaveAttribute("href", `/species/${speciesRef}/compare`)
    })

    it("offers the compare link for a single record only when another version has that kind of record", async () => {
        const bare = { availability: { has_thermo: false, has_statmech: false, has_transport: false, has_conformers: false, calculation_count: 1 } }
        const none = await open({ thermoRecords: [records()[0]], statmechRecords: [], entries: [entrySummary(entryRef, "ground", 10), { ...entrySummary(otherEntryRef, "excited", 4), ...bare }] })
        await waitFor(() => expect(rowRefs(none)).toEqual(["thermo-thm_a1"]))
        await screen.findByRole("heading", { name: "Other versions of this molecule" })
        await waitFor(() => expect(screen.getByText(/This molecule has 2 versions listed/)).toBeVisible())
        expect(within(none).queryByRole("link", { name: "Compare these values" })).not.toBeInTheDocument()
    })

    it("offers the compare link for a single record when another version has thermochemistry", async () => {
        const single = await open({ thermoRecords: [records()[0]], statmechRecords: [] })
        await waitFor(() => expect(within(single).getByRole("link", { name: "Compare these values" })).toHaveAttribute("href", `/species/${speciesRef}/compare`))
    })

    it("states the order the archive served once, naming only lists that have rows, and says so when it stated none", async () => {
        const orderNote = () => document.querySelector(".entry-numbers .order-note")
        await open()
        await waitFor(() => expect(orderNote()).toHaveTextContent("Thermochemistry, then statistical mechanics; approved first, then newest deposited first."))
        expect(orderNote()).not.toHaveTextContent("Transport")
        cleanup()
        server.resetHandlers()
        resetAllRequestCaches()
        await open({ echo: false })
        await waitFor(() => expect(orderNote()).toHaveTextContent("Thermochemistry: the archive did not state an order."))
    })

    it("lays each kind out as one table, a row per record and a column per field, with review under the ref", async () => {
        const region = await open()
        await waitFor(() => expect(rowRefs(region)).toHaveLength(4))
        expect(region.querySelectorAll("table")).toHaveLength(2)
        for (const table of Array.from(region.querySelectorAll("table"))) {
            const columns = Array.from(table.querySelectorAll("thead th")).map((head) => head.textContent)
            expect(columns[0]).toBe("Record")
            expect(columns[columns.length - 1]).toBe("Method")
        }
        expect(heads(region.querySelector("#thermo-thm_a1") as HTMLElement)).toContain("Enthalpy of formation, 298 K (kJ/mol)")
        const row = region.querySelector("#thermo-thm_a2") as HTMLElement
        expect(within(row.querySelector("th") as HTMLElement).getByText("approved")).toBeVisible()
        expect(region.querySelector("caption")).toHaveTextContent("Numbers for this entry")
        expect(within(row).queryByText("kJ/mol")).toBeNull()
    })

    it("groups a table by level of theory from its Group by control, keeping the order inside a group, and writes the choice to the URL", async () => {
        const user = userEvent.setup()
        const region = await open()
        await waitFor(() => expect(rowRefs(region)).toHaveLength(4))
        expect(screen.getByText("2 levels of theory.")).toBeVisible()
        const block = (region.querySelector("#thermo-thm_a1") as HTMLElement).closest(".entry-numbers-kind-block") as HTMLElement
        await user.selectOptions(within(block).getByLabelText("Group by"), "Level of theory")
        expect(window.location.search).toContain("thermo.group=level")
        const groups: { title: string; ids: string[] }[] = []
        for (const row of Array.from(block.querySelectorAll("tbody tr"))) {
            if (row.classList.contains("record-table-group")) groups.push({ title: row.textContent ?? "", ids: [] })
            else if (row.id) groups.at(-1)?.ids.push(row.id)
        }
        expect(groups.map((group) => group.ids)).toEqual([["thermo-thm_a1", "thermo-thm_a2"], ["thermo-thm_b1"]])
        expect(groups[0].title).toContain("wb97xd/def2tzvp")
        expect(groups[0].title).toContain("2 records")
        expect(block.querySelector(".record-table-group th")).toHaveAttribute("scope", "rowgroup")
        expect(within(block).getByText(/Groups follow the order their first record has in the archive's list/)).toBeVisible()
        // Statmech has its own control and is not grouped.
        expect(screen.getAllByLabelText("Group by")).toHaveLength(2)
        await user.selectOptions(within(block).getByLabelText("Group by"), "None")
        expect(window.location.search).not.toContain("group")
        expect(block.querySelector(".record-table-group")).toBeNull()
    })

    it("words what each thermo record describes from its declared target only", async () => {
        const region = await open({
            thermoRecords: [
                ...records(),
                thermo("thm_u", lotA, 1, { kind: "single_conformer", conformer_group_ref: null, declared_by: "depositor" }),
                thermo("thm_k", lotA, 1, { kind: "mystery_kind", conformer_group_ref: null, declared_by: "depositor" }),
                thermo("thm_c", lotA, 1, { kind: "equilibrium_ensemble", conformer_group_ref: null, declared_by: "chemkin_format" }),
            ],
        })
        await waitFor(() => expect(rowRefs(region)).toHaveLength(7))
        const describes = (id: string) => cell(region.querySelector(`#${id}`) as HTMLElement, "Describes")
        expect(describes("thermo-thm_a1")).toHaveTextContent("all shapes together")
        expect(describes("thermo-thm_a2")).toHaveTextContent("not stated by the depositor")
        expect(describes("thermo-thm_b1")).toHaveTextContent("one shape, Conformer Group 1")
        expect(within(describes("thermo-thm_b1")).getByRole("link")).toHaveAttribute("href", expect.stringContaining("conformer=cg_1"))
        expect(describes("thermo-thm_u")).toHaveTextContent("one shape (not named)")
        expect(describes("thermo-thm_k")).toHaveTextContent("mystery_kind")
        expect(describes("thermo-thm_c")).toHaveTextContent("all shapes together (implied by the CHEMKIN format)")
        expect(heads(region.querySelector("#statmech-stm_1") as HTMLElement)).not.toContain("Describes")
    })

    it("says Not recorded for a missing value and never shows zero", async () => {
        const region = await open()
        await waitFor(() => expect(rowRefs(region)).toHaveLength(4))
        const row = region.querySelector("#thermo-thm_a2") as HTMLElement
        expect(cell(row, "Enthalpy of formation, 298 K")).toHaveTextContent("Not recorded")
        expect(cell(row, "Entropy, 298 K")).toHaveTextContent("Not recorded")
        expect(row).not.toHaveTextContent("0.00")
        expect(region).toHaveTextContent("Not recorded in any of these records: enthalpy of formation, 0 K.")
    })

    it("lists the single values the API sends: phase, pressure, range, model form, treatment, rotor kind and the flags", async () => {
        const region = await open()
        await waitFor(() => expect(rowRefs(region)).toHaveLength(4))
        const thermoRow = region.querySelector("#thermo-thm_a1") as HTMLElement
        for (const label of ["Phase", "Reference pressure (bar)", "Temperature range covered (K)", "Form of the model"]) expect(heads(thermoRow)).toContain(label)
        expect(within(thermoRow).getByText("Gas")).toBeVisible()
        expect(cell(thermoRow, "Temperature range covered")).toHaveTextContent("300–2000")
        const row = region.querySelector("#statmech-stm_1") as HTMLElement
        expect(row).toHaveTextContent("Rigid rotor, harmonic oscillator, one-dimensional hindered rotors")
        expect(row).toHaveTextContent("Asymmetric top")
        expect(cell(row, "Linear molecule")).toHaveTextContent("No")
        expect(heads(row)).not.toContain("Projected frequencies used")
        expect(region).toHaveTextContent("Not recorded in this record: projected frequencies used")
    })

    it("types the point group with a subscript, never as a link, and shows Not shown for anything else", async () => {
        const region = await open({ statmechRecords: [statmech("stm_1"), statmech("stm_2", { point_group: "PISS", rigid_rotor_kind: "odd_top", statmech_treatment: "rrho_ad" })] })
        await waitFor(() => expect(rowRefs(region)).toContain("statmech-stm_2"))
        const good = cell(region.querySelector("#statmech-stm_1") as HTMLElement, "Point group")
        expect(good.querySelector("sub")).toHaveTextContent("2v")
        expect(good).toHaveTextContent("C2v")
        expect(good.querySelector("a")).toBeNull()
        const bad = region.querySelector("#statmech-stm_2") as HTMLElement
        expect(cell(bad, "Point group")).toHaveTextContent("Not shown")
        expect(bad).not.toHaveTextContent("PISS")
        expect(within(bad).getByText("rrho_ad").tagName).toBe("CODE")
        expect(within(bad).getByText("odd_top").tagName).toBe("CODE")
        expect(cell(bad, "External symmetry number").querySelector("a")).not.toBeNull()
    })

    it("formats numbers through their specs: significant figures for constants, as deposited for transport", async () => {
        const region = await open({ transportRecords: [transportRecord] })
        await waitFor(() => expect(rowRefs(region)).toContain("transport-trn_1"))
        const statmechRow = region.querySelector("#statmech-stm_1") as HTMLElement
        expect(heads(statmechRow)).toContain("Rotational constant A (cm⁻¹)")
        expect(cell(statmechRow, "Rotational constant A")).toHaveTextContent("9.5")
        expect(cell(statmechRow, "Rotational constant B")).toHaveTextContent("1.23 × 10−3")
        const transportRow = region.querySelector("#transport-trn_1") as HTMLElement
        expect(heads(transportRow)).toContain("Polarizability (Å³)")
        expect(cell(transportRow, "Polarizability")).toHaveTextContent("2.6")
        expect(cell(transportRow, "Rotational relaxation")).toHaveTextContent("1.5")
    })

    it("takes transport levels from the record's own source calculations", async () => {
        const region = await open({ transportRecords: [transportRecord, { ...transportRecord, transport: { ...transportRecord.transport, transport_ref: "trn_2" }, source_calculations: [] }] })
        await waitFor(() => expect(rowRefs(region)).toContain("transport-trn_2"))
        expect(region.querySelector("#transport-trn_1 .record-table-method")).toHaveTextContent("ccsdt/ccpvtz (dipole)")
        expect(region.querySelector("#transport-trn_2 .record-table-method")).not.toHaveTextContent("ccsdt")
    })

    it("gives every record the full source line, linked to the record's card in its tab and keeping its row anchor", async () => {
        const region = await open({ transportRecords: [transportRecord] })
        await waitFor(() => expect(rowRefs(region)).toHaveLength(5))
        const source = region.querySelector("#thermo-thm_b1 .record-table-method") as HTMLElement
        expect(source).toHaveTextContent("ccsdt/ccpvtz")
        expect(source).not.toHaveTextContent("(geometry")
        expect(source).toHaveTextContent("│ Arkane 1")
        expect(source).not.toHaveTextContent("Arkane 1.1.0")
        expect(source).not.toHaveTextContent("Review of this record")
        expect(within(region.querySelector("#thermo-thm_b1") as HTMLElement).getByRole("link", { name: /^Source: Thermo record \d$/ })).toHaveAttribute("href", `/species-entries/${entryRef}/thermo?conformer=cg_1#thermo-heading-thm_b1`)
        const value = region.querySelector("#thermo-thm_b1 .value-link") as HTMLElement
        expect(value).toHaveAttribute("href", `/species-entries/${entryRef}/thermo?conformer=cg_1#thermo-heading-thm_b1`)
        expect(region.querySelector("#statmech-stm_1 .record-table-method")).toHaveTextContent("│ Gaussian 16")
        expect(region.querySelector("#transport-trn_1 th")).toHaveTextContent("Transport record")
    })

    it("links each record to its own card, including two identical records on different shapes", async () => {
        const user = userEvent.setup()
        const region = await open({ thermoRecords: [thermo("thm_p", lotA, 1, ensemble, "not_reviewed", "cg_1"), thermo("thm_q", lotA, 1, ensemble, "not_reviewed", "cg_2")] })
        await waitFor(() => expect(region.querySelector("#thermo-thm_q")).not.toBeNull())
        expect(region.querySelector("#thermo-thm_p .value-link")).toHaveAttribute("href", `/species-entries/${entryRef}/thermo?conformer=cg_1#thermo-heading-thm_p`)
        expect(region.querySelector("#thermo-thm_q .value-link")).toHaveAttribute("href", `/species-entries/${entryRef}/thermo?conformer=cg_2#thermo-heading-thm_q`)
        await user.click(screen.getByRole("tab", { name: "Thermochemistry" }))
        const panel = await screen.findByRole("tabpanel")
        await waitFor(() => expect(panel.querySelector("#thermo-heading-thm_q")).not.toBeNull())
        expect(panel.querySelector("#thermo-heading-thm_p")).not.toBeNull()
    })

    it("words the model form and shows a code it has no wording for as a code", async () => {
        const region = await open({ thermoRecords: [thermo("thm_w", lotA, 1, ensemble, "not_reviewed", null, "wilhoit"), thermo("thm_z", lotA, 1, ensemble, "not_reviewed", null, "mystery_form")] })
        await waitFor(() => expect(region.querySelector("#thermo-thm_z")).not.toBeNull())
        expect(cell(region.querySelector("#thermo-thm_w") as HTMLElement, "Form of the model")).toHaveTextContent("Wilhoit polynomial")
        expect(within(region.querySelector("#thermo-thm_z") as HTMLElement).getByText("mystery_form").tagName).toBe("CODE")
    })

    it("stops at the cap, asking for 200 at a time after the shared first page", async () => {
        const counts = { thermo: 0, statmech: 0, transport: 0, thermoLimits: [] as string[] }
        await open({ endless: true, counts })
        expect(await screen.findByText(/Showing the first 1,000 of 5,000 thermochemistry records\. All in the Thermochemistry tab\./)).toBeVisible()
        expect(counts.thermoLimits).toEqual(["50", "200", "200", "200", "200", "150"])
    })

    it("does not fetch the lists again when a tab opens", async () => {
        const user = userEvent.setup()
        const counts = { thermo: 0, statmech: 0, transport: 0 }
        const region = await open({ counts, transportRecords: [transportRecord] })
        await waitFor(() => expect(rowRefs(region)).toHaveLength(5))
        expect(counts).toEqual({ thermo: 1, statmech: 1, transport: 1 })
        await user.click(screen.getByRole("tab", { name: "Thermochemistry" }))
        await within(await screen.findByRole("tabpanel")).findByText("thm_a1")
        await user.click(screen.getByRole("tab", { name: "Statistical mechanics" }))
        await within(await screen.findByRole("tabpanel")).findAllByText("stm_1")
        await user.click(screen.getByRole("tab", { name: /^Transport/ }))
        await within(await screen.findByRole("tabpanel")).findAllByText("trn_1")
        expect(counts).toEqual({ thermo: 1, statmech: 1, transport: 1 })
    })

    it("lists the versions of the molecule, marking this one, with charge in words", async () => {
        await open()
        const section = (await screen.findByRole("heading", { name: "Other versions of this molecule" })).closest("section") as HTMLElement
        expect(await within(section).findByText("This molecule has 2 versions listed; this page shows one of them.")).toBeVisible()
        expect(section).not.toHaveTextContent("levels of theory behind their values")
        const items = Array.from(section.querySelectorAll(".entry-versions-item"))
        expect(items).toHaveLength(2)
        expect(items[0]).toHaveAttribute("aria-current", "true")
        expect(items[0]).toHaveTextContent("charge 0 · doublet (2) · minimum · ground state (this page)")
        expect(items[1]).toHaveTextContent("excited state")
        expect(items[1]).toHaveTextContent("4 calculations")
        expect(within(items[1] as HTMLElement).getByRole("link")).toHaveAttribute("href", `/species-entries/${otherEntryRef}`)
    })

    it("says how many versions were not listed, as versions, in the singular for one", async () => {
        const species = (counts: Record<string, number>) => ({
            records: [{
                species_ref: speciesRef, canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", formula: "CH3", charge: 0, multiplicity: 2,
                entries: [entrySummary(entryRef, "ground", 10), entrySummary(otherEntryRef, "excited", 4)],
            }],
            request: { hidden_by_default: { counts, include_with: {}, counted: "species_entries" } },
        })
        await open({ species: species({ rejected: 2, deprecated: 1 }) })
        expect(await screen.findByText("Not listed by default: 2 rejected and 1 deprecated versions.")).toBeVisible()
        cleanup()
        resetAllRequestCaches()
        await open({ species: species({ rejected: 1 }) })
        expect(await screen.findByText("Not listed by default: 1 rejected version.")).toBeVisible()
    })

    it("marks this version even when the listing leaves it out, and pluralises", async () => {
        await open({ listing: [entrySummary(otherEntryRef, "excited", 4)] })
        const section = (await screen.findByRole("heading", { name: "Other versions of this molecule" })).closest("section") as HTMLElement
        expect(await within(section).findByText("This molecule has 1 other version listed, plus this one.")).toBeVisible()
        expect(section.querySelectorAll(".entry-versions-item")).toHaveLength(2)
        expect(section.querySelector(".entry-versions-item[aria-current='true']")).toHaveTextContent("(this page)")
        cleanup()
        resetAllRequestCaches()
        await open({ listing: [entrySummary(entryRef, "ground", 4)] })
        await waitFor(() => expect(screen.queryByRole("heading", { name: "Other versions of this molecule" })).not.toBeInTheDocument())
    })

    it("keeps depositor text, and a point group that is not one, out of everything but a depositor note", async () => {
        const planted = plantSentinels(
            { thermo: records(), statmech: [statmech("stm_1")], entries: [entrySummary(entryRef, "ground", 1)] },
            ["note", "species_entry_label"],
        )
        expectPlanted(planted)
        setAt(planted.value, "statmech.0.statmech.point_group", ADVERSARIAL.pointGroup)
        const region = await open({ thermoRecords: planted.value.thermo, statmechRecords: planted.value.statmech, entries: planted.value.entries })
        await waitFor(() => expect(rowRefs(region)).toHaveLength(4))
        await waitFor(() => expect(screen.queryByRole("heading", { name: "Other versions of this molecule" })).not.toBeInTheDocument())
        expect(cell(region.querySelector("#statmech-stm_1") as HTMLElement, "Point group")).toHaveTextContent("Not shown")
        expect(document.body.innerHTML).not.toContain(DEPOSITOR_SENTINEL)
        expectDepositorTextOnlyInNotes()
        expectNoAdversarialText()
    })

    it("tabs through the toolbar to the numbers box and on to the first value link", async () => {
        const user = userEvent.setup()
        const region = await open()
        await waitFor(() => expect(rowRefs(region)).toHaveLength(4))
        const first = within(region).getAllByRole("button", { name: "Status" })[0]
        for (let step = 0; step < 120 && document.activeElement !== first; step += 1) await user.tab()
        expect(first).toHaveFocus()
        for (const name of ["Level of theory", "Electronic structure program", "Statmech program", "Workflow tool", "More filters", "Columns"]) {
            await user.tab()
            if (name === "Columns") {
                // The layout controls follow the filters: group by, collapse, then columns.
                expect(document.activeElement).toHaveAccessibleName("Group by")
                await user.tab()
                expect(document.activeElement).toHaveAccessibleName("Collapse identical records")
                await user.tab()
                // Thermo also offers its unit, one tab stop for the pair.
                expect(document.activeElement).toHaveAccessibleName("kJ/mol, J/mol·K")
                await user.tab()
            }
            expect(document.activeElement).toHaveAccessibleName(new RegExp(`^${name}`))
        }
        await user.tab()
        expect(document.activeElement).toHaveAccessibleName("Comfortable")
        await user.tab()
        expect(within(region).getAllByRole("region", { name: /^Table of numbers/ })[0]).toHaveFocus()
        await user.tab()
        // The sortable headers come before the rows, in column order.
        expect(document.activeElement).toHaveClass("record-table-sort")
        const link = within(region).getByRole("link", { name: "Source: Thermo record 1" })
        for (let step = 0; step < 20 && document.activeElement !== link; step += 1) await user.tab()
        expect(link).toHaveFocus()
        await user.tab()
        const value = region.querySelector(".value-link") as HTMLElement
        expect(value).toHaveFocus()
        expect(value).toHaveTextContent("143.90")
    })
})

describe("molecule page: filters, sort and the method cell", () => {
    const orca = { software_release_ref: "s_orca", software: "ORCA", version: "6.0.0" }
    const tied = (ref: string) => ({
        ...thermo(ref, lotB, 12.5, ensemble),
        levels: { geometry: lotA, frequency: lotA, energy: lotB, energy_source: "sp" },
        calculation_settings: [
            { role: "geometry", calculation_ref: "calc_opt", calculation_type: "opt" },
            { role: "energy", calculation_ref: "calc_sp", calculation_type: "sp" },
        ],
        provenance: {
            primary_calculation: { calculation_ref: "calc_sp", calculation_type: "sp", geometry_validation_status: "ok", scf_stability_status: "ok", software: orca },
            software_release: { software_release_ref: "srel", software: "Arkane", version: "4.0.0" },
            workflow_tool_release: { workflow_tool_release_ref: "w", workflow_tool: "ARC", version: "1.1.0" },
        },
    })
    const search = () => window.location.search
    const toolbarCount = (region: HTMLElement) => region.querySelectorAll(".record-table-filter").length

    it("ties the program to the role it ran in: ORCA on the energy level, nothing invented for the geometry, Arkane and ARC after the separator", async () => {
        const user = userEvent.setup()
        const region = await open({ thermoRecords: [tied("thm_o")], statmechRecords: [] })
        await waitFor(() => expect(rowRefs(region)).toEqual(["thermo-thm_o"]))
        const method = region.querySelector("#thermo-thm_o .record-table-method") as HTMLElement
        expect(method.querySelector(".method-cell-levels")).toHaveTextContent("ccsdt/ccpvtz // wb97xd/def2tzvp")
        expect(method.querySelector(".method-cell-programs")?.textContent).toBe("ORCA 6 │ Arkane 4 · ARC 1")
        expect(method.querySelector(".method-cell-levels")).not.toHaveTextContent("ORCA")
        await user.click(within(method).getByRole("button", { name: /^Method of Thermo record:/ }))
        const details = within(region).getByRole("group", { name: "Method of Thermo record" })
        expect(within(details).getByRole("row", { name: /^Energy/ })).toHaveTextContent("ORCA 6.0.0")
        expect(within(details).getByRole("row", { name: /^Geometry/ })).toHaveTextContent("program not on this record")
        expect(within(details).getByRole("link", { name: "Single-point calculation" })).toHaveAttribute("href", "/calculations/calc_sp")
    })

    it("takes per-role programs from the record's own levels when the archive sends them, with no code change", async () => {
        const record = { ...tied("thm_p"), levels: { geometry: lotA, frequency: lotA, energy: lotB, energy_source: "sp", geometry_software_release: { software_release_ref: "s_g", software: "Gaussian", version: "16" }, frequency_software_release: { software_release_ref: "s_g", software: "Gaussian", version: "16" } } }
        const region = await open({ thermoRecords: [record], statmechRecords: [] })
        await waitFor(() => expect(rowRefs(region)).toEqual(["thermo-thm_p"]))
        expect(region.querySelector("#thermo-thm_p .method-cell-programs")?.textContent).toBe("ORCA 6 · Gaussian 16 │ Arkane 4 · ARC 1")
    })

    it("puts a filter toolbar above the thermo, statmech and transport tables, each under its own keys", async () => {
        const user = userEvent.setup()
        const region = await open({ transportRecords: [transportRecord] })
        await waitFor(() => expect(rowRefs(region)).toHaveLength(5))
        expect(toolbarCount(region)).toBe(3)
        const transport = region.querySelector("#transport-trn_1")?.closest(".entry-numbers-kind-block") as HTMLElement
        for (const name of ["Status", "Level of theory", "Electronic structure program", "Workflow tool", "More filters"]) expect(within(transport).getByRole("button", { name })).toBeVisible()
        // No transport record here names a program that built it, so that filter is not offered.
        expect(within(transport).queryByRole("button", { name: "Statmech program" })).toBeNull()
        expect(within(transport).queryByRole("button", { name: /^Program version/ })).toBeNull()
        expect(transport.querySelectorAll(".record-table-sort").length).toBeGreaterThan(0)
        // A level is listed once whatever calculation role it served, and the menu offers no role switch.
        await user.click(within(transport).getByRole("button", { name: "Level of theory" }))
        expect(within(within(transport).getByRole("group", { name: "Level of theory filter" })).queryByRole("radio")).toBeNull()
        await user.click(within(transport).getByRole("checkbox", { name: /^ccsdt\/ccpvtz \(1\)/ }))
        expect(new URLSearchParams(search()).getAll("transport.level")).toEqual(["ccsdt/ccpvtz"])
    })

    it("leaves the URL clean with no table parameter, and keeps the archive's order", async () => {
        const region = await open()
        await waitFor(() => expect(rowRefs(region)).toEqual(["thermo-thm_a1", "thermo-thm_b1", "thermo-thm_a2", "statmech-stm_1"]))
        expect(search()).not.toMatch(/thermo\.|statmech\./)
        expect(document.querySelector(".entry-numbers .order-note")).toHaveTextContent("This order is not a recommendation.")
    })

    it("restores a filtered view from the link: one of three records, a chip, and the other table untouched", async () => {
        const region = await open({}, "?thermo.level=lot_b")
        await waitFor(() => expect(rowRefs(region)).toEqual(["thermo-thm_b1", "statmech-stm_1"]))
        expect(region.querySelector(".record-table-summary")).toHaveTextContent("Showing 1 of 3 records")
        expect(within(region).getByRole("button", { name: /^Remove filter Level of theory: ccsdt\/ccpvtz$/ })).toBeVisible()
        expect(new URLSearchParams(search()).getAll("thermo.level")).toEqual(["ccsdt/ccpvtz"])
    })

    it("reads an older link that named a level and a step as the level, and rewrites the address to one token", async () => {
        const region = await open({}, "?thermo.level=lot_b.geometry&thermo.level=lot_b.energy")
        await waitFor(() => expect(rowRefs(region)).toEqual(["thermo-thm_b1", "statmech-stm_1"]))
        expect(within(region).getByRole("button", { name: /^Remove filter Level of theory: ccsdt\/ccpvtz$/ })).toBeVisible()
        expect(new URLSearchParams(search()).getAll("thermo.level")).toEqual(["ccsdt/ccpvtz"])
        expect(within(region).queryByText(/no longer applies/)).toBeNull()
    })

    it("keeps a facet panel open while the reader ticks, clicks elsewhere and opens a panel of the other table", async () => {
        const user = userEvent.setup()
        const region = await open()
        await waitFor(() => expect(rowRefs(region)).toHaveLength(4))
        const [thermoBar, statmechBar] = Array.from(region.querySelectorAll<HTMLElement>(".record-table-filter"))
        await user.click(within(thermoBar).getByRole("button", { name: /^Level of theory/ }))
        await user.click(within(thermoBar).getByRole("checkbox", { name: /^ccsdt\/ccpvtz/ }))
        await user.click(document.body)
        await user.click(within(statmechBar).getByRole("button", { name: /^Level of theory/ }))
        expect(within(thermoBar).getByRole("group", { name: "Level of theory filter" })).toBeVisible()
        expect(within(thermoBar).getByRole("checkbox", { name: /^ccsdt\/ccpvtz/ })).toBeChecked()
        expect(within(statmechBar).getByRole("group", { name: "Level of theory filter" })).toBeVisible()
        expect(within(region).getAllByRole("button", { name: /^Remove filter Level of theory: ccsdt\/ccpvtz/ })).toHaveLength(1)
        expect(within(region).queryByRole("radio", { name: "any role" })).toBeNull()
    })

    it("reads an older link that named a program and its role as the program, and drops the role from the address", async () => {
        const record = tied("thm_o")
        const region = await open({ thermoRecords: [record, thermo("thm_x", lotA, 1, ensemble)], statmechRecords: [] }, "?thermo.program=ORCA&thermo.program.role=energy&conformer=cg_1")
        await waitFor(() => expect(rowRefs(region)).toEqual(["thermo-thm_o"]))
        expect(within(region).getByRole("button", { name: "Remove filter Electronic structure program: ORCA" })).toBeVisible()
        expect(search()).toBe("?conformer=cg_1&thermo.program=ORCA")
        expect(within(region).queryByText(/no longer applies/)).toBeNull()
    })

    it("reads an older link to the program that built the record as the Statmech program, in the address and as a chip", async () => {
        const record = tied("thm_o")
        const region = await open({ thermoRecords: [record, thermo("thm_x", lotA, 1, ensemble)], statmechRecords: [] }, "?thermo.program=srel&conformer=cg_1")
        await waitFor(() => expect(search()).toContain("thermo.fitting=Arkane"))
        expect(search()).not.toContain("thermo.program=")
        expect(await within(region).findByRole("button", { name: "Remove filter Statmech program: Arkane" })).toBeVisible()
        expect(within(region).queryByText(/no longer applies/)).toBeNull()
    })

    it("counts an older link whose program and role pair does not exist in the note", async () => {
        const region = await open({ thermoRecords: [tied("thm_o")], statmechRecords: [] }, "?thermo.program=ORCA&thermo.program.role=fitting")
        await waitFor(() => expect(rowRefs(region)).toEqual(["thermo-thm_o"]))
        expect(await within(region).findByText("1 setting from the link no longer applies.")).toBeVisible()
        expect(search()).toBe("?conformer=cg_1&selection=default")
    })

    it("keeps the page's own conformer choice when an older link is rewritten", async () => {
        const record = tied("thm_o")
        const region = await open({ thermoRecords: [record, thermo("thm_x", lotA, 1, ensemble)], statmechRecords: [] }, "?thermo.program=ORCA&thermo.program.role=energy")
        await waitFor(() => expect(rowRefs(region)).toEqual(["thermo-thm_o"]))
        await waitFor(() => expect(search()).toContain("conformer=cg_1"))
        expect(search()).toContain("thermo.program=ORCA")
        expect(search()).not.toContain(".role")
    })

    it("removes a role that names no value from the address", async () => {
        const region = await open({ thermoRecords: [tied("thm_o")], statmechRecords: [] }, "?thermo.program.role=fitting")
        await waitFor(() => expect(rowRefs(region)).toEqual(["thermo-thm_o"]))
        await waitFor(() => expect(search()).not.toContain(".role"))
    })

    it("keeps the conformer in the URL when a filter changes, and the two tables do not share keys", async () => {
        const user = userEvent.setup()
        const region = await open({}, "?conformer=cg_1")
        await waitFor(() => expect(rowRefs(region)).toHaveLength(4))
        const [thermoBar, statmechBar] = Array.from(region.querySelectorAll<HTMLElement>(".record-table-filter"))
        await user.click(within(thermoBar).getByRole("button", { name: "Status" }))
        await user.click(within(thermoBar).getByRole("checkbox", { name: /^approved/ }))
        expect(search()).toContain("conformer=cg_1")
        expect(search()).toContain("thermo.status=approved")
        expect(search()).not.toContain("statmech.")
        await user.click(within(statmechBar).getByRole("button", { name: "Status" }))
        await user.click(within(statmechBar).getByRole("checkbox", { name: /^not reviewed/ }))
        expect(search()).toContain("thermo.status=approved")
        expect(search()).toContain("statmech.status=not_reviewed")
        expect(rowRefs(region)).toEqual(["thermo-thm_a2", "statmech-stm_1"])
    })

    it("sorts by a value column from the link, names the sort as the reader's, and never renumbers", async () => {
        const region = await open({}, "?thermo.sort=h298f.desc")
        await waitFor(() => expect(rowRefs(region).filter((id) => id.startsWith("thermo-"))).toEqual(["thermo-thm_a1", "thermo-thm_b1", "thermo-thm_a2"]))
        expect(region).toHaveTextContent("Sorted by you: Enthalpy of formation, 298 K, descending. This is not a recommendation.")
        const names = Array.from(region.querySelectorAll("tbody tr[id^=thermo-] .entry-numbers-record")).map((cell) => cell.textContent)
        expect(names).toEqual(["Thermo record 1", "Thermo record 2", "Thermo record 3"])
    })

    it("drops a value from the link that matches no record, and says so", async () => {
        const region = await open({}, "?thermo.level=lot_gone&conformer=cg_1")
        await waitFor(() => expect(rowRefs(region)).toHaveLength(4))
        expect(await within(region).findByText("1 setting from the link no longer applies.")).toBeVisible()
        expect(search()).not.toContain("thermo.level")
        expect(search()).toContain("conformer=cg_1")
    })
})


describe("molecule page: ranges, grouping and identical records", () => {
    const search = () => window.location.search
    const many = (count: number) => Array.from({ length: count }, (_, index) => thermo(`thm_${index + 1}`, lotA, 143.9, ensemble))
    const block = (region: HTMLElement) => region.querySelector(".entry-numbers-kind-block") as HTMLElement
    const refs = (region: HTMLElement) => rowRefs(region).filter((id) => id.startsWith("thermo-"))
    const open6 = (extra: unknown[] = [], mutate: (records: ReturnType<typeof many>) => void = () => {}, query = "") => {
        const records = many(6)
        mutate(records)
        return open({ thermoRecords: [...records, ...extra], statmechRecords: [] }, query)
    }

    it("shows six identical records as one row naming its count, and the heading still counts every record", async () => {
        const region = await open6([thermo("thm_x", lotB, -12.34, ensemble)])
        await waitFor(() => expect(refs(region)).toEqual(["thermo-thm_x"]))
        const same = region.querySelector("tr.record-table-same") as HTMLElement
        expect(same.querySelector("th")).toHaveTextContent("6 identical records")
        expect(same.querySelector("th")).toHaveTextContent("Thermo records 1 to 6")
        expect(block(region).querySelector(".entry-numbers-count")).toHaveTextContent("7 records")
    })

    it("opens to the six members under their own names and ids, with their own value links, and closes again", async () => {
        const user = userEvent.setup()
        const region = await open6()
        const toggle = await within(region).findByRole("button", { name: "6 identical records" })
        await user.click(toggle)
        expect(toggle).toHaveAttribute("aria-expanded", "true")
        expect(refs(region)).toEqual(["thermo-thm_1", "thermo-thm_2", "thermo-thm_3", "thermo-thm_4", "thermo-thm_5", "thermo-thm_6"])
        const names = Array.from(region.querySelectorAll("tbody tr[id^=thermo-] .entry-numbers-record")).map((cell) => cell.textContent)
        expect(names).toEqual(["Thermo record 1", "Thermo record 2", "Thermo record 3", "Thermo record 4", "Thermo record 5", "Thermo record 6"])
        for (const link of within(region).getAllByRole("link", { name: /^Source: Thermo record \d$/ })) expect(link.getAttribute("href")).toMatch(/#thermo-heading-thm_\d$/)
        await user.click(toggle)
        expect(refs(region)).toEqual([])
    })

    it("does not collapse the same six when one differs only in the fitting program's version", async () => {
        const region = await open6([], (records) => {
            records[5] = { ...records[5], provenance: { ...records[5].provenance, software_release: { software_release_ref: "srel", software: "Arkane", version: "2.0.0" } } }
        })
        await waitFor(() => expect(refs(region).length).toBeGreaterThan(0))
        expect(region.querySelector("tr.record-table-same th")).toHaveTextContent("5 identical records")
        expect(refs(region)).toEqual(["thermo-thm_6"])
    })

    it("expands the group and focuses the row when the address names a collapsed member", async () => {
        const region = await open6([], () => {}, "#thermo-thm_3")
        await waitFor(() => expect(refs(region)).toContain("thermo-thm_3"))
        await waitFor(() => expect(document.activeElement?.id).toBe("thermo-thm_3"))
    })

    it("lists every record again when collapsing is turned off, through thermo.identical=show", async () => {
        const user = userEvent.setup()
        const region = await open6()
        await within(region).findByRole("button", { name: "6 identical records" })
        await user.click(within(region).getByRole("checkbox", { name: "Collapse identical records" }))
        expect(search()).toContain("thermo.identical=show")
        expect(refs(region)).toHaveLength(6)
        await user.click(within(region).getByRole("checkbox", { name: "Collapse identical records" }))
        expect(search()).not.toContain("identical")
    })

    it("groups by level in the catalogue's spelling when the archive sends its names, with a count and a range per group", async () => {
        const named = { ...lotA, method_name: "ωB97X-D", basis_name: "def2-TZVP" }
        const region = await open({ thermoRecords: [thermo("thm_a1", named, 143.9, ensemble), thermo("thm_a2", named, 150.2, ensemble, "approved"), thermo("thm_b1", lotB, -12.34, ensemble)], statmechRecords: [] }, "?thermo.group=level")
        await waitFor(() => expect(refs(region)).toHaveLength(3))
        const titles = Array.from(region.querySelectorAll("th[scope=rowgroup]")).map((cell) => (cell.textContent ?? "").replace(/^[▾▸]/, ""))
        expect(titles).toEqual(["ωB97X-D/def2-TZVP · 2 records", "ccsdt/ccpvtz · 1 record"])
        expect(region.querySelector("tr.record-table-group-range")).toHaveTextContent("143.90 to 150.20")
    })

    it("keeps group order when the reader sorts, and sorts inside a group", async () => {
        const region = await open({ thermoRecords: [thermo("thm_a1", lotA, 143.9, ensemble), thermo("thm_b1", lotB, -12.34, ensemble), thermo("thm_a2", lotA, 150.2, ensemble, "approved")], statmechRecords: [] }, "?thermo.group=level&thermo.sort=h298f.desc")
        await waitFor(() => expect(refs(region)).toHaveLength(3))
        expect(refs(region)).toEqual(["thermo-thm_a2", "thermo-thm_a1", "thermo-thm_b1"])
        const titles = Array.from(region.querySelectorAll("th[scope=rowgroup]")).map((cell) => cell.textContent ?? "")
        expect(titles[0]).toContain("wb97xd/def2tzvp")
    })

    it("filters by a range from the link: one of three records with its chip, and the zero-result state keeps the toolbar", async () => {
        const region = await open({}, "?thermo.h298f=..0")
        await waitFor(() => expect(refs(region)).toEqual(["thermo-thm_b1"]))
        expect(region.querySelector(".record-table-summary")).toHaveTextContent("Showing 1 of 3 records")
        expect(within(region).getByRole("button", { name: "Remove filter Enthalpy of formation, 298 K: at most 0 kJ/mol" })).toBeVisible()
        cleanup()
        resetAllRequestCaches()
        const empty = await open({}, "?thermo.h298f=1000..")
        await waitFor(() => expect(within(empty).getByText("No record matches these filters.")).toBeVisible())
        expect(within(empty).getAllByRole("button", { name: "Status" })[0]).toBeVisible()
    })

    it("filters by the temperature range a record covers", async () => {
        const region = await open({}, "?thermo.t=2500")
        await waitFor(() => expect(within(region).getByText("No record matches these filters.")).toBeVisible())
        cleanup()
        resetAllRequestCaches()
        const inside = await open({}, "?thermo.t=1000")
        await waitFor(() => expect(refs(inside)).toHaveLength(3))
    })

    it("hides a column named in the address, and the choice survives a reload of that address", async () => {
        const region = await open({}, "?thermo.cols=-phase")
        await waitFor(() => expect(refs(region)).toHaveLength(3))
        const heads = (root: HTMLElement) => Array.from(block(root).querySelectorAll("thead th")).map((head) => head.textContent)
        expect(heads(region)).not.toContain("Phase")
        expect(search()).toContain("thermo.cols=-phase")
        cleanup()
        resetAllRequestCaches()
        render(<App />)
        const again = await screen.findByRole("region", { name: "Numbers for this entry" })
        await waitFor(() => expect(refs(again)).toHaveLength(3))
        expect(heads(again)).not.toContain("Phase")
    })

    it("converts to kcal from the link and names the conversion", async () => {
        const region = await open({}, "?thermo.unit=kcal")
        await waitFor(() => expect(refs(region)).toHaveLength(3))
        expect(within(region).getByText("34.39")).toBeVisible()
        expect(within(region).getByText("Converted from kJ/mol and J/mol·K for display; each record's details give the deposited values.")).toBeVisible()
    })

    it("keeps transport's keys apart from thermo's and statmech's", async () => {
        const user = userEvent.setup()
        const region = await open({ transportRecords: [transportRecord] }, "?thermo.group=level&conformer=cg_1")
        await waitFor(() => expect(rowRefs(region)).toHaveLength(5))
        const transport = region.querySelector("#transport-trn_1")?.closest(".entry-numbers-kind-block") as HTMLElement
        await user.selectOptions(within(transport).getByLabelText("Group by"), "Programs")
        expect(search()).toContain("transport.group=programs")
        expect(search()).toContain("thermo.group=level")
        expect(search()).toContain("conformer=cg_1")
    })
})
