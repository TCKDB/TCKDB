import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, within, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
// `design-system.css` is normally reached only via `index.css`'s `@import`
// at the top -- the real app loads `index.css` once, globally, in
// `main.tsx`, before any page's own stylesheet. This test renders
// `ReactionEntryPage` in isolation (no `index.css` in its own import
// graph), so `.t-preserve-case`/`.kv-list dt`'s own uppercase rule would
// otherwise be ABSENT from jsdom's stylesheet set entirely -- the
// "computed text-transform is none" guard below needs the real rule
// present to prove anything (an unstyled element's computed value is `""`
// in jsdom, not a meaningful "not uppercase"). Direct import, not
// `index.css` itself, to avoid pulling in that file's own unrelated global
// rules for a test scoped to this one page.
import "../design-system.css"
import ReactionEntryPage from "./ReactionEntryPage"
import { ADVERSARIAL, expectDepositorTextOnlyInNotes, expectNoAdversarialText, expectNoDepositorText, expectPlanted, plantSentinels, setAt } from "../test/depositorSentinel"
import { titleHasKind } from "../test/routeTitleKinds"
import { CALC_REF, restsOnNotApproved, restsOnWithdrawn } from "../test/restsOnFixtures"
import { formatArrheniusValue } from "../domain/kineticsTable"
import { aUnitsWord } from "../domain/kineticsWords"
import { rankingWords, textOf } from "../test/rankingWords"
import { expectNoAxeViolations } from "../test/axe"

const ENTRY_REF = "rxe_test1"
const server = setupServer()

beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.resetHandlers()
    cleanup()
})
afterAll(() => server.close())

function page(ref = ENTRY_REF, suffix = "") {
    return render(
        <MemoryRouter initialEntries={[`/reaction-entries/${ref}${suffix}`]}>
            <Routes>
                <Route path="/reaction-entries/:entryRef" element={<ReactionEntryPage />} />
            </Routes>
        </MemoryRouter>,
    )
}

function mockFull(overrides: Record<string, unknown> = {}) {
    return {
        reaction_entry: {
            reaction_entry_ref: ENTRY_REF,
            deposit_position: 1,
            reaction_ref: "rxn_test1",
            equation: "O + [CH3] = C + [OH]",
            family: "H_Abstraction",
            family_display_name: "Hydrogen Abstraction",
            review: { status: "not_reviewed" },
            atom_maps: [],
        },
        review_summary: { total: 7, not_reviewed: 7, approved: 0, under_review: 0, deprecated: 0, rejected: 0 },
        species: {
            reactants: [
                { species_entry_ref: "spe_water", smiles: "O", formula: "H2O", stoichiometry: 1, participant_index: 0, review: { status: "not_reviewed" } },
                { species_entry_ref: "spe_ch3", smiles: "[CH3]", formula: "CH3", stoichiometry: 1, participant_index: 1, review: { status: "not_reviewed" } },
            ],
            products: [
                { species_entry_ref: "spe_ch4", smiles: "C", formula: "CH4", stoichiometry: 1, participant_index: 0, review: { status: "not_reviewed" } },
                { species_entry_ref: "spe_oh", smiles: "[OH]", formula: "HO", stoichiometry: 1, participant_index: 1, review: { status: "not_reviewed" } },
            ],
        },
        kinetics: [{
            kinetics_ref: "kin_test1",
            scientific_origin: "computed",
            model_kind: "modified_arrhenius",
            review: { status: "not_reviewed" },
            parameters: { A: 3025.44, A_units: "cm3_mol_s", n: 3.11242, Ea_kj_mol: 39.9711 },
            uncertainty: { A_uncertainty: 1.24736, A_uncertainty_kind: "multiplicative", n_uncertainty: 0.0287896, Ea_uncertainty_kj_mol: 0.16464 },
            tunneling_model: "eckart",
            is_third_body: false,
            temperature_coverage: { record_min_k: 300, record_max_k: 3000 },
            evidence_completeness: {
                score: 7, max: 9,
                checklist: {
                    has_source_calculations: true,
                    has_transition_state_entry: true,
                    has_ts_opt_evidence: true,
                    has_ts_freq_evidence: true,
                    has_ts_sp_evidence: true,
                    has_path_search_or_irc_evidence: true,
                    has_uncertainty: true,
                    has_geometry_validation: false,
                    has_scf_stability: false,
                },
            },
            levels: { geometry: { method: "b3lyp", basis: "def2tzvp" }, frequency: { method: "b3lyp", basis: "def2tzvp" }, energy: { method: "b3lyp", basis: "def2tzvp" }, energy_source: "sp" },
            provenance: {
                transition_state_entry_ref: null,
                ts_opt_calculation_ref: null,
                ts_freq_calculation_ref: "calc_freqlink",
                ts_sp_calculation_ref: "calc_splink",
                primary_level_of_theory: { method: "b3lyp", basis: "def2tzvp" },
                primary_software: { software: "Gaussian", version: "16" },
                software_release: { software: "Arkane", version: null },
                workflow_tool_release: { workflow_tool: "ARC", version: "1.1.0" },
                network_kinetics_ref: null,
            },
        }],
        transition_states: [{
            transition_state_ref: "ts_test1",
            transition_state_entry_ref: "tse_test1",
            status: "optimized",
            review: { status: "not_reviewed" },
            evidence_summary: {
                calculation_count: 4, has_opt: true, has_freq: true, has_sp: true, has_irc: true,
                has_path_search: false, has_geometry_validation: false, has_scf_stability: false,
                levels_of_theory: {
                    opt: [{ method: "b3lyp", basis: "def2tzvp" }],
                    freq: [{ method: "b3lyp", basis: "def2tzvp" }],
                    sp: [{ method: "b3lyp", basis: "def2tzvp" }],
                },
            },
            calculations: {
                ts_opt: { calculation_ref: "calc_opt1", type: "opt" },
                ts_freq: { calculation_ref: "calc_freq1", type: "freq" },
                ts_sp: { calculation_ref: "calc_sp1", type: "sp" },
                ts_irc: { calculation_ref: "calc_irc1", type: "irc" },
            },
            dependencies: [
                { parent_calculation_ref: "calc_opt1", child_calculation_ref: "calc_freq1", role: "freq_on" },
                { parent_calculation_ref: "calc_opt1", child_calculation_ref: "calc_sp1", role: "single_point_on" },
                { parent_calculation_ref: "calc_opt1", child_calculation_ref: "calc_irc1", role: "irc_start" },
            ],
        }],
        calculations: [
            { calculation_ref: "calc_opt1", calculation_type: "opt", level_of_theory: { method: "b3lyp", basis: "def2tzvp" }, software: { software: "Gaussian", version: "16" } },
            { calculation_ref: "calc_freq1", calculation_type: "freq", level_of_theory: { method: "b3lyp", basis: "def2tzvp" }, software: { software: "Gaussian", version: "16" } },
            { calculation_ref: "calc_sp1", calculation_type: "sp", level_of_theory: { method: "b3lyp", basis: "def2tzvp" }, software: { software: "Gaussian", version: "16" } },
            { calculation_ref: "calc_irc1", calculation_type: "irc", level_of_theory: { method: "b3lyp", basis: "def2tzvp" }, software: { software: "Gaussian", version: "16" } },
            { calculation_ref: "calc_freqlink", calculation_type: "freq", level_of_theory: { method: "b3lyp", basis: "def2tzvp" }, software: { software: "Gaussian", version: "16" } },
            { calculation_ref: "calc_splink", calculation_type: "sp", level_of_theory: null, software: null },
        ],
        networks: [],
        ...overrides,
    }
}

/** The energy-profile and transition-state reads every entry page makes; a test that needs them overrides these. */
function handleSideReads(profile: object = { request: {}, reaction_entry_ref: ENTRY_REF, profiles: [], unavailable: [], cited_by_kinetics: [] }) {
    server.use(
        http.get(`/api/v1/scientific/reaction-entries/${ENTRY_REF}/energy-profile`, () => HttpResponse.json(profile)),
        http.get("/api/v1/scientific/transition-state-entries/:ref", () => HttpResponse.json({ detail: "not found" }, { status: 404 })),
    )
}

beforeEach(() => handleSideReads())

function handleFull(payload: object) {
    server.use(http.get(`/api/v1/scientific/reaction-entries/${ENTRY_REF}/full`, () => HttpResponse.json(payload)))
}

/**
 * Refs that have no structural reason to repeat -- `spe_`/`net_` -- must
 * appear EXACTLY once outside the References disclosure. `tse_`/`calc_`/
 * `kin_` refs are excluded from the strict count: the approved design
 * (the "dependency-graph child nodes link to /calculations/{ref}" and
 * "SpeciesEntryLink per participant" rules)
 * deliberately re-surfaces a calculation ref in BOTH the "Calculations by
 * stage" table AND the dependency graph that draws the same calculations
 * as nodes -- a real, intentional second mention, not a duplication bug.
 * `kin_` is also in this carve-out (`ArrheniusChart.tsx`): the same
 * kinetics ref legitimately re-surfaces in the chart's own legend chip and
 * its k(T)-table `Disclosure` heading, alongside the record card's own
 * "Kinetics ref" fact -- the SAME "intentional second mention naming what
 * it draws" shape as the calc-ref carve-out, not a duplication bug either.
 * (Both `ArrheniusChart.tsx` nodes fold the ref into a single combined text
 * run -- "series N — kin_…", "k(T) table — kin_…" -- rather than a bare
 * `<code>{ref}</code>` leaf, precisely so `findByText(ref)`'s EXACT-match
 * uniqueness assumption below still resolves to the one card fact; the
 * substring-based count here still (correctly) sees all three mentions.)
 * This fixture keeps spe_/net_ refs collision-free by construction so the
 * strict count is meaningful for those two prefixes.
 */
function occurrencesOutsideRefs(container: HTMLElement, value: string): number {
    const full = container.textContent ?? ""
    const disclosure = container.querySelector(".refs-disclosure")
    const insideRefs = disclosure?.textContent ?? ""
    return (full.split(value).length - 1) - (insideRefs.split(value).length - 1)
}

describe("ReactionEntryPage -- DOM-vs-payload identity", () => {
    it("no spe_ ref in the fixture is printed outside References", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        await waitFor(() => expect(titleHasKind(document.title, "/reaction-entries/:ref")).toBe(true))

        for (const ref of ["spe_water", "spe_ch3", "spe_ch4", "spe_oh"]) {
            expect(occurrencesOutsideRefs(container, ref), `${ref} should not be printed outside References`).toBe(0)
        }
    })

    it("no tse_ or calc_ ref in the fixture is printed outside References", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")

        for (const ref of ["tse_test1", "calc_opt1", "calc_freq1", "calc_sp1", "calc_irc1", "calc_freqlink", "calc_splink"]) {
            expect(occurrencesOutsideRefs(container, ref)).toBe(0)
        }
    })

    // `toBeGreaterThanOrEqual(1)` here would verify nothing that
    // `findByText("kin_test1")` two lines above didn't already establish --
    // `kin_test1` (unlike tse_/calc_, whose multiplicities genuinely vary
    // with how many stages/dependency edges a fixture happens to carry) has
    // an EXACT, known count on this fixture: the kinetics card's own
    // "Kinetics ref" fact, the Arrhenius chart's legend chip
    // ("series 1 — kin_test1"), and the k(T) table's Disclosure heading
    // ("k(T) table — kin_test1") -- three sites, never more, never fewer.
    it("kin_test1 is not printed outside References: the chart legend and the k(T) table read as Record 1", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        expect(occurrencesOutsideRefs(container, "kin_test1")).toBe(0)
        expect(container.textContent).toContain("Record 1")
    })

    it("every A/n/Ea/T value from the kinetics record is present, string-equal to the payload", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const text = container.textContent ?? ""
        for (const value of ["3025.44", "3.11242", "39.9711", "300", "3000"]) {
            expect(text).toContain(value)
        }
    })

    // SCIENTIFIC ERROR regression guard (sweep finding, same class as
    // `ArrheniusChart.test.tsx`'s "s⁻¹"/"log₁₀ k" guards): `.kv-list dt`
    // (design-system.css) uppercases every fact label via
    // `--type-label-transform` -- correct for prose labels elsewhere on
    // this page but not for the Arrhenius parameter names "A"/"n"/"Ea" in
    // `ReactionKineticsSection.tsx`. "n" (the temperature exponent)
    // upper-cased to "N" is the sharpest instance -- a different symbol,
    // not a capitalised version of the same one. A `textContent` assertion
    // cannot see this (the DOM text is still correctly-cased; only the
    // COMPUTED style differs) -- this asserts `getComputedStyle`, per
    // `vite.config.ts`'s `test.css: true`.
    it("computed text-transform is none on the A/n/Ea parameter-name dt's, textContent stays lower-case 'n'", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const kineticsSection = container.querySelector('section[aria-labelledby="kinetics-heading"]')!
        const dts = Array.from(kineticsSection.querySelectorAll("dt")).filter((dt) =>
            ["A", "n", "Ea"].includes(dt.textContent ?? ""),
        )
        expect(dts.map((dt) => dt.textContent)).toEqual(["A", "n", "Ea"])
        for (const dt of dts) {
            expect(getComputedStyle(dt as HTMLElement).textTransform).toBe("none")
        }
    })
})

// The ONE call site wiring `ArrheniusChart`
// into `ReactionKineticsSection.tsx` needs a page-level guard -- removing the
// call would drop the chart from the page entirely, so this test asks the page
// itself for the Arrhenius SVG.
describe("ReactionEntryPage -- the Arrhenius chart actually renders on the page", () => {
    it("the kinetics section contains an Arrhenius plot SVG for a plottable record", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const kineticsSection = container.querySelector('section[aria-labelledby="kinetics-heading"]')!
        const svg = within(kineticsSection as HTMLElement).getByRole("img", { name: /Arrhenius plot/ })
        expect(svg).toBeInTheDocument()
        expect(svg.querySelector("polyline")).not.toBeNull()
    })
})

describe("ReactionEntryPage -- three-state network wording", () => {
    it("[] -- the exact archive-honest sentence", async () => {
        handleFull(mockFull({ networks: [] }))
        page()
        expect(await screen.findByText("No pressure-dependent network in this archive admits this reaction entry.")).toBeVisible()
    })

    it("populated -- a list of networks", async () => {
        handleFull(mockFull({
            networks: [{
                network_ref: "net_test1",
                name: "hydrazine",
                solve_temperature_min_k: 300,
                solve_temperature_max_k: 2000,
                solve_pressure_min_bar: 0.01,
                solve_pressure_max_bar: 100,
                channel_count: 21,
                review: { status: "not_reviewed" },
            }],
        }))
        const { container } = page()
        expect(await screen.findByRole("link", { name: "Network: Pressure-dependent network" })).toBeVisible()
        expect(screen.getAllByText("Pressure-dependent network").length).toBeGreaterThan(0)
        expect(document.body.innerHTML).not.toContain("hydrazine")
        expect(screen.getByText("21")).toBeVisible()
        // The network is a link to its page, read as words; its ref is not printed.
        expect(occurrencesOutsideRefs(container, "net_test1")).toBe(0)
        expect(screen.getByRole("link", { name: "Network: Pressure-dependent network" })).toHaveAttribute("href", "/networks/net_test1")
        expect(container.querySelector('td[data-label="Network"] .copy-button')).toBeNull()
    })

    it("key absent (pre-deployment API) -- section renders nothing until the fallback resolves", async () => {
        const payload = mockFull()
        delete (payload as Record<string, unknown>).networks
        handleFull(payload)
        server.use(http.get("/api/v1/scientific/networks/search", () => HttpResponse.json({
            records: [{
                network: { network_ref: "net_fallback", name: "hydrazine", solve_temperature_min_k: 300, solve_temperature_max_k: 2000, solve_pressure_min_bar: 0.01, solve_pressure_max_bar: 100, review: { status: "not_reviewed" } },
                evidence_summary: { channel_count: 6 },
            }],
        })))
        page()
        await screen.findAllByText("Model kind")
        // The fallback fetch resolves, populating the section.
        expect(await screen.findByRole("link", { name: "Network: Pressure-dependent network" })).toHaveAttribute("href", "/networks/net_fallback")
    })
})

describe("ReactionEntryPage -- network-only kinetics sentence", () => {
    it("kinetics: [] and networks populated -- points at the network instead of rendering channel kinetics", async () => {
        handleFull(mockFull({
            kinetics: [],
            networks: [{
                network_ref: "net_only1",
                name: "hydrazine",
                solve_temperature_min_k: 300,
                solve_temperature_max_k: 2000,
                solve_pressure_min_bar: 0.01,
                solve_pressure_max_bar: 100,
                channel_count: 21,
                review: { status: "not_reviewed" },
            }],
        }))
        page()
        expect(await screen.findByText(/No rate coefficient deposited on this entry/)).toBeVisible()
        expect(screen.getByText("the network below", { selector: "a" })).toBeVisible()
        expect(document.body.textContent).not.toContain("net_only1")
    })

    it("kinetics: [] and several networks -- names every network, and says none is preferred, instead of naming only the first", async () => {
        const network = (ref: string) => ({
            network_ref: ref, name: "hydrazine", solve_temperature_min_k: 300, solve_temperature_max_k: 2000,
            solve_pressure_min_bar: 0.01, solve_pressure_max_bar: 100, channel_count: 21, review: { status: "not_reviewed" },
        })
        handleFull(mockFull({ kinetics: [], networks: [network("net_one"), network("net_two")] }))
        page()
        expect(await screen.findByText(/served by 2 networks, none preferred over another/)).toBeVisible()
        expect([...document.querySelectorAll(".empty-projection a[href=\"#network-heading\"]")].map((anchor) => anchor.textContent)).toEqual(["Network 1", "Network 2"])
        expect(document.body.textContent).not.toMatch(/net_one|net_two/)
    })

    it("kinetics: [] and no network -- the plain archive-absence sentence, not the network-only one", async () => {
        handleFull(mockFull({ kinetics: [], networks: [] }))
        page()
        expect(await screen.findByText("No rate coefficient has been deposited for this reaction entry.")).toBeVisible()
    })
})

// One kinetics record, parameterised by the served `levels` value (or its
// absence, forcing `deriveKineticsLevelsFallback`). `ts_freq_calculation_ref`/
// `ts_sp_calculation_ref` point at `calc_freq1`/`calc_sp1` -- the SAME two
// calc refs `mockFull()`'s default `transition_states[0]` cites via its own
// `freq_on`/`single_point_on` dependency edges (parent `calc_opt1`), so the
// fallback derivation's dependency-edge walk has real, matching evidence to
// resolve `geometry` from -- `ts_opt_calculation_ref: null` is the REAL
// shape (no kinetics role accepts an opt-typed citation directly).
function kineticsRecordFixture(levels: Record<string, unknown> | undefined) {
    return {
        kinetics_ref: "kin_test1",
        scientific_origin: "computed",
        model_kind: "modified_arrhenius",
        review: { status: "not_reviewed" },
        parameters: { A: 3025.44, A_units: "cm3_mol_s", n: 3.11242, Ea_kj_mol: 39.9711 },
        uncertainty: {},
        tunneling_model: "eckart",
        is_third_body: false,
        temperature_coverage: { record_min_k: 300, record_max_k: 3000 },
        evidence_completeness: { score: 7, max: 9, checklist: {} },
        ...(levels !== undefined ? { levels } : {}),
        provenance: {
            transition_state_entry_ref: null,
            ts_opt_calculation_ref: null,
            ts_freq_calculation_ref: "calc_freq1",
            ts_sp_calculation_ref: "calc_sp1",
            primary_level_of_theory: null,
            primary_software: null,
            software_release: null,
            workflow_tool_release: null,
            network_kinetics_ref: null,
        },
    }
}

function productLevelsBlockText(container: HTMLElement): string {
    return (container.querySelector('section[aria-labelledby="kinetics-heading"] .reaction-product-levels') as HTMLElement).textContent ?? ""
}

describe("ReactionEntryPage -- fallback levels derivation", () => {
    it("equals the server-served levels, EXACTLY (not merely 'contains'), when both a levels object and enough calculation evidence to derive independently are present", async () => {
        // The served `levels` here is exactly what a correct
        // `deriveKineticsLevelsFallback` should ALSO compute from this
        // fixture's own calc refs: geometry via the freq_on(calc_opt1 ->
        // calc_freq1) dependency edge, frequency/energy from calc_freq1/
        // calc_sp1's own served levels (both b3lyp/def2tzvp per `mockFull()`'s
        // default `calculations[]`). Gutting the fallback derivation (e.g.
        // returning all-null) changes ONLY the second render, breaking this
        // equality -- a plain `.toContain("b3lyp/def2tzvp")` on each side
        // independently would NOT have caught that (each side still
        // contains that substring somewhere else on the page).
        const servedLevels = {
            geometry: { method: "b3lyp", basis: "def2tzvp" },
            frequency: { method: "b3lyp", basis: "def2tzvp" },
            energy: { method: "b3lyp", basis: "def2tzvp" },
            energy_source: "sp",
        }

        handleFull(mockFull({ kinetics: [kineticsRecordFixture(servedLevels)] }))
        const served = page()
        await screen.findAllByText("Model kind")
        const servedText = productLevelsBlockText(served.container)
        expect(servedText).toContain("b3lyp/def2tzvp")
        served.unmount()
        server.resetHandlers()

        handleFull(mockFull({ kinetics: [kineticsRecordFixture(undefined)] }))
        const derived = page()
        await screen.findAllByText("Model kind")
        const derivedText = productLevelsBlockText(derived.container)

        expect(derivedText).toBe(servedText)
    })

    // Closes a gap the equality test above cannot, on its own: if
    // `ReactionKineticsSection` ignored the server's own `levels` and
    // always ran the fallback derivation, THIS fixture's served and
    // derived paths would coincidentally still agree (they resolve the
    // same underlying facts). Here the served `levels` is DELIBERATELY
    // set to a level the dependency-edge derivation would NOT produce
    // from the same provenance -- proving the served value is trusted
    // as-is, not silently re-derived out from under it.
    it("trusts the server's own served levels verbatim, never silently re-deriving over them", async () => {
        const servedLevels = {
            geometry: { method: "ccsd(t)", basis: "cc-pvtz" }, // NOT what derivation would compute (b3lyp/def2tzvp, via calc_opt1)
            frequency: { method: "ccsd(t)", basis: "cc-pvtz" },
            energy: { method: "ccsd(t)", basis: "cc-pvtz" },
            energy_source: "sp",
        }
        handleFull(mockFull({ kinetics: [kineticsRecordFixture(servedLevels)] }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const text = productLevelsBlockText(container)
        expect(text).toContain("ccsd(t)/cc-pvtz")
        expect(text).not.toContain("b3lyp/def2tzvp")
    })

    it("derives geometry via the freq_on dependency-edge parent-opt walk when levels is absent (mirrors the backend's own resolver)", async () => {
        handleFull(mockFull({ kinetics: [kineticsRecordFixture(undefined)] }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const geometryRow = Array.from(container.querySelectorAll('section[aria-labelledby="kinetics-heading"] .reaction-product-levels dt'))
            .find((dt) => dt.textContent === "Geometry")
        expect(geometryRow?.nextElementSibling?.textContent).toContain("b3lyp/def2tzvp")
    })
})

describe("ReactionEntryPage -- transition-state dependency graph", () => {
    it("renders the calculation dependency graph (role=group) when this TS entry's dependencies are non-empty", async () => {
        handleFull(mockFull())
        page()
        expect(await screen.findByRole("group", { name: /Dependency graph for this calculation/ })).toBeInTheDocument()
    })

    it("renders a transition state whose owner is withheld (profile=curated): no owner ref, the entry still there", async () => {
        const full = mockFull() as { transition_states: Record<string, unknown>[] }
        full.transition_states[0].transition_state_ref = null
        handleFull(full)
        page()
        await screen.findAllByText("Model kind")
        expect(screen.queryByText("ts_test1")).not.toBeInTheDocument()
        expect(screen.getByTestId("ts-status")).toHaveTextContent("Optimized")
    })

    it("states the served status as one word", async () => {
        handleFull(mockFull())
        page()
        await screen.findAllByText("Model kind")
        expect(screen.getByTestId("ts-status")).toHaveTextContent("Optimized")
    })

    it("renders Geometry/Frequencies/Energy facts for the TS block (ProductLevelsFact is not silently dropped)", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const tsSection = container.querySelector('section[aria-labelledby="ts-heading"]')!
        const dts = Array.from(tsSection.querySelectorAll(".reaction-product-levels dt")).map((el) => el.textContent)
        expect(dts).toEqual(["Geometry", "Frequencies", "Energy"])
    })

    // The TS dependency graph has no equation caption ("Reaction: ...") above
    // it. The page's own `<h1>` (asserted
    // elsewhere in this file) already states the equation; this section
    // must never restate it, regardless of what `/full` serves for
    // `species`.
    it("never restates the reaction equation above the TS dependency graph -- the page's own h1 already states it", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const tsSection = container.querySelector('section[aria-labelledby="ts-heading"]')!
        expect(tsSection.querySelector('[data-testid="dep-graph-equation-caption"]')).toBeNull()
        expect(tsSection.textContent).not.toMatch(/⇌/)
        expect(tsSection.textContent).not.toMatch(/^Reaction:/)
    })

    // The centre node itself carries what
    // the optimisation is OF, via a real link to the TS entry inside the
    // node -- no caption needed above the graph to say it in prose.
    it("names the dependency graph centre node's own subject as a link inside the node, from the page's own served TS ref", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const tsSection = container.querySelector('section[aria-labelledby="ts-heading"]') as HTMLElement
        const centreNode = within(tsSection).getByTestId("dep-node-centre-calc_opt1")
        const subjectLink = within(centreNode).getByTestId("dep-node-subject-calc_opt1")
        expect(subjectLink).toHaveTextContent("Transition state")
        expect(subjectLink).toHaveAttribute("href", "/transition-state-entries/tse_test1")
    })
})

// Several facts on this page could
// be silently hard-coded or swapped without a test noticing if every
// fixture used the SAME value everywhere (e.g.
// "not_reviewed" for every review status, so a mutation hard-coding the
// pill to a fixed string would still pass). These tests use DISTINCT,
// non-default values per fact specifically so a hard-coded or swapped
// render is distinguishable from a correctly wired one.
describe("ReactionEntryPage -- individual facts are wired, not hard-coded (mutation coverage)", () => {
    it("the header review pill reflects the entry's OWN served status, not a fixed 'approved'/'not reviewed'", async () => {
        handleFull(mockFull({ reaction_entry: { ...mockFull().reaction_entry, review: { status: "under_review" } } }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const header = container.querySelector(".record-identity-kicker-row")!
        expect(header.textContent).toContain("under review")
        expect(header.textContent).not.toContain("approved")
        expect(header.textContent).not.toContain("not reviewed")
    })

    it("the Review section's six counts are each their OWN served number, not swapped with a sibling row", async () => {
        handleFull(mockFull({
            review_summary: { approved: 3, under_review: 5, not_reviewed: 7, deprecated: 11, rejected: 13, total: 39 },
        }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const reviewSection = container.querySelector('section[aria-labelledby="review-heading"]')!
        const rows = Array.from(reviewSection.querySelectorAll(".coverage-checklist > div")).map((row) => ({
            label: row.querySelector("dt")?.textContent,
            value: row.querySelector("dd")?.textContent,
        }))
        expect(rows).toEqual([
            { label: "Approved", value: "3" },
            { label: "Under review", value: "5" },
            { label: "Not reviewed", value: "7" },
            { label: "Deprecated", value: "11" },
            { label: "Rejected", value: "13" },
            { label: "Total joined records", value: "39" },
        ])
    })

    // `EvidenceChecklist`'s collapsed summary must not be a NUMBER THAT
    // NEVER CHANGES (the card always has 6 category rows), regardless of the
    // real total. This fixture's `total: 39` (distinct from the fixed
    // 6-row count) proves the collapsed summary is wired to the real
    // `review_summary.total`, not the row list's own length.
    it("the Review card's collapsed summary is the TRUE total joined records, never the fixed 6-row count", async () => {
        handleFull(mockFull({
            review_summary: { approved: 3, under_review: 5, not_reviewed: 7, deprecated: 11, rejected: 13, total: 39 },
        }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const reviewSection = container.querySelector('section[aria-labelledby="review-heading"]')!
        const card = reviewSection.querySelector(".card.card--derived.coverage-card") as HTMLElement
        const rollup = card.querySelector(".coverage-checklist-summary") as HTMLElement
        expect(rollup).toHaveTextContent("39 joined records")
        expect(rollup.textContent).not.toContain("6 rows")

        // Still collapsed by default (a real summary was supplied) --
        // opening it reaches the same rows the test above already pinned.
        const details = card.querySelector("details") as HTMLDetailsElement
        const checklist = card.querySelector(".coverage-checklist") as HTMLElement
        expect(details.open).toBe(false)
        expect(checklist).not.toBeVisible()
        fireEvent.click(details.querySelector("summary")!)
        expect(checklist).toBeVisible()
    })

    // The old, separate "SMILES" column is gone (SMILES leads inside the
    // "Species" column now -- see `ParticipantsTable`'s own comment); this
    // asserts the same underlying fact the old test did, that every
    // participant's own served SMILES shows up, never blank.
    it("the Participants table's Species column renders each participant's own served SMILES, never blank", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const speciesCells = Array.from(container.querySelectorAll('td[data-label="Species"] code.data')).map((code) => code.textContent)
        expect(speciesCells).toEqual(["O", "[CH3]", "C", "[OH]"])
        expect(speciesCells.every((text) => text && text.length > 0)).toBe(true)
    })

    it("the Pressure-dependent network table's T/P ranges and channel count are each their own served value", async () => {
        handleFull(mockFull({
            networks: [{
                network_ref: "net_distinct1",
                name: "hydrazine",
                solve_temperature_min_k: 111,
                solve_temperature_max_k: 222,
                solve_pressure_min_bar: 0.5,
                solve_pressure_max_bar: 333,
                channel_count: 17,
                review: { status: "not_reviewed" },
            }],
        }))
        const { container } = page()
        await screen.findByRole("link", { name: "Network: Pressure-dependent network" })
        const row = container.querySelector('td[data-label="Solve T range"]')!.closest("tr")!
        expect(row.querySelector('td[data-label="Solve T range"]')?.textContent).toBe("111–222 K")
        expect(row.querySelector('td[data-label="Solve P range"]')?.textContent).toBe("0.5–333 bar")
        expect(row.querySelector('td[data-label="Channels"]')?.textContent).toBe("17")
    })
})

describe("ReactionEntryPage -- rounded temperature ranges", () => {
    it("shows the network solve range and the kinetics record range to 6 significant figures", async () => {
        const record = kineticsRecordFixture(undefined)
        record.temperature_coverage = { record_min_k: 300.0000001, record_max_k: 3000.0000002 }
        handleFull(mockFull({
            kinetics: [record],
            networks: [{
                network_ref: "net_rounded1", name: "hydrazine", solve_temperature_min_k: 111.0000001, solve_temperature_max_k: 222,
                solve_pressure_min_bar: 0.5, solve_pressure_max_bar: 333, channel_count: 1, review: { status: "not_reviewed" },
            }],
        }))
        const { container } = page()
        await screen.findByRole("link", { name: "Network: Pressure-dependent network" })
        const row = container.querySelector('td[data-label="Solve T range"]')!.closest("tr")!
        expect(row.querySelector('td[data-label="Solve T range"]')?.textContent).toBe("111–222 K")
        expect(container.textContent).toContain("300–3000 K")
        expect(container.textContent).not.toContain("300.0000001")
    })
})

describe("ReactionEntryPage -- kinetics card evidence prose and k(T) table formatting", () => {
    // A=9444750000 renders via `formatArrheniusValue`, not as a bare
    // 10-digit integer.
    it("a large A renders in scientific notation, never as a bare 10-digit integer", async () => {
        const record = kineticsRecordFixture(undefined)
        record.parameters = { A: 9444750000, A_units: "per_s", n: 0, Ea_kj_mol: 0 }
        handleFull(mockFull({ kinetics: [record] }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const aRow = Array.from(container.querySelectorAll('section[aria-labelledby="kinetics-heading"] dt')).find((dt) => dt.textContent === "A")
        expect(aRow?.nextElementSibling?.textContent).toContain("9.4448×10⁹")
        expect(aRow?.nextElementSibling?.textContent).not.toContain("9444750000")
    })

    it("a small A renders in scientific notation too", async () => {
        const record = kineticsRecordFixture(undefined)
        record.parameters = { A: 0.00234, A_units: "cm3_mol_s", n: 0, Ea_kj_mol: 0 }
        handleFull(mockFull({ kinetics: [record] }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const aRow = Array.from(container.querySelectorAll('section[aria-labelledby="kinetics-heading"] dt')).find((dt) => dt.textContent === "A")
        expect(aRow?.nextElementSibling?.textContent).toContain("2.3400×10⁻³")
    })

    // A only means something beside the T0 it was fitted at.
    const kineticsLabels = (container: HTMLElement) =>
        Array.from(container.querySelectorAll('section[aria-labelledby="kinetics-heading"] dt')).map((dt) => dt.textContent)

    it("shows T0 when the record's reference temperature is not 1 K", async () => {
        const record = kineticsRecordFixture(undefined)
        record.parameters = { A: 1e10, A_units: "cm3_mol_s", n: 2, Ea_kj_mol: 0, T0_k: 298.15 } as never
        handleFull(mockFull({ kinetics: [record] }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        expect(kineticsLabels(container)).toContain("T0")
        const t0 = Array.from(container.querySelectorAll('section[aria-labelledby="kinetics-heading"] dt')).find((dt) => dt.textContent === "T0")
        expect(t0?.nextElementSibling?.textContent).toContain("298.15")
        expect(t0?.nextElementSibling?.textContent).toContain("K")
    })

    it("shows no T0 row when the reference temperature is 1 K", async () => {
        const record = kineticsRecordFixture(undefined)
        record.parameters = { A: 1e10, A_units: "cm3_mol_s", n: 2, Ea_kj_mol: 0, T0_k: 1 } as never
        handleFull(mockFull({ kinetics: [record] }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        expect(kineticsLabels(container)).toContain("Ea")
        expect(kineticsLabels(container)).not.toContain("T0")
    })

    it("evidence completeness rows render prose labels, not raw API keys", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const labels = Array.from(container.querySelectorAll('section[aria-labelledby="kinetics-heading"] .coverage-checklist dt')).map((dt) => dt.textContent)
        expect(labels).toEqual([
            "Source calculations",
            "Transition-state entry",
            "TS opt evidence",
            "TS freq evidence",
            "TS sp evidence",
            "Path search or IRC evidence",
            "Uncertainty",
            "Geometry validation",
            "SCF stability",
        ])
        // None of the raw underscored keys leak through.
        expect(container.textContent).not.toContain("has_source_calculations")
        expect(container.textContent).not.toContain("HAS_SOURCE_CALCULATIONS")
    })

    it("the k(T) table header names the unit next to k, distinct from the T (K) column", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const headers = Array.from(container.querySelectorAll(".kinetics-k-table thead th")).map((th) => th.textContent)
        expect(headers).toEqual(["T (K)", "k (cm³ mol⁻¹ s⁻¹)", "log₁₀ k"])
    })

    // `.data-table th` (design-system.css) uppercases every header via
    // `text-transform`, which would render this table's "k (cm³ mol⁻¹ s⁻¹)"
    // header as "K (CM³ MOL⁻¹ S⁻¹)" -- visually indistinguishable from
    // "T (K)" -- even though the underlying `textContent` (asserted above)
    // is lowercase.
    // `vite.config.ts`'s `test.css: true` makes `getComputedStyle` honor
    // real stylesheet rules in this test environment, so this checks the
    // COMPUTED style, not just the DOM text a CSS-blind assertion cannot
    // distinguish from a visually-broken render.
    it("the k(T) table header is NOT uppercased -- 'k' must render lowercase, not as 'K'", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const headers = Array.from(container.querySelectorAll(".kinetics-k-table thead th"))
        expect(headers).toHaveLength(3)
        for (const th of headers) {
            expect(getComputedStyle(th).textTransform).toBe("none")
        }
    })

    it("Fit software with no recorded version says so explicitly, matching the mock's own wording", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const fitSoftwareRow = Array.from(container.querySelectorAll('section[aria-labelledby="kinetics-heading"] dt'))
            .find((dt) => dt.textContent === "Fit software")
        expect(fitSoftwareRow?.nextElementSibling?.textContent).toBe("Arkane (version not recorded)")
    })

    // The "resolver disagreement" case: a kinetics record's
    // OWN cited sp calculation is not among this reaction's TS graph at
    // all. The row still LINKS (the calc is a real, followable archive
    // record), but carries an inline caveat explaining the discrepancy.
    it("the TS sp calculation row links even when the ref is not among this entry's own calculations, with an explanatory caveat", async () => {
        const payload = mockFull()
        payload.kinetics[0].provenance.ts_sp_calculation_ref = "calc_unlinked_sp"
        // NOT added to `calculations[]` -- the live resolver-disagreement shape.
        handleFull(payload)
        const { container } = page()
        await screen.findAllByText("Model kind")
        const links = [...container.querySelectorAll('a[href="/calculations/calc_unlinked_sp"]')]
        // The record's own row of calculation links, and the link its method details give to the same calculation.
        expect(links.map((link) => link.textContent)).toContain("Single-point energy")
        expect(container.textContent).toContain("not among the calculations this reaction entry's transition-state graph itself lists")
    })

    // The energy level then comes from the record's primary level, which is not the single point's own: the method cell
    // and its details say so, and the details do not link the single point as the source of that level.
    it("says the energy level stands in when the cited single point is not among the calculations", async () => {
        const payload = mockFull()
        payload.kinetics[0].provenance.ts_sp_calculation_ref = "calc_unlinked_sp"
        // An older read carries no `levels` of its own, so the page derives them from the calculations it has.
        delete (payload.kinetics[0] as { levels?: unknown }).levels
        handleFull(payload)
        const { container } = page()
        await screen.findAllByText("Model kind")
        const kinetics = container.querySelector('section[aria-labelledby="kinetics-heading"]') as HTMLElement
        expect(within(kinetics).getAllByText(/energy level stands in/).length).toBeGreaterThan(0)
        const details = kinetics.querySelector(".method-details") as HTMLElement
        expect(details).not.toBeNull()
        expect(details).toHaveTextContent("its single point is not among the calculations of this page")
        expect(details.querySelector('a[href="/calculations/calc_unlinked_sp"]')).toBeNull()
    })
})

// The Ref column is separate from the "Species" column: the identity cell
// does not carry the spe_... ref and its copy button (no "C₉H₉ spe_... Copy"
// in one cell); the Ref column carries only the ref and its copy button.
describe("ReactionEntryPage -- Participants table: the reference has its own column, not the Species cell", () => {
    it("the Species cell carries only the linked SMILES/formula -- no ref, no copy button", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const speciesCells = Array.from(container.querySelectorAll('td[data-label="Species"]'))
        expect(speciesCells.length).toBeGreaterThan(0)
        for (const cell of speciesCells) {
            expect(cell.querySelector(".copy-button")).toBeNull()
        }
        // The species cell still links to the participant's species-entry page.
        const waterCell = speciesCells.find((cell) => cell.textContent?.includes("H2O") || cell.textContent === "H₂O")
        expect(waterCell?.querySelector("a")).not.toBeNull()
    })

    // MUTATION GUARD: putting the ref
    // back into the Species cell must turn this red.
    it("MUTATION GUARD: the participant's own species_entry_ref never appears inside a Species cell", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const speciesCells = Array.from(container.querySelectorAll('td[data-label="Species"]'))
        for (const ref of ["spe_water", "spe_ch3", "spe_ch4", "spe_oh"]) {
            for (const cell of speciesCells) {
                expect(cell.textContent).not.toContain(ref)
            }
        }
    })

    it("carries no Ref column: the headers are Species and Review, and no ref or copy button is in the table", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const table = container.querySelector('table[aria-label="Reactant participants"]') as HTMLElement
        const headers = Array.from(table.querySelectorAll("thead th")).map((th) => th.textContent)
        expect(headers).toEqual(["Species", "Review"])
        expect(table.querySelector(".copy-button")).toBeNull()
        expect(table.textContent).not.toContain("spe_water")
    })

    // The Species cell names the molecule by its SMILES alone.
    it("the Species cell shows the SMILES and no formula", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const link = container.querySelector('td[data-label="Species"] a[href="/species-entries/spe_water"]')
        expect(link?.textContent).toBe("O")
    })

    it("tells a Z-to-E isomerisation apart from the structured facets, and never from the joined species_entry_label", async () => {
        const base = mockFull()
        const facets = { species_entry_kind: "minimum", electronic_state_kind: "ground", isotope_key: null, stereo_resolution: "resolved" }
        handleFull({
            ...base,
            reaction_entry: { ...base.reaction_entry, equation: "CC=CC = CC=CC" },
            species: {
                reactants: [{
                    species_entry_ref: "spe_z", species_entry_label: "Z", ...facets, stereo_label: "Z", stereo_descriptor: "Z",
                    smiles: "CC=CC", formula: "C4H8", stoichiometry: 1, participant_index: 0, review: { status: "not_reviewed" },
                }],
                products: [{
                    species_entry_ref: "spe_e", species_entry_label: "E", ...facets, stereo_label: "E", stereo_descriptor: "E",
                    smiles: "CC=CC", formula: "C4H8", stoichiometry: 1, participant_index: 0, review: { status: "not_reviewed" },
                }],
            },
        })
        const { container } = page()
        await screen.findAllByText("Model kind")
        const fact = Array.from(container.querySelectorAll(".record-identity-header dt")).find((el) => el.textContent === "Equation (as deposited)")
        expect(fact?.nextElementSibling?.textContent).toBe("CC=CC [Z isomer] → CC=CC [E isomer]")
        const reactantCell = container.querySelector('table[aria-label="Reactant participants"] td[data-label="Species"]')
        expect(reactantCell?.textContent).toContain("Z isomer")
        const productCell = container.querySelector('table[aria-label="Product participants"] td[data-label="Species"]')
        expect(productCell?.textContent).toContain("E isomer")
    })

    it("builds no stereo wording from a joined label whose R was typed as an electronic state label", async () => {
        const base = mockFull()
        handleFull({
            ...base,
            species: {
                reactants: [{
                    species_entry_ref: "spe_typed", species_entry_label: "R", species_entry_kind: "minimum", electronic_state_kind: "ground",
                    stereo_label: null, stereo_descriptor: null, smiles: "[CH3]", formula: "CH3", stoichiometry: 1, participant_index: 0,
                    review: { status: "not_reviewed" },
                }],
                products: base.species.products,
            },
        })
        const { container } = page()
        await screen.findAllByText("Model kind")
        expect(container.textContent).not.toContain("enantiomer")
    })

    function factText(container: HTMLElement): string | null | undefined {
        const fact = Array.from(container.querySelectorAll(".record-identity-header dt")).find((el) => el.textContent === "Equation (as deposited)")
        return fact?.nextElementSibling?.textContent
    }

    // `/full` serves each distinct entry once per side with its own occurrence count (`H + H = H2` is ONE H row,
    // stoichiometry 2). Both the hero equation and the as-deposited line read the coefficient from that row.
    it("H + H = H2 shows 2 H in both the hero equation and the as-deposited line", async () => {
        const base = mockFull()
        handleFull({
            ...base,
            reaction_entry: { ...base.reaction_entry, equation: "[H] + [H] = [H][H]" },
            species: {
                reactants: [{ species_entry_ref: "spe_h", smiles: "[H]", formula: "H", stoichiometry: 2, participant_index: 1, review: { status: "not_reviewed" } }],
                products: [{ species_entry_ref: "spe_h2", smiles: "[H][H]", formula: "H2", stoichiometry: 1, participant_index: 1, review: { status: "not_reviewed" } }],
            },
        })
        const { container } = page()
        await screen.findAllByText("Model kind")
        expect(factText(container)).toBe("2 [H] → [H][H]")
        const hero = container.querySelector("h1")?.textContent ?? ""
        expect(hero).toMatch(/^2 /)
        expect(hero).not.toMatch(/4/)
    })

    it("a coefficient-one reaction shows no coefficients", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        expect(factText(container)).toBe("O + [CH3] → C + [OH]")
    })

    it("no participant ref is printed outside References", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        for (const ref of ["spe_water", "spe_ch3", "spe_ch4", "spe_oh"]) {
            expect(occurrencesOutsideRefs(container, ref)).toBe(0)
        }
    })
})

// A row asserting PRESENCE
// links to its own section; "none deposited" (and every other absence)
// never does.
describe("ReactionEntryPage -- evidence checklist: collapsible, and presence-only pill links", () => {
    function evidenceCard(container: HTMLElement): HTMLElement {
        return Array.from(container.querySelectorAll('[data-component="evidence-checklist"]'))
            .find((card) => card.textContent?.includes("Evidence on this reaction entry")) as HTMLElement
    }

    it("the evidence card is collapsed by default", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const card = evidenceCard(container)
        const details = card.querySelector("details") as HTMLDetailsElement
        expect(details).not.toBeNull()
        expect(details.open).toBe(false)
        expect(card.querySelector(".coverage-checklist")).not.toBeVisible()
        // The collapsed summary still names how many rows are present vs
        // absent -- a reader who never opens it still learns whether
        // evidence exists (this fixture: Kinetics/TS entries/IRC present,
        // Atom map/Path search/network absent).
        expect(card.querySelector(".coverage-checklist-summary")).toHaveTextContent("3 present, 3 absent")
    })

    it("opening it shows every row", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const card = evidenceCard(container)
        fireEvent.click(card.querySelector("summary")!)
        const checklist = card.querySelector(".coverage-checklist") as HTMLElement
        expect(checklist).toBeVisible()
        const dt = Array.from(checklist.querySelectorAll("dt")).find((el) => el.textContent === "Kinetics records")
        expect(dt?.nextElementSibling?.textContent).toBe("1 deposited")
    })

    it("a present row with a real section on this page (Kinetics/TS entries) links to it", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const card = evidenceCard(container)
        fireEvent.click(card.querySelector("summary")!)
        const checklist = card.querySelector(".coverage-checklist") as HTMLElement

        const kineticsDt = Array.from(checklist.querySelectorAll("dt")).find((el) => el.textContent === "Kinetics records")
        const kineticsLink = kineticsDt?.nextElementSibling?.querySelector("a")
        expect(kineticsLink).not.toBeNull()
        expect(kineticsLink).toHaveAttribute("href", "#kinetics-heading")

        const tsDt = Array.from(checklist.querySelectorAll("dt")).find((el) => el.textContent === "Transition-state entries")
        const tsLink = tsDt?.nextElementSibling?.querySelector("a")
        expect(tsLink).not.toBeNull()
        expect(tsLink).toHaveAttribute("href", "#ts-heading")
    })

    // MUTATION GUARD: guards THIS PAGE's
    // own conditional -- it only ever passes `to` alongside `tone: "pill"`
    // on the Kinetics/TS-entries/network rows (see the `...(x.length ? {
    // to: "..." } : {})` spreads above). It does NOT independently prove
    // the shared component's own enforcement: under a mutation of
    // `EvidenceChecklist`'s `RowValue` alone (honouring `to` regardless of
    // `tone`), this page never supplies `to` on a muted row in the first
    // place, so this test stays green -- `EvidenceChecklist.test.tsx`'s
    // own "MUTATION GUARD: 'to' on a pill-muted row is silently ignored"
    // test is the one that catches THAT mutation. Still worth keeping:
    // it's the guard against a regression in THIS page's own wiring (e.g.
    // someone adding `to` to the Atom map row "for consistency").
    it("MUTATION GUARD: 'none deposited' rows (Atom map with no atom maps) are never links", async () => {
        handleFull(mockFull({ reaction_entry: { ...mockFull().reaction_entry, atom_maps: [] } }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const card = evidenceCard(container)
        fireEvent.click(card.querySelector("summary")!)
        const checklist = card.querySelector(".coverage-checklist") as HTMLElement

        const atomMapDt = Array.from(checklist.querySelectorAll("dt")).find((el) => el.textContent === "Atom map")
        const atomMapDd = atomMapDt?.nextElementSibling as HTMLElement
        expect(atomMapDd.textContent).toBe("none deposited")
        expect(atomMapDd.querySelector("a")).toBeNull()

        const networkDt = Array.from(checklist.querySelectorAll("dt")).find((el) => el.textContent === "Pressure-dependent network membership")
        const networkDd = networkDt?.nextElementSibling as HTMLElement
        expect(networkDd.textContent).toBe("none deposited")
        expect(networkDd.querySelector("a")).toBeNull()
    })

    it("a present row with no section on this page (Atom map, Path search, IRC evidence) stays plain -- never invents a target", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const card = evidenceCard(container)
        fireEvent.click(card.querySelector("summary")!)
        const checklist = card.querySelector(".coverage-checklist") as HTMLElement

        // This fixture's IRC evidence is present (has_irc: true) but has no
        // section of its own -- confirm it renders as a plain pill, not a link.
        const ircDt = Array.from(checklist.querySelectorAll("dt")).find((el) => el.textContent === "IRC evidence")
        const ircDd = ircDt?.nextElementSibling as HTMLElement
        expect(ircDd.textContent).toBe("present")
        expect(ircDd.querySelector("a")).toBeNull()
        expect(ircDd.querySelector(".value-pill")).not.toBeNull()
    })

    it("the network-membership row links to the network section once the fallback resolves and the archive has a network", async () => {
        handleFull(mockFull({
            networks: [{
                network_ref: "net_test1",
                name: "hydrazine",
                solve_temperature_min_k: 300,
                solve_temperature_max_k: 2000,
                solve_pressure_min_bar: 0.01,
                solve_pressure_max_bar: 100,
                channel_count: 21,
                review: { status: "not_reviewed" },
            }],
        }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const card = evidenceCard(container)
        fireEvent.click(card.querySelector("summary")!)
        const checklist = card.querySelector(".coverage-checklist") as HTMLElement
        const networkDt = Array.from(checklist.querySelectorAll("dt")).find((el) => el.textContent === "Pressure-dependent network membership")
        const networkLink = networkDt?.nextElementSibling?.querySelector("a")
        expect(networkLink).not.toBeNull()
        expect(networkLink).toHaveAttribute("href", "#network-heading")
    })
})

describe("ReactionEntryPage -- the References disclosure names every kinetics record's provenance", () => {
    /** The default kinetics record, with its own kinetics ref and its own level / software / workflow-tool refs. */
    function kineticsWithRefs(n: number) {
        const base = (mockFull().kinetics as Array<{ provenance: Record<string, unknown> } & Record<string, unknown>>)[0]
        return {
            ...base,
            kinetics_ref: `kin_multi${n}`,
            provenance: {
                ...base.provenance,
                primary_level_of_theory: { method: "m", basis: "b", level_of_theory_ref: `lot_multi${n}` },
                primary_software: { software: "Gaussian", version: "16", software_release_ref: `swr_primary${n}` },
                software_release: { software: "Arkane", version: null, software_release_ref: `swr_fit${n}` },
                workflow_tool_release: { workflow_tool: "ARC", version: "1.1.0", workflow_tool_release_ref: `wtr_multi${n}` },
            },
        }
    }

    it("lists the level, software and workflow-tool refs of every record, not only the first", async () => {
        handleFull(mockFull({ kinetics: [kineticsWithRefs(1), kineticsWithRefs(2)] }))
        const { container } = page()
        await screen.findAllByText("Model kind")

        const refs = container.querySelector(".refs-disclosure")?.textContent ?? ""
        for (const n of [1, 2]) {
            for (const ref of [`lot_multi${n}`, `swr_primary${n}`, `swr_fit${n}`, `wtr_multi${n}`]) {
                expect(refs, `${ref} (record ${n}) should be in the References disclosure`).toContain(ref)
            }
        }
    })

    it("names a ref shared by two records once", async () => {
        const first = kineticsWithRefs(1)
        const second = { ...kineticsWithRefs(2), provenance: { ...kineticsWithRefs(2).provenance, primary_level_of_theory: first.provenance.primary_level_of_theory } }
        handleFull(mockFull({ kinetics: [first, second] }))
        const { container } = page()
        await screen.findAllByText("Model kind")

        const refs = container.querySelector(".refs-disclosure")?.textContent ?? ""
        expect(refs.split("lot_multi1").length - 1).toBe(1)
    })

    it("keeps a level's disclosure out of a record card's source line and raises no DOM nesting warning", async () => {
        const errors = vi.spyOn(console, "error").mockImplementation(() => undefined)
        try {
            const base = (mockFull().kinetics as Array<{ levels: Record<string, unknown> }>)[0]
            const energy = { method: "b3lyp", basis: "def2tzvp", level_of_theory_ref: "lot_q", dispersion: "d3bj" }
            handleFull(mockFull({ kinetics: [{ ...base, levels: { ...base.levels, energy } }] }))
            const { container } = page()
            await screen.findAllByText("Model kind")
            expect(container.querySelector(".kinetics-record-source .level-label-text")?.textContent).toContain("b3lyp/def2tzvp")
            expect(container.querySelector(".kinetics-record-source details")).toBeNull()
            const warnings = errors.mock.calls.map((call) => call.map(String).join(" ")).filter((message) => /validateDOMNesting|cannot be a descendant|cannot contain/.test(message))
            expect(warnings).toEqual([])
        } finally {
            errors.mockRestore()
        }
    })

    it("numbers the cards, the cited-energies table and the chart alike when the cited order differs from the list order", async () => {
        handleFull(mockFull({ kinetics: [kineticsWithRefs(1), { ...kineticsWithRefs(2), parameters: { A: 7.5, A_units: "cm3_mol_s", n: 1, Ea_kj_mol: 3 } }] }))
        const cited = (ref: string, calc: string) => ({ kinetics_ref: ref, calculations: [{ role: "ts_energy", calculation_ref: calc, review_status: "approved", transition_state_entry_ref: "tse_test1", level_of_theory_ref: null, energy_type: "single_point", electronic_energy_hartree: -115.1 }] })
        handleSideReads({ request: {}, reaction_entry_ref: ENTRY_REF, profiles: [], unavailable: [], cited_by_kinetics: [cited("kin_multi2", "calc_c2"), cited("kin_multi1", "calc_c1")] })
        const { container } = page()
        await screen.findAllByText("Model kind")
        const table = await screen.findByRole("table", { name: /Calculations cited by each record/ })

        const records = await screen.findByRole("table", { name: /Rate records of this entry/ })
        const cards = [...records.querySelectorAll("tbody tr[id]")].map((row) => [row.id, row.querySelector("th")?.textContent?.replace(/not reviewed$/, "")])
        expect(cards).toEqual([["kinetics-kin_multi1", "Record 1"], ["kinetics-kin_multi2", "Record 2"]])
        const rows = [...table.querySelectorAll("tbody th a")].map((anchor) => [anchor.getAttribute("href"), anchor.textContent])
        expect(rows).toEqual([["#kinetics-kin_multi2", "Record 2"], ["#kinetics-kin_multi1", "Record 1"]])
        expect(container.textContent).toContain("k(T) table — Record 1")
        expect(container.textContent).toContain("k(T) table — Record 2")
        expect(container.textContent).not.toMatch(/Rate record \d/)
    })
})

describe("ReactionEntryPage -- evidence regions of several kinetics records", () => {
    it("names each record's evidence regions by its own number", async () => {
        const kin = (n: number) => ({ ...(mockFull().kinetics as Array<Record<string, unknown>>)[0], kinetics_ref: `kin_n${n}`, parameters: { A: n, A_units: "cm3_mol_s", n: 0, Ea_kj_mol: 10 } })
        const withTrust = (ref: string) => ({
            kinetics_ref: ref, scientific_origin: "computed", model_kind: "modified_arrhenius", review: { status: "not_reviewed" },
            parameters: { A: 1, A_units: "cm3_mol_s", n: 0, Ea_kj_mol: 10 }, is_third_body: false, uncertainty: {},
            evidence_completeness: { score: 0, max: 9, checklist: {} }, provenance: {},
            trust: { review_status: "not_reviewed", trust_status: "partial", evidence: { passed_count: 1, possible_count: 2, checks: { arrhenius_parameters_complete: "passed" } } },
        })
        server.use(http.get(`/api/v1/scientific/reaction-entries/${ENTRY_REF}/kinetics`, () => HttpResponse.json({ records: [withTrust("kin_n1"), withTrust("kin_n2")], record_warnings: [] })))
        handleFull(mockFull({ kinetics: [kin(1), kin(2)] }))
        const user = userEvent.setup()
        page()
        await screen.findByRole("table", { name: /Rate records of this entry/ })
        await user.click(screen.getByRole("button", { name: /^Method of Record 1(?!\d).*details$/ }))
        expect(await screen.findByRole("region", { name: "Trust of kinetics record 1" })).toBeInTheDocument()
        // One detail is open at a time: opening the second closes the first.
        await user.click(screen.getByRole("button", { name: /^Method of Record 2(?!\d).*details$/ }))
        expect(screen.getByRole("region", { name: "Trust of kinetics record 2" })).toBeInTheDocument()
    })
})

describe("ReactionEntryPage -- no depositor-typed text", () => {
    it("prints none of the network name, the participants' joined labels, or atom-map and kinetics notes", async () => {
        const base = mockFull()
        const planted = plantSentinels(mockFull({
            species: {
                reactants: base.species.reactants.map((p) => ({ ...p, species_entry_label: "x" })) as unknown[],
                products: base.species.products.map((p) => ({ ...p, species_entry_label: "x" })) as unknown[],
            },
            networks: [{
                network_ref: "net_test1", name: "x", solve_temperature_min_k: 300, solve_temperature_max_k: 2000,
                solve_pressure_min_bar: 0.01, solve_pressure_max_bar: 100, channel_count: 21, review: { status: "not_reviewed" },
            }],
            kinetics: [{ ...base.kinetics[0], note: "x" }],
        }), ["name", "species_entry_label", "note"])
        expectPlanted(planted)
        const { value } = planted
        setAt(value, "species.reactants.0.species_entry_label", `${ADVERSARIAL.stereoMark} ${ADVERSARIAL.smilesWord}`)
        handleFull(value)
        page()
        // The fixture reached the page: the kinetics record, a participant ref and the network row rendered.
        await screen.findAllByText("Model kind")
        expect(await screen.findByRole("link", { name: "Network: Pressure-dependent network" })).toBeVisible()
        expect(document.querySelector('a[href="/species-entries/spe_water"]')).not.toBeNull()

        expectNoDepositorText()
        expectNoAdversarialText()
    })
})

describe("ReactionEntryPage -- kinetics literature (depositor text guard)", () => {
    async function mount(literature: Record<string, unknown>) {
        const payload = mockFull()
        ;(payload.kinetics as Array<{ provenance: Record<string, unknown> }>)[0].provenance.literature = literature
        handleFull(payload)
        page()
        await screen.findAllByText("Model kind")
        // The fixture reached the page: the Literature row rendered.
        return screen.getByText("Literature", { selector: "dt" }).nextElementSibling?.textContent
    }

    it("withholds a typed title and a spam DOI; prints the public ref and says the title is not verified", async () => {
        const row = await mount({
            literature_ref: "lit_kin1", title: "DEPOSITOR_SENTINEL_literature_title", title_source: "depositor_supplied",
            doi: "10.1/ DEPOSITOR_SENTINEL_literature_doi spam.example",
        })
        expect(row).toBe("lit_kin1 · Title not verified")
        expectNoDepositorText()
        expect(document.body.innerHTML).not.toContain("spam.example")
    })

    it("shows a registry-resolved title (the positive control)", async () => {
        const row = await mount({ literature_ref: "lit_kin1", title: "RESOLVED_TITLE", title_source: "resolved_metadata" })
        expect(row).toBe("RESOLVED_TITLE")
    })
})

describe("ReactionEntryPage -- electronic-state labels and term symbols", () => {
    const withState = (facets: Record<string, unknown>) => {
        const base = mockFull()
        const [first, ...rest] = base.species.reactants
        return mockFull({
            species: {
                reactants: [{ ...first, species_entry_kind: "minimum", electronic_state_kind: "excited", ...facets }, ...rest],
                products: base.species.products,
            },
        })
    }

    it("shows a grammar-valid state label and term symbol beside the participant (T1, X ²Π)", async () => {
        handleFull(withState({ electronic_state_label: "T1", term_symbol: "X ²Π" }))
        page()
        await screen.findAllByText("Model kind")
        const row = document.querySelector('td[data-label="Species"] a[href="/species-entries/spe_water"]')!.closest("tr") as HTMLElement
        expect(row).toHaveTextContent("excited state, state T1, X ²Π")
        // The word `state` keeps a bare state letter from reading as a stereo descriptor.
        expect(document.body.textContent).not.toMatch(/\bT1 (isomer|enantiomer)/)
    })

    it("hides a label or term symbol outside the grammar, including a typed stereo letter (the hide-invalid path)", async () => {
        handleFull(withState({ electronic_state_label: "R", term_symbol: "DEPOSITOR_SENTINEL_term" }))
        page()
        await screen.findAllByText("Model kind")
        const row = document.querySelector('td[data-label="Species"] a[href="/species-entries/spe_water"]')!.closest("tr") as HTMLElement
        expect(row).toHaveTextContent("excited state")
        expect(row.textContent).not.toMatch(/state R|enantiomer/)
        expectNoDepositorText()
    })
})

describe("ReactionEntryPage -- the energy hill, the scheme and the numbers", () => {
    const DEFINITION_WITH_RANKING_WORD = "Each molecule's energy at this level from this program: its lowest single-point energy. Electronic energy, no zero-point correction."
    const calcPoint = (species: string, calc: string, hartree: number) => ({
        species_entry_ref: species, count: 1, calculation_ref: calc, energy_type: "single_point", electronic_energy_hartree: hartree,
        software: { program: "Gaussian", version: "16" }, review_status: "not_reviewed", convergence_unrecorded: false,
    })
    const profileRead = {
        request: { hidden_by_default: null, hidden_by_default_by_scope: {} },
        reaction_entry_ref: ENTRY_REF,
        profiles: [{
            transition_state_entry_ref: "tse_test1",
            transition_state_entry_review_status: "not_reviewed",
            level_of_theory: { level_of_theory_ref: "lot_x", method: "b3lyp", basis: "def2tzvp" },
            program: "Gaussian",
            energy_types: ["single_point"],
            versions: ["16"],
            energy_kind: "electronic",
            definition: DEFINITION_WITH_RANKING_WORD,
            reactants: [calcPoint("spe_water", "calc_w", -76.4), calcPoint("spe_ch3", "calc_m", -39.8)],
            transition_state: {
                transition_state_entry_ref: "tse_test1", calculation_ref: "calc_sp1", energy_type: "single_point", electronic_energy_hartree: -116.2,
                software: { program: "Gaussian", version: "16" }, review_status: "approved", convergence_unrecorded: false,
            },
            products: [calcPoint("spe_ch4", "calc_c", -40.5), calcPoint("spe_oh", "calc_o", -75.7)],
            energy_hartree: { reactants: -116.2, transition_state: -116.19, products: -116.2 },
            relative_kj_mol: { reactants: 0, transition_state: 26.3, products: 0 },
        }],
        unavailable: [],
        cited_by_kinetics: [],
    }

    it("shows the profile section, with the points linked to their calculations, between the participants and the evidence", async () => {
        handleFull(mockFull())
        handleSideReads(profileRead)
        const { container } = page()
        await screen.findAllByText("Model kind")
        const section = await waitFor(() => {
            const found = container.querySelector('section[aria-labelledby="energy-heading"]') as HTMLElement
            expect(within(found).getByRole("group", { name: /Energy relative to the reactants/ })).toBeInTheDocument()
            return found
        })
        expect(section.querySelector('a[href="/calculations/calc_sp1"]')).not.toBeNull()
        const order = Array.from(container.querySelectorAll("h2")).map((heading) => heading.id)
        expect(order.indexOf("participants-heading")).toBeLessThan(order.indexOf("energy-heading"))
        expect(order.indexOf("energy-heading")).toBeLessThan(order.indexOf("evidence-heading"))
    })

    it("states the numbers' order, words the record codes and gives each record a source line", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const section = container.querySelector('section[aria-labelledby="kinetics-heading"]') as HTMLElement
        expect(within(section).getByRole("heading", { name: "Numbers for this entry" })).toBeInTheDocument()
        expect(section).toHaveTextContent("Listed approved first, then newest deposited first. This order is not a recommendation.")
        expect(within(section).getAllByRole("link").filter((anchor) => /3025\.44|3\.11242|39\.9711/.test(anchor.textContent ?? ""))).toHaveLength(0)
        // The card is Record 1 already; its source line does not name it again.
        expect(section.querySelector(".value-source")?.textContent).not.toMatch(/Source|Record 1/)
        expect(section.querySelector(".value-source a")).toBeNull()
        expect(section.querySelector(".value-source")).not.toHaveTextContent("Review of this record")
    })

    const side = (...refs: string[]) => refs.map((ref) => ({ species_entry_ref: ref, stoichiometry: 1 }))
    const withRate = (rate: Record<string, unknown>) => {
        const base = mockFull()
        return { ...base, kinetics: [{ ...base.kinetics[0], ...rate }] }
    }
    const fact = (card: HTMLElement, label: string) => {
        const term = within(card).getAllByText(label).find((node) => node.tagName === "DT")
        return term?.nextElementSibling as HTMLElement
    }

    it("the entry states no reversibility: no Reversible fact in its header and → in its title", async () => {
        handleFull(mockFull())
        page()
        const title = await screen.findByRole("heading", { level: 1, name: /\[CH3\]/ })
        expect(title.querySelector('[aria-label="reacts to form"]')?.textContent).toBe("→")
        expect(title.textContent).not.toContain("⇌")
        expect(title.textContent).not.toMatch(/ = /)
        const header = document.querySelector(".record-identity-facts") as HTMLElement
        expect(within(header).queryByText("Reversible")).not.toBeInTheDocument()
    })

    it("shows a family outside TCKDB's own as the depositor's, in the lede and in a marked note", async () => {
        const base = mockFull()
        handleFull({ ...base, reaction_entry: { ...base.reaction_entry, family: null, depositor_supplied: { reaction_family: "My Own family", reaction_family_source_note: "named in our group notes" } } })
        page()
        const title = await screen.findByRole("heading", { level: 1, name: /\[CH3\]/ })
        const header = title.closest("header") as HTMLElement
        expect(header.querySelector(".record-lede")).toHaveTextContent("Family stated by the depositor, 1 rate record and 1 transition-state entry.")
        expect(header.textContent).not.toMatch(/No family recorded|not recorded/)
        const family = within(header).getByText("Family", { selector: "dt" }).nextElementSibling as HTMLElement
        expect(family.querySelector(".depositor-stated")?.textContent).toBe("Stated by the depositor: My Own family")
        const note = within(header).getByRole("group", { name: "Family stated by the depositor" })
        expect([...note.querySelectorAll("blockquote")].map((quote) => quote.textContent)).toEqual(["My Own family", "named in our group notes"])
    })

    it("shows the families the server derived beside the declared one, with its warning", async () => {
        const base = mockFull()
        handleFull({
            ...base,
            reaction_entry: {
                ...base.reaction_entry,
                family: "H_Abstraction",
                family_display_name: "Hydrogen Abstraction",
                family_derivation: {
                    status: "derived", method_version: "1", checked_families: ["H_Abstraction", "R_Recombination"], inconclusive_families: [],
                    matches: [{ family: "R_Recombination", display_name: "Radical Recombination", route: "product_match", direction: "as_written" }],
                    declared_family_check: "not_derived",
                    warnings: [{ code: "reaction_family_declared_not_derived", message: "The declared family H_Abstraction is not among the families derived from the stored structures of this reaction." }],
                },
            },
        })
        page()
        const title = await screen.findByRole("heading", { level: 1, name: /\[CH3\]/ })
        const header = title.closest("header") as HTMLElement
        const family = within(header).getByText("Family", { selector: "dt" }).nextElementSibling as HTMLElement
        expect(family.textContent).toContain("Hydrogen Abstraction")
        expect(family.textContent).toContain("Derived from the structures: Radical Recombination (product match).")
        expect(family.querySelector(".derived-families-warning")?.textContent).toContain("is not among the families derived")
    })

    it("shows a family TCKDB derived when the depositor stated none, with the explanation behind an asterisk button", async () => {
        const base = mockFull()
        handleFull({
            ...base,
            reaction_entry: {
                ...base.reaction_entry,
                family: null, family_display_name: null,
                family_display: { source: "derived", stored_copy: "missing", inconclusive_families: [], families: [{ family: "H_Abstraction", display_name: "Hydrogen Abstraction" }] },
            },
        })
        const user = userEvent.setup()
        page()
        const title = await screen.findByRole("heading", { level: 1, name: /\[CH3\]/ })
        const header = title.closest("header") as HTMLElement
        const family = within(header).getByText("Family", { selector: "dt" }).nextElementSibling as HTMLElement
        expect(family.textContent).toContain("Hydrogen Abstraction*")
        await user.click(within(family).getByRole("button", { name: "Why Hydrogen Abstraction is marked" }))
        expect(within(family).getByRole("tooltip", { hidden: true })).toHaveTextContent("TCKDB derived this family from the structures")
        expect(document.querySelector(".record-lede")).toHaveTextContent("Family Hydrogen Abstraction, derived by TCKDB, 1 rate record")
    })

    it("a forward reversible rate is written one way, and says reversible only in its own field", async () => {
        handleFull(withRate({
            direction: "forward", reversible: true,
            rate_orientation: { consumes: side("spe_water", "spe_ch3"), produces: side("spe_ch4", "spe_oh"), basis: "entry_as_written", reaction_entry_ref: ENTRY_REF },
        }))
        page()
        await screen.findAllByText("Model kind")
        const card = document.querySelector(".record-table-detail") as HTMLElement
        expect(fact(card, "Rate of").textContent?.replaceAll("\u00a0", " ")).toBe("O + [CH3] → C + [OH]")
        expect(fact(card, "Rate of").querySelector('[aria-label="reacts to form"]')?.textContent).toBe("→")
        expect(card.textContent).not.toContain("⇌")
        expect(fact(card, "Direction")).toHaveTextContent("Forward, as this entry is written")
        expect(fact(card, "Reversible")).toHaveTextContent("Yes")
    })

    it("a reverse one-way rate is written from what it consumes, the opposite way round from the entry", async () => {
        handleFull(withRate({
            direction: "reverse", reversible: false,
            rate_orientation: { consumes: side("spe_ch4", "spe_oh"), produces: side("spe_water", "spe_ch3"), basis: "entry_reversed", reaction_entry_ref: ENTRY_REF },
        }))
        page()
        await screen.findAllByText("Model kind")
        const card = document.querySelector(".record-table-detail") as HTMLElement
        expect(fact(card, "Rate of").textContent?.replaceAll("\u00a0", " ")).toBe("C + [OH] → O + [CH3]")
        expect(fact(card, "Direction")).toHaveTextContent("Reverse, opposite to how this entry is written")
        expect(fact(card, "Reversible")).toHaveTextContent("No")
    })

    it("a rate that states no direction says so, and null reversible is not read as no", async () => {
        handleFull(withRate({
            direction: null, reversible: null,
            rate_orientation: { consumes: null, produces: null, basis: "not_recorded", reaction_entry_ref: ENTRY_REF },
        }))
        page()
        await screen.findAllByText("Model kind")
        const card = document.querySelector(".record-table-detail") as HTMLElement
        expect(fact(card, "Rate of")).toHaveTextContent("Direction not stated")
        expect(fact(card, "Rate of").textContent).not.toMatch(/[⇌→=]/)
        expect(fact(card, "Direction")).toHaveTextContent("Not stated")
        expect(fact(card, "Reversible")).toHaveTextContent("Not stated")
    })

    it("spells the equation out for a screen reader and links each molecule of the scheme", async () => {
        handleFull(mockFull())
        page()
        await screen.findAllByText("Model kind")
        const scheme = screen.getByRole("group", { name: "O plus [CH3] reacts to form C plus [OH]" })
        expect(within(scheme).getAllByRole("link")).toHaveLength(4)
    })

    it("names itself by the server's deposit position in the breadcrumb, the kicker and the map", async () => {
        const base = mockFull()
        handleFull({ ...base, reaction_entry: { ...base.reaction_entry, deposit_position: 3 } })
        page()
        await screen.findAllByText("Model kind")
        const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" })
        expect(crumbs.querySelector("[aria-current='page']")?.textContent).toBe("Version 3")
        expect(document.querySelector(".record-identity-kicker")?.textContent).toBe("Reaction · Version 3")
        expect(document.querySelector(".page-shell-side")?.textContent).toContain("Version 3")
        expect(document.body.textContent).not.toContain("This deposited version")
    })

    it("has breadcrumbs through the reaction, a review word and a lede built from codes", async () => {
        handleFull(mockFull())
        page()
        await screen.findAllByText("Model kind")
        const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" })
        expect(within(crumbs).getByRole("link", { name: "Reactions" })).toHaveAttribute("href", "/reactions")
        expect(crumbs.querySelector('a[href="/reactions/rxn_test1"]')).not.toBeNull()
        expect(document.querySelector(".record-lede")).toHaveTextContent("Family Hydrogen Abstraction, 1 rate record and 1 transition-state entry.")
        expect(screen.getAllByText("not reviewed").length).toBeGreaterThan(0)
        expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1)
    })

    it("uses no ranking word outside the server's own definition, and no literal double hyphen", async () => {
        handleFull(mockFull())
        handleSideReads(profileRead)
        const { container } = page()
        await screen.findAllByText("Model kind")
        await waitFor(() => expect(container.querySelector(".energy-profile-definition")).not.toBeNull())
        const clone = container.cloneNode(true) as HTMLElement
        expect(rankingWords(textOf(clone))).toEqual(["lowest"])
        expect(clone.querySelector(".energy-profile-definition")?.textContent).toBe(
            "Electronic energy, no zero-point correction."
            + "How these energies are chosen"
            + "Each molecule's energy at this level from this program: its lowest single-point energy.",
        )
        clone.querySelector(".energy-profile-definition")?.remove()
        expect(rankingWords(textOf(clone))).toEqual([])
        expect(textOf(container)).not.toContain("--")
    })

    const tseRead = (extra: Record<string, unknown>) => ({
        record: {
            transition_state_entry: { transition_state_entry_ref: "tse_test1", charge: 0, multiplicity: 2, status: "optimized", created_at: "2026-01-01T00:00:00Z", review: { status: "not_reviewed" }, ...extra },
            transition_state: { transition_state_ref: "ts_test1", label: "DEPOSITOR_SENTINEL_ts_label", note: "DEPOSITOR_SENTINEL_ts_note", created_at: "2026-01-01T00:00:00Z", review: { status: "not_reviewed" } },
            reaction: { reaction_ref: "rxn_test1", equation: "DEPOSITOR_SENTINEL_equation" },
            evidence_summary: { calculation_count: 1, has_opt: true, has_freq: false, has_sp: false, has_irc: false, has_path_search: false, has_geometry_validation: false, has_scf_stability: false, levels_of_theory: {} },
            validation: { irc: "absent" },
            available_sections: { has_entries: true, has_calculations: false, has_geometries: true, has_review: false, has_validation_evidence: false },
            geometries: [{ geometry_ref: "geom_ts1", role: "final", natoms: 2 }],
        },
    })
    const geometry = {
        geometry_ref: "geom_ts1", natoms: 2, geom_hash: "h", format: "cartesian", coordinate_units: "angstrom", created_at: "2026-01-01T00:00:00Z",
        atoms: [{ atom_index: 1, element: "C", x: 0, y: 0, z: 0 }, { atom_index: 2, element: "O", x: 1.4, y: 0, z: 0 }], xyz_text: null,
    }

    it("draws no transition-state picture, links to the entry page for it, and reads no geometry", async () => {
        const requested: string[] = []
        const base = mockFull()
        const planted = plantSentinels(mockFull({ transition_states: [{ ...base.transition_states[0], label: "x", note: "x" }] }), ["label", "note"])
        expectPlanted(planted)
        handleFull(planted.value)
        handleSideReads(profileRead)
        server.use(
            http.get("/api/v1/scientific/transition-state-entries/:ref", ({ request }) => {
                requested.push(new URL(request.url).search)
                return HttpResponse.json(tseRead({}))
            }),
            http.get("/api/v1/scientific/geometries/geom_ts1", () => HttpResponse.json(geometry)),
        )
        const { container } = page()
        await screen.findAllByText("Model kind")
        const link = await screen.findByRole("link", { name: "Picture and 3D view of transition state" })
        expect(link).toHaveAttribute("href", "/transition-state-entries/tse_test1")
        expect(container.querySelector("svg.mol-poster")).toBeNull()
        expect(requested).toEqual([])
        await waitFor(() => expect(document.querySelector(".energy-profile-definition")).not.toBeNull())
        expectDepositorTextOnlyInNotes()
        expectNoDepositorText()
    })

    it("words the model kind, origin and tunnelling model, and shows an unknown code as code", async () => {
        const base = mockFull()
        handleFull(mockFull({ kinetics: [{ ...base.kinetics[0], model_kind: "troe", scientific_origin: "estimated", tunneling_model: "sct" }, { ...base.kinetics[0], kinetics_ref: "kin_test2", model_kind: "new_kind" }] }))
        const user = userEvent.setup()
        const { container } = page()
        await screen.findByRole("table", { name: /Rate records of this entry/ })
        const section = container.querySelector('section[aria-labelledby="kinetics-heading"]') as HTMLElement
        const dd = (label: string) => Array.from(section.querySelectorAll(".record-table-detail dt")).filter((dt) => dt.textContent === label).map((dt) => dt.nextElementSibling)
        await user.click(screen.getByRole("button", { name: /^Method of Record 1(?!\d).*details$/ }))
        // Model kind is a column the reader turns on; the model kind filter and the detail say it by default.
        expect(within(screen.getByRole("table", { name: /Rate records of this entry/ })).queryByRole("columnheader", { name: /^Model kind/ })).toBeNull()
        expect(dd("Model kind")[0]).toHaveTextContent("Troe falloff")
        expect(dd("Origin")[0]).toHaveTextContent("estimated")
        expect(dd("Tunnelling model")[0]).toHaveTextContent("small-curvature")
        await user.click(screen.getByRole("button", { name: /^Method of Record 2(?!\d).*details$/ }))
        expect(dd("Model kind")).toHaveLength(1)
        expect(dd("Model kind")[0]?.querySelector("code")).toHaveTextContent("new_kind")
        expect(section.textContent).not.toContain("modified_arrhenius")
    })

    it("reads the title as SMILES, with no formula, even when no two participants share one", async () => {
        handleFull(mockFull())
        page()
        const h1 = await screen.findByRole("heading", { level: 1, name: /^(?!Loading )/ })
        await screen.findAllByText("Model kind")
        expect(h1.textContent?.replaceAll("\u00a0", " ")).toBe("O + [CH3] → C + [OH]")
        expect(h1.querySelector("sub")).toBeNull()
        expect(document.title).toBe("O + [CH3] → C + [OH] · Reaction entry · TCKDB")
    })

    it("names two isomers of one formula in the title by their SMILES", async () => {
        const base = mockFull()
        handleFull(mockFull({ species: {
            reactants: [{ ...base.species.reactants[0], species_entry_ref: "spe_z", smiles: "C/C=C\\C", formula: "C4H8" }],
            products: [{ ...base.species.products[0], species_entry_ref: "spe_e", smiles: "C/C=C/C", formula: "C4H8" }],
        } }))
        page()
        await screen.findAllByText("Model kind")
        const ambiguous = screen.getByRole("heading", { level: 1 })
        expect(ambiguous.textContent).toContain("C/C=C\\C")
        expect(ambiguous.textContent).toContain("C/C=C/C")
    })

    it("shows a rejected transition state as the word, not as a step", async () => {
        const base = mockFull()
        handleFull(mockFull({ transition_states: [{ ...base.transition_states[0], status: "rejected" }] }))
        page()
        await screen.findAllByText("Model kind")
        expect(screen.getByTestId("ts-status")).toHaveTextContent("Rejected")
    })
})

describe("ReactionEntryPage -- the compare link", () => {
    it("offers the reaction's compare page from two rate records", async () => {
        const one = (mockFull().kinetics as Array<Record<string, unknown>>)[0]
        handleFull(mockFull({ kinetics: [one, { ...one, kinetics_ref: "kin_test2" }] }))
        page()
        expect(await screen.findByRole("link", { name: "Compare these values" })).toHaveAttribute("href", "/reactions/rxn_test1/compare")
    })

    it("offers no compare link from one rate record", async () => {
        handleFull(mockFull())
        page()
        await screen.findByRole("heading", { name: "Numbers for this entry" })
        expect(screen.queryByRole("link", { name: "Compare these values" })).not.toBeInTheDocument()
    })
})

describe("ReactionEntryPage -- kinetics trust, reproducibility and deposit warnings", () => {
    const KINETICS_ENDPOINT = `/api/v1/scientific/reaction-entries/${ENTRY_REF}/kinetics`
    const TRUST = {
        review_status: "not_reviewed", trust_status: "mostly_supported",
        evidence: { passed_count: 4, possible_count: 5, rubric: "computed_kinetics", rubric_version: 1, checks: { arrhenius_parameters_complete: "passed", irc_evidence_present: "missing" }, hard_fail_reason: null },
    }
    const ASSESSMENTS = { reproducibility: { state: "current", grade: "described", made_under: { state: "inputs_unchecked", rubric: "reproducibility", assessed_version: 1, current_version: 1 } } }

    it("shows each record's trust, grade and warnings from the supplementary read", async () => {
        handleFull(mockFull({ kinetics: [kineticsRecordFixture(undefined)] }))
        let url: URL | null = null
        server.use(http.get(KINETICS_ENDPOINT, ({ request }) => {
            url = new URL(request.url)
            return HttpResponse.json({
                records: [{ ...kineticsRecordFixture(undefined), trust: TRUST, assessments: ASSESSMENTS }],
                record_warnings: [{ record_ref: "kin_test1", status: "recorded", items: [{ code: "c", message: "Kinetics warning text.", field: "kinetics[*]", register_entry: 30, check_version: 1 }] }],
            })
        }))
        page()
        expect(await screen.findByText("Kinetics warning text.")).toBeVisible()
        expect(screen.getByText("4 of 5 weighted checks passed")).toBeVisible()
        expect(screen.getByText("described")).toBeVisible()
        expect(url!.searchParams.getAll("include")).toEqual(["trust", "assessments"])
    })

    it("shows the warnings about the deposit as a whole once for the kinetics section", async () => {
        handleFull(mockFull({ kinetics: [kineticsRecordFixture(undefined)] }))
        server.use(http.get(KINETICS_ENDPOINT, () => HttpResponse.json({
            records: [{ ...kineticsRecordFixture(undefined), trust: TRUST, assessments: ASSESSMENTS }],
            deposit_warnings: [{ submission_ref: "sub_1", items: [{ code: "no_literature", message: "The deposit as a whole carries no literature reference.", field: "literature", check_version: 1 }] }],
        })))
        page()
        expect(await screen.findByText("The deposit as a whole carries no literature reference.")).toBeVisible()
        expect(screen.getAllByText("About the deposit as a whole")).toHaveLength(1)
    })

    it("says so in one line when the supplementary read fails, and renders the rest of the page", async () => {
        handleFull(mockFull({ kinetics: [kineticsRecordFixture(undefined)] }))
        server.use(http.get(KINETICS_ENDPOINT, () => HttpResponse.json({ detail: "down" }, { status: 500 })))
        page()
        expect(await screen.findByText("Trust, reproducibility and deposit warnings could not be loaded for this record.")).toBeVisible()
        expect(screen.getAllByText("Model kind").length).toBeGreaterThan(0)
    })

    it("says a record the read did not return was not returned, without borrowing another's", async () => {
        handleFull(mockFull({ kinetics: [kineticsRecordFixture(undefined)] }))
        server.use(http.get(KINETICS_ENDPOINT, () => HttpResponse.json({
            records: [{ ...kineticsRecordFixture(undefined), kinetics_ref: "kin_other", trust: TRUST, assessments: ASSESSMENTS }],
        })))
        page()
        expect(await screen.findByText("Trust, reproducibility and deposit warnings were not returned for this record.")).toBeVisible()
        expect(screen.queryByText("4 of 5 weighted checks passed")).toBeNull()
    })
})

describe("ReactionEntryPage -- what a kinetics record rests on", () => {
    function withRestsOn(restsOnBlock: unknown) {
        const record = kineticsRecordFixture(undefined) as Record<string, unknown>
        record.review = { ...(record.review as object), rests_on: restsOnBlock }
        handleFull(mockFull({ kinetics: [record] }))
    }

    it("shows the withdrawn label beside the review status, naming the root", async () => {
        withRestsOn(restsOnWithdrawn([{ ref: CALC_REF, kind: "calculation", status: "rejected", direct: true }]))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const section = container.querySelector('section[aria-labelledby="kinetics-heading"]') as HTMLElement
        expect(within(section).getByText("A source was withdrawn")).toBeInTheDocument()
        expect(within(section).getByRole("link", { name: CALC_REF })).toHaveAttribute("href", `/calculations/${CALC_REF}`)
    })

    it("shows the quieter label when a source is not approved", async () => {
        withRestsOn(restsOnNotApproved())
        page()
        await screen.findAllByText("Model kind")
        expect(screen.getByText(/Rests on 2 sources not yet approved/)).toBeInTheDocument()
    })

    it("shows no label when the record has no rests_on", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        expect(container.querySelector("[data-rests-on]")).toBeNull()
    })
})

// A rate with no saddle point: CH3 + H -> CH4 by variational transition state theory along a stretched C-H bond.
function barrierlessRecord(patch: Record<string, unknown> = {}) {
    const base = (mockFull().kinetics as Array<Record<string, unknown>>)[0]
    const points = Array.from({ length: 7 }, (_, index) => ({
        ordinal: index + 1,
        coordinate_angstrom: 1.6 + index * 0.4,
        calculation_ref: `calc_point${index + 1}`,
    }))
    return {
        ...base,
        tunneling_model: null,
        barrierless: {
            method: "variational_tst_scan",
            potential_basis: "scanned_path",
            path_coordinate_atom_indices: [1, 5],
            path_points: points,
            files: [],
        },
        evidence_completeness: {
            score: 3, max: 3,
            checklist: { has_source_calculations: true, has_uncertainty: true, has_reaction_path_points: true },
        },
        provenance: { ...(base.provenance as object), ts_opt_calculation_ref: null, ts_freq_calculation_ref: null, ts_sp_calculation_ref: null },
        ...patch,
    }
}

describe("ReactionEntryPage -- a barrierless rate says how it was obtained", () => {
    const section = (container: HTMLElement) => container.querySelector('section[aria-labelledby="kinetics-heading"]') as HTMLElement

    it("words the rate treatment and lists the path points with their calculations", async () => {
        handleFull(mockFull({ kinetics: [barrierlessRecord()] }))
        page()
        await screen.findAllByText("Model kind")
        const kinetics = document.querySelector(".record-table-detail") as HTMLElement
        const row = within(kinetics).getByText("Rate treatment").closest("div") as HTMLElement
        expect(row).toHaveTextContent("Barrierless: variational transition state theory along the distance between atoms 1 and 5, 7 path points from 1.6 to 4.0 Å")
        const details = row.querySelector("details") as HTMLDetailsElement
        expect(details.open).toBe(false)
        expect(within(details).getByText("Path points (7)")).toBeInTheDocument()
        const links = within(details).getAllByRole("link")
        expect(links).toHaveLength(7)
        expect(links[0]).toHaveAttribute("href", "/calculations/calc_point1")
        expect(links[6]).toHaveAttribute("href", "/calculations/calc_point7")
        expect(within(details).getAllByRole("row")[7]).toHaveTextContent("74.0")
    })

    it("marks the record heading, and shows no transition-state rows as missing", async () => {
        handleFull(mockFull({ kinetics: [barrierlessRecord()] }))
        page()
        await screen.findAllByText("Model kind")
        const table = screen.getByRole("table", { name: /Rate records of this entry/ })
        expect(within(table.querySelector("tbody tr th") as HTMLElement).getByText("Barrierless")).toBeInTheDocument()
        const kinetics = document.querySelector(".record-table-detail") as HTMLElement
        expect(kinetics.textContent).not.toContain("TS opt calculation")
        expect(kinetics.textContent).not.toContain("TS freq calculation")
        expect(kinetics.textContent).not.toContain("TS sp calculation")
        expect(kinetics.textContent).toContain("No transition-state calculations: this rate has no saddle point.")
    })

    it("a transition-state entry the record does link is still shown, without the missing calculations beside it", async () => {
        const base = barrierlessRecord()
        handleFull(mockFull({ kinetics: [{ ...base, provenance: { ...(base.provenance as object), transition_state_entry_ref: "tse_test1" } }] }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const links = section(container).querySelector(".kinetics-own-links") as HTMLElement
        expect(links).toHaveTextContent("Transition-state entry used")
        expect(links).not.toHaveTextContent("TS opt calculation")
    })

    it("the evidence checklist has no transition-state rows and counts the path points", async () => {
        handleFull(mockFull({ kinetics: [barrierlessRecord()] }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const card = section(container).querySelector('[data-component="evidence-checklist"]') as HTMLElement
        expect(card).toHaveTextContent("Evidence completeness — 3 of 3")
        expect(card).toHaveTextContent("Path points (at least two)")
        expect(card).not.toHaveTextContent("TS opt evidence")
        expect(card).not.toHaveTextContent("Transition-state entry")
        expect(card).toHaveTextContent("Transition-state checks do not apply to a rate with no saddle point.")
    })

    it("a point whose calculation the read does not name still shows its ordinal and distance", async () => {
        const record = barrierlessRecord()
        const block = record.barrierless as { path_points: Array<Record<string, unknown>> }
        block.path_points = block.path_points.map((point) => ({ ordinal: point.ordinal, coordinate_angstrom: point.coordinate_angstrom }))
        handleFull(mockFull({ kinetics: [record] }))
        const { container } = page()
        await screen.findAllByText("Model kind")
        const details = section(container).querySelector(".rate-treatment details") as HTMLElement
        expect(within(details).queryAllByRole("link")).toHaveLength(0)
        expect(within(details).getAllByRole("row")).toHaveLength(8)
    })

    it("a rate through a transition state has no rate-treatment row, no marker and keeps its transition-state rows", async () => {
        handleFull(mockFull())
        const { container } = page()
        await screen.findAllByText("Model kind")
        const kinetics = section(container)
        expect(within(kinetics).queryByText("Rate treatment")).toBeNull()
        expect(kinetics.textContent).not.toContain("Barrierless")
        expect(kinetics.textContent).toContain("TS opt calculation")
        expect(kinetics.textContent).toContain("TS opt evidence")
        expect(kinetics.textContent).not.toContain("do not apply")
    })
})


describe("ReactionEntryPage -- the rate records table", () => {
    const KINETICS_ENDPOINT = `/api/v1/scientific/reaction-entries/${ENTRY_REF}/kinetics`
    const base = () => (mockFull().kinetics as Array<Record<string, unknown> & { provenance: Record<string, unknown> }>)[0]
    const recordA = () => ({ ...base(), kinetics_ref: "kin_a" })
    const recordB = () => ({
        ...base(), kinetics_ref: "kin_b", model_kind: "arrhenius", tunneling_model: "wigner", pressure_context: "high_p_limit",
        parameters: { A: 1.5e10, A_units: "cm3_mol_s", n: 0, Ea_kj_mol: 20.5 }, temperature_coverage: { record_min_k: 500, record_max_k: 1500 },
    })
    const two = () => mockFull({ kinetics: [recordA(), recordB()] })
    const rateTable = () => screen.findByRole("table", { name: /Rate records of this entry/ })
    const methodButton = (name: string) => screen.getByRole("button", { name: new RegExp(`^Method of ${name}(?!\\d).*details$`) })
    const rowOf = (table: HTMLElement, name: string) => within(table).getByRole("rowheader", { name: new RegExp(`^${name}(?!\\d)`) }).closest("tr") as HTMLElement

    it("shows one row per record, with its A, n, Ea, temperature range, pressure, tunnelling and method", async () => {
        handleFull(two())
        page()
        const table = await rateTable()
        const [a, b] = [rowOf(table, "Record 1"), rowOf(table, "Record 2")]
        expect(within(table).getAllByRole("rowheader")).toHaveLength(2)
        for (const header of ["A", "n", "Ea", "T range", "Pressure", "Tunnelling", "Method"]) {
            expect(within(table).getByRole("columnheader", { name: new RegExp(`^${header}\\b`) })).toBeInTheDocument()
        }
        for (const value of ["3025.44", "3.11242", "39.9711", "300–3000", "Not stated", "Eckart"]) expect(a).toHaveTextContent(value)
        for (const value of [formatArrheniusValue(1.5e10), "20.5", "500–1500", "High-pressure limit", "Wigner"]) expect(b).toHaveTextContent(value)
        expect(within(a).getByRole("button", { name: /^Method of Record 1/ })).toBeInTheDocument()
        // The cards are gone: no record's facts are printed until its row is opened.
        expect(document.querySelector(".kinetics-record-list")).toBeNull()
        expect(screen.queryByText("Evidence completeness — 7 of 9")).toBeNull()
    })

    it("filters by the URL like the other tables, while the chart still draws every record", async () => {
        handleFull(two())
        const { container } = page(ENTRY_REF, "?kin.model=modified_arrhenius")
        const table = await rateTable()
        expect(screen.getByText("Showing 1 of 2 records")).toBeInTheDocument()
        expect(within(table).getAllByRole("rowheader")).toHaveLength(1)
        expect(within(table).queryByText("Record 2")).toBeNull()
        expect(container.textContent).toContain("k(T) table — Record 1")
        expect(container.textContent).toContain("k(T) table — Record 2")
    })

    it("leaves out a record whose fitted range does not cover the temperature asked for", async () => {
        handleFull(two())
        page(ENTRY_REF, "?kin.t=2500")
        const table = await rateTable()
        expect(screen.getByText("Showing 1 of 2 records")).toBeInTheDocument()
        expect(within(table).getByRole("rowheader", { name: /^Record 1(?!\d)/ })).toBeInTheDocument()
        expect(within(table).queryByRole("rowheader", { name: /^Record 2(?!\d)/ })).toBeNull()
    })

    it("opens a record's evidence from its method button, with the list of every trust check closed", async () => {
        handleFull(two())
        const trust = { review_status: "not_reviewed", trust_status: "partial", evidence: { passed_count: 1, possible_count: 3, rubric: "computed_kinetics", rubric_version: 1, checks: { arrhenius_parameters_complete: "passed", irc_evidence_present: "missing" }, hard_fail_reason: null } }
        server.use(http.get(KINETICS_ENDPOINT, () => HttpResponse.json({ records: [{ ...recordA(), trust }, { ...recordB(), trust }], record_warnings: [] })))
        const user = userEvent.setup()
        page()
        await rateTable()
        expect(document.querySelector(".record-table-detail")).toBeNull()
        await user.click(methodButton("Record 2"))
        const detail = document.querySelector(".record-table-detail") as HTMLElement
        expect(detail).not.toBeNull()
        expect(within(detail).getByText(/^Evidence completeness/)).toBeInTheDocument()
        expect(within(detail).getByText("Fit software")).toBeInTheDocument()
        expect(within(detail).getByText("TS opt calculation (kinetics' own link)")).toBeInTheDocument()
        expect(within(detail).getByText("Wigner")).toBeInTheDocument()
        await within(detail).findByRole("region", { name: "Trust of kinetics record 2" })
        // One check is missing, which would open the list on a card; in a row's detail it stays closed.
        const checks = within(detail).getByText("Every check").closest("details") as HTMLDetailsElement
        expect(checks.open).toBe(false)
        await user.click(methodButton("Record 2"))
        expect(document.querySelector(".record-table-detail")).toBeNull()
    })

    it("opens the detail of a lone record on load", async () => {
        handleFull(mockFull())
        page()
        await rateTable()
        expect(methodButton("Record 1")).toHaveAttribute("aria-expanded", "true")
        expect(await screen.findByText(/^Evidence completeness/)).toBeInTheDocument()
    })

    it("opens the record a link to its anchor names, and no other", async () => {
        handleFull(two())
        page(ENTRY_REF, "#kinetics-kin_b")
        await rateTable()
        // The link opens its record in an effect after the table is drawn, so the first read can come before it.
        await waitFor(() => expect(methodButton("Record 2")).toHaveAttribute("aria-expanded", "true"))
        expect(methodButton("Record 1")).toHaveAttribute("aria-expanded", "false")
    })

    it("marks a barrierless record and gives it a rate treatment cell, with the how in its detail", async () => {
        handleFull(mockFull({ kinetics: [recordA(), { ...barrierlessRecord(), kinetics_ref: "kin_free" }] }))
        const user = userEvent.setup()
        page()
        const table = await rateTable()
        expect(within(table).getByRole("columnheader", { name: /^Rate treatment/ })).toBeInTheDocument()
        const free = rowOf(table, "Record 2")
        expect(within(free).getByText("Barrierless")).toBeInTheDocument()
        expect(free).toHaveTextContent("Variational transition state theory along a scanned path")
        expect(within(rowOf(table, "Record 1")).queryByText("Barrierless")).toBeNull()
        await user.click(methodButton("Record 2"))
        const detail = document.querySelector(".record-table-detail") as HTMLElement
        expect(within(detail).getByText("Rate treatment")).toBeInTheDocument()
        expect(within(detail).getByText("Path points (7)")).toBeInTheDocument()
    })

    it("collapses identical records into one row that names them, and opens to list each", async () => {
        handleFull(mockFull({ kinetics: [recordA(), { ...recordA(), kinetics_ref: "kin_a2" }, recordB()] }))
        const user = userEvent.setup()
        page()
        const table = await rateTable()
        expect(within(table).getAllByRole("rowheader")).toHaveLength(2)
        // The count is always on the row, with the names of the records it stands for.
        const collapsed = within(table).getByRole("rowheader", { name: /2 identical records/ })
        expect(collapsed).toHaveTextContent("Records 1 and 2")
        expect(within(table).getByRole("rowheader", { name: /^Record 3(?!\d)/ })).toBeInTheDocument()
        await user.click(screen.getByRole("button", { name: /^Method of Record 1(?!\d).*details$/ }))
        const detail = document.querySelector(".record-table-detail") as HTMLElement
        expect(within(detail).getByText("The 2 identical records")).toBeInTheDocument()
        expect(within(detail).getAllByRole("listitem").map((item) => item.textContent)).toEqual(expect.arrayContaining(["Record 1", "Record 2"]))
    })

    it("prints the unit of A in each cell, and gives A no sort, when the records do not share one", async () => {
        const perSecond = { ...recordA(), parameters: { A: 8.2e5, A_units: "per_s", n: 0, Ea_kj_mol: 10 } }
        handleFull(mockFull({ kinetics: [perSecond, recordB()] }))
        page()
        const table = await rateTable()
        const header = within(table).getByRole("columnheader", { name: /^A\b/ })
        expect(within(header).queryByRole("button")).toBeNull()
        expect(header).not.toHaveTextContent(aUnitsWord("per_s"))
        expect(rowOf(table, "Record 1")).toHaveTextContent(aUnitsWord("per_s"))
        expect(rowOf(table, "Record 2")).toHaveTextContent(aUnitsWord("cm3_mol_s"))
    })

    it("puts the one shared unit of A in the header, and keeps A sortable", async () => {
        handleFull(mockFull({ kinetics: [recordA(), { ...recordB(), parameters: { A: 1.5e10, A_units: "cm3_mol_s", n: 0, Ea_kj_mol: 20.5 } }] }))
        page()
        const table = await rateTable()
        const header = within(table).getByRole("columnheader", { name: /^A\b/ })
        expect(header).toHaveTextContent(aUnitsWord("cm3_mol_s"))
        expect(within(header).getByRole("button")).toBeInTheDocument()
        expect(rowOf(table, "Record 1")).not.toHaveTextContent(aUnitsWord("cm3_mol_s"))
    })

    it("heads the pressure with its unit, and keeps its words on the left", async () => {
        handleFull(two())
        page()
        const table = await rateTable()
        const header = within(table).getByRole("columnheader", { name: /^Pressure\b/ })
        expect(header).toHaveTextContent("Pressure (bar)")
        const cell = within(rowOf(table, "Record 2")).getByText("High-pressure limit").closest("td") as HTMLElement
        expect(cell.className).not.toContain("record-table-num")
    })

    it("lands on the record a link names: its row is scrolled to and has focus, with the detail open", async () => {
        const scroll = vi.fn()
        Element.prototype.scrollIntoView = scroll
        try {
            handleFull(two())
            page(ENTRY_REF, "#kinetics-kin_b")
            const table = await rateTable()
            const row = rowOf(table, "Record 2")
            await waitFor(() => expect(row).toHaveFocus())
            expect(row.id).toBe("kinetics-kin_b")
            expect(scroll.mock.contexts).toContain(row)
            expect(methodButton("Record 2")).toHaveAttribute("aria-expanded", "true")
        } finally {
            delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView
        }
    })

    it("clears the filters that hide a linked record, keeps the link, and opens that record", async () => {
        handleFull(two())
        page(ENTRY_REF, "?kin.model=modified_arrhenius#kinetics-kin_b")
        const table = await rateTable()
        await waitFor(() => expect(within(table).getByRole("rowheader", { name: /^Record 2(?!\d)/ })).toBeInTheDocument())
        expect(within(table).getByRole("rowheader", { name: /^Record 1(?!\d)/ })).toBeInTheDocument()
        expect(screen.queryByText("Showing 1 of 2 records")).toBeNull()
        await waitFor(() => expect(methodButton("Record 2")).toHaveAttribute("aria-expanded", "true"))
    })

    it("has no duplicate column key, which React reports on the console", async () => {
        const errors = vi.spyOn(console, "error").mockImplementation(() => undefined)
        try {
            handleFull(two())
            page()
            await rateTable()
            expect(errors.mock.calls.filter((call) => String(call[0]).includes("same key"))).toEqual([])
        } finally {
            errors.mockRestore()
        }
    })

    it("has no rate treatment column when every record goes through a transition state", async () => {
        handleFull(two())
        page()
        const table = await rateTable()
        expect(within(table).queryByRole("columnheader", { name: /Rate treatment/ })).toBeNull()
    })

    it("has no axe violation with a detail open", async () => {
        handleFull(two())
        const user = userEvent.setup()
        const { container } = page()
        await rateTable()
        await user.click(methodButton("Record 1"))
        await screen.findByText(/^Evidence completeness/)
        await expectNoAxeViolations(container)
    })
})

describe("ReactionEntryPage -- the rate records on a phone", () => {
    afterEach(() => { delete (window as { matchMedia?: unknown }).matchMedia })

    it("is a list of one article per record, and its More button opens the card", async () => {
        window.matchMedia = vi.fn().mockImplementation((query: string) => ({
            matches: query === "(max-width: 40rem)", media: query, addEventListener: () => {}, removeEventListener: () => {},
            addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false, onchange: null,
        })) as unknown as typeof window.matchMedia
        const one = (mockFull().kinetics as Array<Record<string, unknown>>)[0]
        handleFull(mockFull({ kinetics: [{ ...one, kinetics_ref: "kin_a" }, { ...one, kinetics_ref: "kin_b", parameters: { A: 7.5, A_units: "cm3_mol_s", n: 1, Ea_kj_mol: 3 } }] }))
        const user = userEvent.setup()
        page()
        const more = await screen.findByRole("button", { name: "More about Record 2" })
        const section = document.querySelector('section[aria-labelledby="kinetics-heading"]') as HTMLElement
        expect(within(section).queryByRole("table", { name: /Rate records of this entry/ })).toBeNull()
        expect([...section.querySelectorAll("article")].map((article) => article.id)).toEqual(["kinetics-kin_a", "kinetics-kin_b"])
        await user.click(more)
        expect(more).toHaveAttribute("aria-expanded", "true")
        expect(await screen.findAllByText(/^Evidence completeness/)).toHaveLength(1)
    })
})
