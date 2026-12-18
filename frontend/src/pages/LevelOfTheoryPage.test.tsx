import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, within, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import LevelOfTheoryPage from "./LevelOfTheoryPage"
import { expectNoDepositorText, expectPlanted, plantSentinels } from "../test/depositorSentinel"
import { titleHasKind } from "../test/routeTitleKinds"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup() })
afterAll(() => server.close())

function page(ref = "lot_b3lyp") {
    return render(
        <MemoryRouter initialEntries={[`/methods/${ref}`]}>
            <Routes>
                <Route path="/methods/:lotRef" element={<LevelOfTheoryPage />} />
            </Routes>
        </MemoryRouter>,
    )
}

const ATOM_ELEMENTS = ["H", "C", "N", "O", "F", "S", "Cl", "Br"]
const BOND_KEYS = [
    "C-H", "C-C", "C=C", "C#C", "C-N", "C=N", "C#N", "C-O", "C=O", "C-F", "C-S", "C=S", "C-Cl", "C-Br",
    "H-H", "H-N", "H-O", "N-N", "N=N", "N#N", "N-O", "N=O", "O-O", "O=O", "O-S", "O=S",
    "S-S", "S=S", "F-F", "Cl-Cl", "Br-Br", "F-Cl", "F-Br", "Cl-Br",
    "C-Cl2", "C-Br2", "N-S", "N-F", "N-Cl", "N-Br", "O-F", "O-Cl", "O-Br", "S-F", "S-Cl", "S-Br",
].slice(0, 45)

function atomCorrections() {
    return ATOM_ELEMENTS.map((el, i) => ({ correction_kind: "atom", target: el, value: -1.0 * (i + 1), component_kind: null }))
}

function bondCorrections() {
    return BOND_KEYS.map((key, i) => ({ correction_kind: "bond", target: key, value: 0.1 * (i + 1), component_kind: null }))
}

function baseRecord(overrides: Record<string, unknown> = {}) {
    return {
        level_of_theory: {
            level_of_theory_ref: "lot_b3lyp",
            method: "b3lyp",
            basis: "def2tzvp",
            aux_basis: null,
            cabs_basis: null,
            dispersion: null,
            solvent: null,
            solvent_model: null,
            spin_treatment: null,
            lot_hash: "hash-b3lyp",
            created_at: "2026-07-21T11:59:29Z",
        },
        evidence_summary: { calculation_usage_count: 416, has_correction_schemes: true, has_frequency_scale_factors: true, distinct_software_count: 1 },
        available_sections: { has_correction_schemes: true, has_frequency_scale_factors: true, has_used_by: true, has_software: true },
        correction_schemes: [
            {
                energy_correction_scheme: {
                    energy_correction_scheme_ref: "ecs_atom",
                    name: "atom_energy",
                    scheme_kind: "atom_energy",
                    version: null,
                    units: "hartree",
                    note: "Per-species AEC computed by Arkane.",
                    created_at: "2026-07-21T11:59:29Z",
                },
                level_of_theory: null,
                // Fixture shape: empty
                // `software_release_ref` (the row stores a vendor, not a
                // release, to point at), `workflow_tool_release` null.
                software_release: { software_release_ref: "", software: "Gaussian", version: null },
                workflow_tool_release: null,
                literature: null,
                evidence_summary: { atom_param_count: 8, bond_param_count: 0, component_param_count: 0, has_corrections: true, applied_usage_count: 82, has_applied_usage: true, has_literature_source: false },
                available_sections: { has_corrections: true, has_used_by: true, has_literature: false },
                corrections: atomCorrections(),
            },
            {
                energy_correction_scheme: {
                    energy_correction_scheme_ref: "ecs_bond",
                    name: "bac_petersson",
                    scheme_kind: "bac_petersson",
                    version: null,
                    units: "kcal_mol",
                    note: "Per-species BAC computed by Arkane (bac_type=p).",
                    created_at: "2026-07-21T11:59:29Z",
                },
                level_of_theory: null,
                software_release: { software_release_ref: "", software: "Gaussian", version: null },
                workflow_tool_release: null,
                literature: null,
                evidence_summary: { atom_param_count: 0, bond_param_count: 45, component_param_count: 0, has_corrections: true, applied_usage_count: 82, has_applied_usage: true, has_literature_source: false },
                available_sections: { has_corrections: true, has_used_by: true, has_literature: false },
                corrections: bondCorrections(),
            },
        ],
        frequency_scale_factors: [
            {
                scale_kind: "fundamental",
                value: 0.999,
                frequency_scale_factor_count: 10,
                frequency_scale_factors: Array.from({ length: 10 }, (_, i) => ({
                    frequency_scale_factor_ref: `fsf_${i}`,
                    software_release: { software_release_ref: "", software: "Gaussian", version: null },
                    workflow_tool_release: { workflow_tool_release_ref: `wfr_${i}`, workflow_tool: "ARC", version: "1.1.0" },
                    source_literature_ref: null,
                })),
            },
        ],
        used_by: [{ calculation_ref: "calc_one", calculation_id: null, endpoint: "/api/v1/scientific/calculations/calc_one", type: "opt", record_type: "species_entry", record_ref: "spe_one", record_endpoint: "/api/v1/scientific/species-entries/spe_one" }],
        software: { software: [{ software: "Gaussian", version: "16", calculation_count: 416 }], workflow_tools: [{ workflow_tool: "ARC", version: "1.1.0", calculation_count: 416 }] },
        ...overrides,
    }
}

function mockResponse(record: Record<string, unknown>) {
    return { request: { include: [] }, review_summary: { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }, record }
}

describe("LevelOfTheoryPage: the real per-LOT record page", () => {
    it("renders identity, software, and full correction-scheme parameter tables -- not summarised or truncated", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord()))))
        const user = userEvent.setup()
        page()
        expect(await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })).toBeVisible()
        await waitFor(() => expect(titleHasKind(document.title, "/methods/:ref")).toBe(true))
        const softwareTable = screen.getByRole("table", { name: "Software and workflow tools observed at this level of theory" })
        expect(within(softwareTable).getByText("Gaussian")).toBeVisible()

        // Each scheme is its own collapsible box -- opened here via its own summary,
        // exactly as a reader would, before asserting the full table
        // underneath is intact and not summarised.
        await user.click(screen.getByText("Atom-energy correction").closest("summary") as HTMLElement)
        await user.click(screen.getByText("Petersson bond-additivity correction").closest("summary") as HTMLElement)

        const atomTable = screen.getByRole("table", { name: "Element correction parameters" })
        expect(within(atomTable).getAllByRole("row")).toHaveLength(1 + 8) // header + 8 elements
        expect(within(atomTable).getByText("Br")).toBeVisible()

        const bondTable = screen.getByRole("table", { name: "Bond correction parameters" })
        expect(within(bondTable).getAllByRole("row")).toHaveLength(1 + 45) // header + 45 bonds
    })

    /**
     * Each scheme is its own collapsible `<details>` box titled by its
     * kind PLUS its software -- never the depositor's own free-text
     * `energy_correction_scheme.name` (constructed here as something a
     * controlled-vocabulary label could never produce, same technique
     * `CorrectionSchemePage.test.tsx`'s own mutation-table test uses, so a
     * regression that reverts to `name` is unambiguous).
     *
     * Mutation check: title a box from the depositor `name` --
     * `git stash` the fix, this test fails because "Bob's atom energy
     * hack" appears on the page (or the software-titled query below finds
     * nothing).
     */
    it("titles each correction-scheme box by its kind and its software, never the depositor's free-text name", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord({
            correction_schemes: [
                { ...baseRecord().correction_schemes[0], energy_correction_scheme: { ...baseRecord().correction_schemes[0].energy_correction_scheme, name: "Bob's atom energy hack" } },
                baseRecord().correction_schemes[1],
            ],
        })))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        expect(screen.getByText("Atom-energy correction")).toBeVisible()
        expect(screen.getAllByText("Gaussian").length).toBeGreaterThan(0)
        expect(screen.queryByText("Bob's atom energy hack")).not.toBeInTheDocument()
    })

    /**
     * Mutation check: drop the roll-up from the collapsed summary.
     * Each box's `<summary>` carries a true parameter-count roll-up
     * (`schemeParameterRollup`, computed from the same `evidence_summary`
     * counts the open table itself renders from) alongside its title, so
     * a reader who never opens a box still learns how much is in it --
     * the exact defect `EvidenceChecklist.tsx`'s own docstring documents
     * fixing elsewhere on this app (a collapsed card answering "6 rows"
     * when the real figure was 4). Both boxes are collapsed by default
     * (never `open`), and the roll-up is present regardless.
     */
    it("carries a true parameter-count roll-up in each box's collapsed summary", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord()))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        const atomBox = screen.getByText("Atom-energy correction").closest("details") as HTMLDetailsElement
        const bondBox = screen.getByText("Petersson bond-additivity correction").closest("details") as HTMLDetailsElement
        expect(atomBox).not.toHaveAttribute("open")
        expect(bondBox).not.toHaveAttribute("open")
        expect(within(atomBox).getByText("8 parameters")).toBeVisible()
        expect(within(bondBox).getByText("45 parameters")).toBeVisible()
    })

    /**
     * A level of theory whose software could not resolve to one vendor
     * (the backfill leaves `software_id` null in exactly this case) still
     * gets a titled, openable box -- falling back to text that reads as
     * an archive-side absence, styled through the muted pill (same
     * present/absent tone split `EvidenceChecklist.tsx` uses), never
     * blank and never the depositor's `name`.
     */
    it("falls back to a muted 'software not recorded' badge, never blank or the depositor name, when software is absent", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord({
            correction_schemes: [
                { ...baseRecord().correction_schemes[0], software_release: null },
                baseRecord().correction_schemes[1],
            ],
        })))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        const badge = screen.getByText("software not recorded")
        expect(badge).toBeVisible()
        expect(badge).toHaveClass("value-pill--muted")
    })

    /**
     * Mutation check: absence wording: "no scheme deposited" is a
     * fact about the archive, never rendered as "not applicable" (a claim
     * about chemistry this archive cannot make). Constructed fixture: a
     * LOT with `correction_schemes: []` and `has_correction_schemes:
     * false` -- the wb97xd/CCSD(T)-F12 shape.
     */
    it("states a missing correction scheme as a plain archive-side absence, never 'not applicable'", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord({
            evidence_summary: { calculation_usage_count: 78, has_correction_schemes: false, has_frequency_scale_factors: true, distinct_software_count: 1 },
            available_sections: { has_correction_schemes: false, has_frequency_scale_factors: true, has_used_by: true, has_software: true },
            correction_schemes: [],
        })))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        expect(screen.getByText(/^Not deposited: Atom-energy correction, Petersson bond-additivity correction, Melius/)).toBeVisible()
        expect(screen.queryByText(/not applicable/i)).not.toBeInTheDocument()
    })

    it("states a missing frequency scale factor as a plain archive-side absence", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord({
            evidence_summary: { calculation_usage_count: 39, has_correction_schemes: false, has_frequency_scale_factors: false, distinct_software_count: 1 },
            available_sections: { has_correction_schemes: false, has_frequency_scale_factors: false, has_used_by: true, has_software: true },
            correction_schemes: [],
            frequency_scale_factors: [],
        })))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        expect(screen.getByText("No frequency scale factor is deposited for this level of theory.")).toBeVisible()
        expect(screen.queryByText(/not applicable/i)).not.toBeInTheDocument()
    })

    /**
     * Mutation check: frequency-scale-factor dedup. 10
     * distinct `frequency_scale_factor_ref`s that all evaluate to the same
     * `(fundamental, 0.999)` render as ONE visible value with a disclosure
     * listing the 10 refs -- never 10 visible value rows. This test counts
     * the rendered value nodes directly, so removing the dedup step fails it.
     */
    it("renders 10 near-duplicate frequency-scale-factor rows as ONE visible value with a provenance disclosure", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord()))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        // Exactly one rendered "0.999" value node -- the mutation this
        // guards against is a build that renders 10 separate value rows
        // (one per underlying `frequency_scale_factor_ref`) instead of one
        // value with a provenance disclosure underneath it.
        expect(screen.getAllByText("0.999")).toHaveLength(1)
        const disclosure = screen.getByText("Provenance").closest("details") as HTMLDetailsElement
        expect(disclosure).not.toBeNull()
        expect(disclosure).not.toHaveAttribute("open") // collapsed by default, not shown open on first paint
        expect(within(disclosure).getByText("Provenance").closest("summary")).toHaveTextContent("Provenance (10)")
        // The 10 distinct underlying refs are still all present in the
        // document (inside the disclosure body) -- never collapsed away,
        // only demoted behind the closed `<details>`.
        const refLinks = within(disclosure).getAllByRole("link", { name: /^Scheme: Frequency scale factor \d+$/ })
        expect(refLinks).toHaveLength(10)
        expect(refLinks[0]).toHaveAccessibleName("Scheme: Frequency scale factor 1")
        expect(refLinks[0]).toHaveAttribute("href", "/methods/frequency-scale-factors/fsf_0")
        expect(disclosure.textContent).not.toContain("fsf_")
    })

    it("links each correction scheme, by words, into its standalone /methods/schemes/:ecsRef page", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord()))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        const links = screen.getAllByRole("link", { name: "Scheme: Energy-correction scheme" })
        expect(links.length).toBeGreaterThan(0)
        expect(links[0]).toHaveAttribute("href", "/methods/schemes/ecs_atom")
    })

    /**
     * With two schemes of one kind, changing the software & version changes
     * the AEC and BAC shown, rather than stacking expanding tables. Two `atom_energy` schemes on different software
     * releases must render as ONE section with a control, not two boxes of
     * the same kind side by side -- and picking the second option must
     * swap which scheme's parameter table is shown. The lone `bac_petersson`
     * scheme in the same fixture must stay control-free, so the control
     * appears only where there is a choice. Rendering every scheme as its own
     * box would fail the "exactly one 'Atom-energy correction' heading" check.
     */
    it("groups two schemes of the same kind into one section with a software control that swaps the rendered parameter table", async () => {
        const base = baseRecord()
        const gaussianScheme = {
            ...base.correction_schemes[0],
            software_release: { software_release_ref: "swr_g16", software: "Gaussian", version: "16" },
        }
        const orcaScheme = {
            ...base.correction_schemes[0],
            energy_correction_scheme: { ...base.correction_schemes[0].energy_correction_scheme, energy_correction_scheme_ref: "ecs_atom_orca" },
            software_release: { software_release_ref: "swr_orca6", software: "ORCA", version: "6" },
            evidence_summary: { ...base.correction_schemes[0].evidence_summary, atom_param_count: 3, applied_usage_count: 12 },
            corrections: atomCorrections().slice(0, 3),
        }
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord({
            correction_schemes: [gaussianScheme, orcaScheme, base.correction_schemes[1]],
        })))))
        const user = userEvent.setup()
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })

        // Exactly ONE "Atom-energy correction" box, not two.
        expect(screen.getAllByText("Atom-energy correction")).toHaveLength(1)

        // The atom_energy kind gets a control; the single-scheme
        // bac_petersson kind does not.
        const combos = screen.getAllByRole("combobox")
        expect(combos).toHaveLength(1)
        const select = combos[0] as HTMLSelectElement
        expect(within(select).getByRole("option", { name: /Gaussian 16/ })).toBeInTheDocument()
        expect(within(select).getByRole("option", { name: /ORCA 6/ })).toBeInTheDocument()

        // Gaussian is selected first (fixture order) -- its version shows
        // in the title pill (`.value-pill`, distinct from the SAME text
        // appearing in the control's own `<option>`), and opening the box
        // shows its own 8-row table.
        expect(screen.getByText("Gaussian 16", { selector: ".value-pill" })).toBeVisible()
        // ... and the page says that is only because it is listed first, until the reader chooses.
        expect(screen.getByText(/2 schemes of this kind are deposited\. The first listed is shown until you choose one; it is not preferred/)).toBeVisible()
        await user.click(screen.getByText("Atom-energy correction").closest("summary") as HTMLElement)
        expect(within(screen.getByRole("table", { name: "Element correction parameters" })).getAllByRole("row")).toHaveLength(1 + 8)

        // Switching the control swaps the box's own content -- title pill
        // AND parameter table both flip to ORCA's, never both shown at once.
        await user.selectOptions(select, "ecs_atom_orca")
        expect(screen.queryByText(/is shown until you choose one/)).not.toBeInTheDocument()
        expect(screen.queryByText("Gaussian 16", { selector: ".value-pill" })).not.toBeInTheDocument()
        expect(screen.getByText("ORCA 6", { selector: ".value-pill" })).toBeVisible()
        await user.click(screen.getByText("Atom-energy correction").closest("summary") as HTMLElement)
        expect(within(screen.getByRole("table", { name: "Element correction parameters" })).getAllByRole("row")).toHaveLength(1 + 3)
    })

    it("opens a correction scheme and switches between schemes of one kind with the keyboard alone", async () => {
        const base = baseRecord()
        const gaussianScheme = {
            ...base.correction_schemes[0],
            software_release: { software_release_ref: "swr_g16", software: "Gaussian", version: "16" },
        }
        const orcaScheme = {
            ...base.correction_schemes[0],
            energy_correction_scheme: { ...base.correction_schemes[0].energy_correction_scheme, energy_correction_scheme_ref: "ecs_atom_orca" },
            software_release: { software_release_ref: "swr_orca6", software: "ORCA", version: "6" },
            corrections: atomCorrections().slice(0, 3),
        }
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord({
            correction_schemes: [gaussianScheme, orcaScheme],
        })))))
        const user = userEvent.setup()
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })

        const select = screen.getByRole("combobox", { name: "Software" })
        let guard = 0
        while (document.activeElement !== select && guard++ < 60) await user.tab()
        expect(select).toHaveFocus()
        await user.selectOptions(select, "ecs_atom_orca")
        expect(screen.getByText("ORCA 6", { selector: ".value-pill" })).toBeVisible()
        const summary = screen.getByText("Atom-energy correction").closest("summary") as HTMLElement
        guard = 0
        while (document.activeElement !== summary && guard++ < 20) await user.tab()
        expect(summary).toHaveFocus()
        await user.keyboard("{Enter}")
        expect(within(screen.getByRole("table", { name: "Element correction parameters" })).getAllByRole("row")).toHaveLength(1 + 3)
    })

    /**
     * A versioned release's version reaches the box title.
     */
    it("shows a versioned release's version in the correction-scheme box title", async () => {
        const base = baseRecord()
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord({
            correction_schemes: [
                { ...base.correction_schemes[0], software_release: { software_release_ref: "swr_g16", software: "Gaussian", version: "16" } },
                base.correction_schemes[1],
            ],
        })))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        expect(screen.getByText("Gaussian 16")).toBeVisible()
    })

    /**
     * A release with no version renders the program name alone, never a separate "version not recorded" string.
     */
    it("renders a version-less release as the program name alone, with no 'version not recorded' text", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord()))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        expect(screen.getAllByText("Gaussian").length).toBeGreaterThan(0)
        expect(screen.queryByText(/version not recorded/i)).not.toBeInTheDocument()
    })

    /**
     * The note holds whether or not a scheme's release is recorded, and is phrased as a distinction, never as an absence.
     */
    it("states the distinction between observed software and a correction scheme's own software", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord()))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        expect(screen.getByText("A scheme's software computed its parameters; it is not the software that ran these calculations.")).toBeVisible()
        expect(screen.queryByText(/we don't know|not sure|unknown provenance/i)).not.toBeInTheDocument()
    })

    /**
     * A real `software_release_ref` renders as copyable text,
     * never a link -- `GET /api/v1/software-releases/{id}` 401s
     * anonymously (`require_auth_for_legacy_reads`), so linking it would
     * break for the very reader this page serves.
     */
    it("renders a real software_release_ref as copyable text, never a link", async () => {
        const base = baseRecord()
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord({
            correction_schemes: [
                { ...base.correction_schemes[0], software_release: { software_release_ref: "swr_g16", software: "Gaussian", version: "16" } },
                base.correction_schemes[1],
            ],
        })))))
        const user = userEvent.setup()
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        await user.click(screen.getByText("Atom-energy correction").closest("summary") as HTMLElement)
        const refValue = screen.getByText("swr_g16")
        expect(refValue).toBeVisible()
        expect(refValue.closest("a")).toBeNull()
    })

    it("titles the page and its breadcrumb with the short label, never the server's long one, and lists the qualifiers in the facts and the tab title", async () => {
        const record = baseRecord()
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse({
            ...record,
            level_of_theory: {
                ...record.level_of_theory,
                method: "CCSD(T)",
                basis: "cc-pCVTZ",
                core_treatment: "all_electron",
                label: "CCSD(T)/cc-pCVTZ (core=all_electron)",
            },
        }))))
        page()
        expect(await screen.findByRole("heading", { level: 1, name: "CCSD(T)/cc-pCVTZ" })).toBeInTheDocument()
        const crumb = screen.getByRole("navigation", { name: "Breadcrumb" })
        expect(crumb.querySelector("[aria-current='page']")?.textContent).toBe("CCSD(T)/cc-pCVTZ")
        expect(document.body.textContent).not.toContain("core=all_electron")
        expect(screen.getByText("Core treatment").nextElementSibling).toHaveTextContent("all electron")
        await waitFor(() => expect(document.title).toContain("CCSD(T)/cc-pCVTZ · all electron"))
    })

    it("states the qualifiers under the heading so levels with one method and basis do not read alike, and nothing when there are none", async () => {
        const record = baseRecord()
        const served = (extra: Record<string, unknown>) => server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse({
            ...record, level_of_theory: { ...record.level_of_theory, ...extra },
        }))))
        served({ pno_truncation: "tight", core_treatment: "frozen_core" })
        const first = page()
        const heading = await screen.findByRole("heading", { level: 1, name: "b3lyp/def2tzvp" })
        expect(heading.nextElementSibling).toHaveTextContent(/^frozen core · PNO tight$/)
        expect(first.container.querySelectorAll(".record-identity-subtitle")).toHaveLength(1)
    })

    it("prints no line under the heading when the level states no qualifier", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord()))))
        page()
        await screen.findByRole("heading", { level: 1, name: "b3lyp/def2tzvp" })
        expect(document.querySelector(".record-identity-subtitle")).toBeNull()
    })

    it("tells the calculations at this level apart by visible numbered words", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord({
            used_by: [
                { calculation_ref: "calc_u1", endpoint: "x", type: "opt" },
                { calculation_ref: "calc_u2", endpoint: "x", type: "opt" },
                { calculation_ref: "calc_u3", endpoint: "x", type: "sp" },
            ],
        })))))
        page()
        const table = await screen.findByRole("table", { name: "Calculations at this level of theory" })
        const texts = within(table).getAllByRole("link").filter((link) => link.getAttribute("href")?.startsWith("/calculations/")).map((link) => link.textContent)
        expect(texts).toEqual(["Optimisation 1", "Optimisation 2", "Single-point energy 3"])
        expect(new Set(texts).size).toBe(3)
    })

    it("shows each stated method qualifier, and prints no row for one that is not stated", async () => {
        const record = baseRecord()
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse({
            ...record,
            level_of_theory: {
                ...record.level_of_theory,
                core_treatment: "window",
                relativistic_hamiltonian: "dkh2",
                ri_approximation: "rijcosx",
            },
        }))))
        page()
        expect(await screen.findByText("Relativistic Hamiltonian")).toBeVisible()
        expect(screen.getByText("dkh2")).toBeVisible()
        expect(screen.getByText("RI approximation")).toBeVisible()
        expect(screen.getByText("rijcosx")).toBeVisible()
        expect(screen.getByText("window")).toBeVisible()
        expect(screen.queryByText("PNO truncation")).toBeNull()
        expect(screen.queryByText("Keywords")).toBeNull()
    })

    it("titles the page with method/basis when the payload carries no label", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord()))))
        page()
        expect(await screen.findByRole("heading", { level: 1, name: "b3lyp/def2tzvp" })).toBeInTheDocument()
    })
})

describe("LevelOfTheoryPage -- no depositor-typed text", () => {
    it("prints none of the fields a depositor typed, in text or in any attribute", async () => {
        const planted = plantSentinels(baseRecord(), ["name", "note", "target"])
        expectPlanted(planted)
        const { value } = planted
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(value))))
        const user = userEvent.setup()
        page()
        expect(await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })).toBeVisible()
        await user.click(screen.getByText("Atom-energy correction").closest("summary") as HTMLElement)
        await user.click(screen.getByText("Petersson bond-additivity correction").closest("summary") as HTMLElement)
        // The fixture reached the page: both scheme tables rendered with their rows.
        expect(within(screen.getByRole("table", { name: "Element correction parameters" })).getAllByRole("row")).toHaveLength(9)

        expectNoDepositorText()
    })
})

describe("LevelOfTheoryPage: wording, links and counts", () => {
    it("writes a ZPE scale kind as ZPE and links a multi-record value to its provenance", async () => {
        const base = baseRecord()
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord({
            frequency_scale_factors: [{ ...base.frequency_scale_factors[0], scale_kind: "zpe" }],
        })))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        expect(screen.getByText("ZPE", { selector: ".value-pill" })).toBeVisible()
        expect(screen.getByRole("link", { name: "0.999" })).toHaveAttribute("href", expect.stringContaining("#fsf-provenance-0"))
    })

    it("links a calculation's owner when its type has a page, and states the 50-row cap only for a long list", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord()))))
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        expect(screen.getByRole("link", { name: "species entry" })).toHaveAttribute("href", "/species-entries/spe_one")
        expect(screen.getByText(/calculations; first 50 listed\./)).toBeVisible()
    })

    it("links the applied-to count of a scheme to its applications", async () => {
        server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(baseRecord()))))
        const user = userEvent.setup()
        page()
        await screen.findByRole("heading", { name: "b3lyp/def2tzvp", level: 1 })
        await user.click(screen.getByText("Atom-energy correction").closest("summary") as HTMLElement)
        expect(screen.getAllByRole("link", { name: "82 entries" })[0]).toHaveAttribute("href", expect.stringContaining("#ecs-usage-heading"))
    })
})

describe("LevelOfTheoryPage: its tables are the shared record table", () => {
    const usage = [
        { calculation_ref: "calc_u1", endpoint: "x", type: "opt" },
        { calculation_ref: "calc_u2", endpoint: "x", type: "opt" },
        { calculation_ref: "calc_u3", endpoint: "x", type: "sp" },
    ]
    const serve = (record: Record<string, unknown>) => server.use(http.get("/api/v1/scientific/level-of-theories/lot_b3lyp", () => HttpResponse.json(mockResponse(record))))
    const whole = () => {
        const record = baseRecord({ used_by: usage })
        return { ...record, evidence_summary: { ...record.evidence_summary, calculation_usage_count: 3 } }
    }

    it("filters the observed software and workflow tools by kind", async () => {
        serve(baseRecord())
        const user = userEvent.setup()
        page()
        const table = await screen.findByRole("table", { name: "Software and workflow tools observed at this level of theory" })
        expect(within(table).getByText("Gaussian")).toBeVisible()
        expect(within(table).getByText("ARC")).toBeVisible()
        await user.click(screen.getAllByRole("button", { name: /^Kind/ })[0])
        await user.click(screen.getByRole("checkbox", { name: /^Workflow tool/ }))
        expect(within(table).queryByText("Gaussian")).toBeNull()
        expect(within(table).getByText("ARC")).toBeVisible()
        expect(screen.getByText("Showing 1 of 2 records")).toBeInTheDocument()
    })

    it("offers a type filter on the calculations when the list is whole", async () => {
        serve(whole())
        const user = userEvent.setup()
        page()
        const table = await screen.findByRole("table", { name: "Calculations at this level of theory" })
        expect(within(table).getAllByRole("link").filter((link) => link.getAttribute("href")?.startsWith("/calculations/"))).toHaveLength(3)
        await user.click(screen.getAllByRole("button", { name: /^Type/ })[0])
        await user.click(screen.getByRole("checkbox", { name: /^Single-point/ }))
        expect(within(table).getAllByRole("link").filter((link) => link.getAttribute("href")?.startsWith("/calculations/"))).toHaveLength(1)
    })

    it("offers no filter on a list of calculations shorter than the level's own total", async () => {
        serve(baseRecord({ used_by: usage }))
        page()
        await screen.findByRole("table", { name: "Calculations at this level of theory" })
        expect(screen.queryByRole("button", { name: /^Type/ })).toBeNull()
    })
})
