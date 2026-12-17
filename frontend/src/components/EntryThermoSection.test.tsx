import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import type { ConformerProjection } from "../api/speciesEntryApi"
import { EntryThermoSection } from "./EntryThermoSection"
import { expectNoDepositorText, expectPlanted, plantSentinels } from "../test/depositorSentinel"
import { PageSectionsProvider } from "./PageSections"
import { TableOfContents } from "./TableOfContents"
// `design-system.css` is normally reached only via `index.css`'s `@import`
// -- see `ReactionEntryPage.test.tsx`'s identical import for why a
// component test rendered in isolation needs it directly to exercise
// `.t-preserve-case`'s real computed style.
import "../design-system.css"
import { CALC_REF, restsOnNotApproved, restsOnWithdrawn } from "../test/restsOnFixtures"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.resetHandlers()
    cleanup()
})
afterAll(() => server.close())

const entryRef = "spe_test_ch3"
const ENDPOINT = `/api/v1/scientific/species-entries/${entryRef}/thermo`

/** Same as `page()` below, but with the real `TableOfContents` mounted
 *  alongside -- for the tests that assert what actually shows up in the
 *  page's jump list, not just what renders in the body. */
function pageWithToc(conformer?: ConformerProjection, conformers?: ConformerProjection[]) {
    return render(
        <MemoryRouter>
            <PageSectionsProvider>
                <TableOfContents />
                <EntryThermoSection entryRef={entryRef} conformer={conformer} conformers={conformers} />
            </PageSectionsProvider>
        </MemoryRouter>,
    )
}

function page(conformer?: ConformerProjection, conformers?: ConformerProjection[]) {
    return render(
        <MemoryRouter>
            <EntryThermoSection entryRef={entryRef} conformer={conformer} conformers={conformers} />
        </MemoryRouter>,
    )
}

function conformerGroup(ref: string, label: string): ConformerProjection {
    return {
        conformer_group: { conformer_group_ref: ref, label },
        observations_summary: { total: 1 },
        evidence_summary: {
            calculation_count: 1, optimization_chain_count: 1, geometry_count: 1,
            evidence_coverage: { opt: 1, freq: 1, sp: 1 }, levels_of_theory: {},
        },
        observations: [], calculations: [], geometries: [],
    } as unknown as ConformerProjection
}
const conformerGroups = [conformerGroup("cg_one", "conformer_1"), conformerGroup("cg_two", "conformer_2")]

/**
 * Deliberately NOT a copy of the live 3-records-all-identical-model-kind
 * fixture measured against spe_bcbdjwkip75yoziblpntwzblzu — a fixture that
 * faithfully mirrored production would make every mutation this file tests
 * for unobservable (a realistic fixture inherits
 * production's accidental regularities). Three records that differ in
 * every field under test:
 *
 * - thm_alpha: nasa, computed, supersession null, nasa present / nasa9 null.
 * - thm_beta:  nasa9, estimated, supersession NON-null, nasa null / nasa9 present.
 * - thm_gamma: wilhoit, experimental, supersession null, all four model
 *   fields null except wilhoit — the "scalar-only" case.
 */
function mockRecords() {
    return [
        {
            thermo_ref: "thm_alpha",
            scientific_origin: "computed",
            model_kind: "nasa",
            review: { status: "not_reviewed", reviewed_at: null, reviewer_kind: null },
            supersession: null,
            h298_kj_mol: 111.1,
            s298_j_mol_k: 222.2,
            h298_uncertainty_kj_mol: null,
            s298_uncertainty_j_mol_k: null,
            nasa: {
                t_low: 100, t_mid: 1000, t_high: 3000,
                low_temperature_coefficients: [1, 2, 3, 4, 5, 6, 7],
                high_temperature_coefficients: [8, 9, 10, 11, 12, 13, 14],
            },
            nasa9: null,
            wilhoit: null,
            points: null,
            temperature_coverage: {
                requested_min_k: null, requested_max_k: null,
                record_min_k: 100, record_max_k: 3000,
                covers_requested_range: true, overlap_fraction: null, extrapolation_distance_k: 0,
            },
            evidence_completeness: { score: 6, max: 8, checklist: { has_source_calculations: true, has_uncertainty: false } },
            provenance: {
                // Population A: a real Gaussian chain on the CALCULATION, but
                // no software recorded on the thermo itself (software_release
                // below stays null). The one combination that catches a
                // reintroduced fallback from software_release to
                // primary_calculation.software, which would leak "Gaussian" here.
                primary_calculation: { calculation_ref: "calc_alpha_sp", calculation_type: "sp", converged: null, geometry_validation_status: "not_present", scf_stability_status: "not_present", level_of_theory: null, software: { software_release_ref: "srel_gaussian", software: "Gaussian", version: "16, Revision C.02" } },
                level_of_theory: { method: "b3lyp", basis: "def2tzvp", display: "b3lyp/def2tzvp", level_of_theory_ref: "lot_alpha" },
                software_release: null,
                workflow_tool_release: null,
                statmech_ref: "sm_alpha",
                freq_calculation_ref: "calc_alpha_freq",
                sp_calculation_ref: "calc_alpha_sp",
            },
            group_additivity: null,
        },
        {
            thermo_ref: "thm_beta",
            scientific_origin: "estimated",
            model_kind: "nasa9",
            review: { status: "approved", reviewed_at: "2026-08-01T00:00:00", reviewer_kind: "human" },
            supersession: {
                superseded_by: "thm_beta_v2",
                current: "thm_beta_v3",
                reason: "corrected transcription error",
                superseded_at: "2026-08-15T00:00:00",
                chain_length: 2,
            },
            h298_kj_mol: 333.3,
            s298_j_mol_k: 444.4,
            h298_uncertainty_kj_mol: 1.5,
            s298_uncertainty_j_mol_k: 2.5,
            nasa: null,
            nasa9: [
                { interval_index: 0, t_min_k: 100, t_max_k: 1000, a1: 1, a2: 2, a3: 3, a4: 4, a5: 5, a6: 6, a7: 7, a8: 8, a9: 9 },
            ],
            wilhoit: null,
            points: null,
            temperature_coverage: null,
            evidence_completeness: { score: 3, max: 8, checklist: { has_source_calculations: false } },
            provenance: {
                primary_calculation: null,
                level_of_theory: null,
                software_release: null,
                workflow_tool_release: null,
                statmech_ref: null,
                freq_calculation_ref: null,
                sp_calculation_ref: null,
            },
            group_additivity: {
                scheme_ref: "gas_1", scheme_name: "Benson v2", scheme_version: "2.0",
                code_commit: "abc123", note: null,
                components: [{ component_kind: "group", group_label: "C/H3", count: 1, h298_contribution_kj_mol: 10, s298_contribution_j_mol_k: 20, cp298_contribution_j_mol_k: null }],
            },
        },
        {
            thermo_ref: "thm_gamma",
            scientific_origin: "experimental",
            model_kind: "wilhoit",
            review: { status: "not_reviewed", reviewed_at: null, reviewer_kind: null },
            supersession: null,
            h298_kj_mol: 555.5,
            s298_j_mol_k: 666.6,
            h298_uncertainty_kj_mol: null,
            s298_uncertainty_j_mol_k: null,
            nasa: null,
            nasa9: null,
            wilhoit: { cp0_j_mol_k: 33.3, cp_inf_j_mol_k: 99.9, b_k: 500, a0: 1, a1: 2, a2: 3, a3: 4, h0_kj_mol: null, s0_j_mol_k: null },
            points: null,
            temperature_coverage: null,
            evidence_completeness: { score: 2, max: 8, checklist: {} },
            provenance: { primary_calculation: null, level_of_theory: null, software_release: null, workflow_tool_release: null, statmech_ref: null, freq_calculation_ref: null, sp_calculation_ref: null },
            group_additivity: null,
        },
    ]
}

function mockResponse(overrides: { records?: unknown[]; pagination?: Record<string, number>; request?: Record<string, unknown> } = {}) {
    const records = overrides.records ?? mockRecords()
    return {
        species_entry_ref: entryRef,
        review_summary: { approved: 1, under_review: 0, not_reviewed: 2, deprecated: 0, rejected: 0, total: 3 },
        records,
        pagination: overrides.pagination
            ?? { offset: 0, limit: 50, returned: records.length, total: records.length },
        ...(overrides.request ? { request: overrides.request } : {}),
    }
}

/**
 * Binds a `<dt>` label to its own `<dd>` value by DOM adjacency, not by
 * "is this text present anywhere on the card" — a query that only checks
 * presence cannot tell a correctly-labelled row from a swapped one (both
 * put the same two strings somewhere in the same card). Direct DOM
 * traversal rather than `getByRole("term", ...)`: `<dt>`/`<dd>` do carry
 * the implicit `term`/`definition` roles here (verified against this
 * project's aria-query version), but the accessible-name computation for
 * those roles does not pick up plain text-node content, so a role query
 * with `{ name }` finds the elements with an empty computed name and never
 * matches — confirmed with a throwaway sandbox test before writing this.
 */
function ddFor(container: HTMLElement, term: string): string {
    const dt = Array.from(container.querySelectorAll("dt")).find((el) => el.textContent === term)
    if (!dt) throw new Error(`No <dt> with text "${term}" found in this container`)
    return dt.nextElementSibling?.textContent ?? ""
}

/** The value of the labelled row in a card's References: binds each ref to its role, so a swap of the two correction pointers shows. */
function refValue(container: HTMLElement, label: string): string {
    const row = Array.from(container.querySelectorAll(".ref-item")).find((item) => item.querySelector(".ref-item-label")?.textContent === label)
    if (!row) throw new Error(`No reference labelled "${label}" found`)
    return row.querySelector(".ref-item-value")?.textContent ?? ""
}

/**
 * Reads the text of the `<td data-label="...">` cell within `row` matching
 * `label` — column-scoped, not row-scoped. `within(row).getByText(value)`
 * only proves a value is SOMEWHERE in the row; it cannot tell a value
 * sitting under its correct column from the same value sitting under a
 * swapped one (a1/a2 transposed, T min/T max inverted, a Top/Invalidated
 * column swap). Every table this file renders tags each `<td>` with its own
 * `data-label`, so this binds a value to the specific column it claims to
 * be in.
 */
/** The text of the cell under the header `label`, found by its column so it holds for a header row of any width. */
function cellAt(row: HTMLElement, label: string): string {
    const table = row.closest("table") as HTMLTableElement
    const index = [...table.querySelectorAll("thead th")].findIndex((header) => header.textContent === label)
    const cell = index < 0 ? undefined : [...row.children][index]
    if (!cell) throw new Error(`No column headed "${label}" in this table`)
    return cell.textContent ?? ""
}

function cellEl(row: HTMLElement, label: string): HTMLElement {
    const table = row.closest("table") as HTMLTableElement
    const index = [...table.querySelectorAll("thead th")].findIndex((header) => header.textContent === label)
    return [...row.children][index] as HTMLElement
}

describe("EntryThermoSection", () => {
    it("renders every deposited record independently — never merges, never picks one", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        expect(screen.getByText("thm_alpha")).toBeInTheDocument()
        expect(screen.getByText("thm_beta")).toBeInTheDocument()
        expect(screen.getByText("thm_gamma")).toBeInTheDocument()
        expect(screen.getByText("3 records · review: 1 approved · 2 not reviewed")).toBeVisible()
    })

    it("binds each record's own H298 and S298 to their own labelled row — never a swapped label, never another record's value", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")

        // Values are formatted through `domain/quantityFormat.ts`'s
        // `formatQuantity("thermo_h298_kj_mol"/"thermo_s298_j_mol_k", ...)`
        // at the 2dp precision ported from `landing.py`'s digits table
        // -- not the raw double. See
        // `quantityFormat.test.ts` for the rounding rule itself; this test
        // stays about *binding*, so it only needs values that expose a
        // swap, which "111.10" vs "222.20" etc. still do.
        const alphaCard = screen.getByText("thm_alpha").closest("article") as HTMLElement
        expect(ddFor(alphaCard, "H298")).toBe("111.10 kJ/mol")
        expect(ddFor(alphaCard, "S298")).toBe("222.20 J/mol·K")

        const betaCard = screen.getByText("thm_beta").closest("article") as HTMLElement
        expect(ddFor(betaCard, "H298")).toBe("333.30 kJ/mol")
        expect(ddFor(betaCard, "S298")).toBe("444.40 J/mol·K")

        const gammaCard = screen.getByText("thm_gamma").closest("article") as HTMLElement
        expect(ddFor(gammaCard, "H298")).toBe("555.50 kJ/mol")
        expect(ddFor(gammaCard, "S298")).toBe("666.60 J/mol·K")
    })

    it("renders the NASA-7 low- and high-temperature coefficient rows in their own row, unswapped", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        const alphaCard = screen.getByText("thm_alpha").closest("article") as HTMLElement
        const table = within(alphaCard).getByRole("table", { name: /NASA-7 coefficients/ })
        const rows = within(table).getAllByRole("row").slice(1) // drop header row
        const lowRow = rows.find((row) => within(row).queryByText("Low"))!
        const highRow = rows.find((row) => within(row).queryByText("High"))!
        const lowCells = within(lowRow).getAllByRole("cell").slice(1).map((cell) => cell.textContent)
        const highCells = within(highRow).getAllByRole("cell").slice(1).map((cell) => cell.textContent)
        expect(lowCells).toEqual(["1", "2", "3", "4", "5", "6", "7"])
        expect(highCells).toEqual(["8", "9", "10", "11", "12", "13", "14"])
    })

    // SCIENTIFIC ERROR regression guard (sweep finding, same class as
    // `ArrheniusChart.test.tsx`'s "s⁻¹"/"log₁₀ k" guards): `.data-table th`
    // (design-system.css) uppercases every header via `--type-label-
    // strong-transform` -- correct for "Range"/"Interval" above but not
    // for the NASA polynomial's own coefficient names, conventionally
    // lower-case "a1".."a9" in the literature this format comes from. A
    // `textContent` assertion (the tests above) cannot see this -- the DOM
    // text stays correctly-cased; only the COMPUTED style differs -- so
    // this asserts `getComputedStyle`, per `vite.config.ts`'s `test.css:
    // true`.
    it("computed text-transform is none on the NASA-7 and NASA-9 coefficient headers (a1..a9)", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        const alphaCard = screen.getByText("thm_alpha").closest("article") as HTMLElement
        const nasa7Table = within(alphaCard).getByRole("table", { name: /NASA-7 coefficients/ })
        for (let i = 1; i <= 7; i++) {
            expect(getComputedStyle(within(nasa7Table).getByRole("columnheader", { name: `a${i}` })).textTransform).toBe("none")
        }

        const betaCard = screen.getByText("thm_beta").closest("article") as HTMLElement
        const nasa9Table = within(betaCard).getByRole("table", { name: /NASA-9 intervals/ })
        for (let i = 1; i <= 9; i++) {
            expect(getComputedStyle(within(nasa9Table).getByRole("columnheader", { name: `a${i}` })).textTransform).toBe("none")
        }
    })

    // SCIENTIFIC ERROR regression guard, same class as the test above:
    // `.kv-list dt` (design-system.css) uppercases every fact label --
    // correct for "B (K)" in the Wilhoit block but not for "Cp0 (J/mol·K)"/
    // "Cp∞ (J/mol·K)"/"H0 (kJ/mol)"/"S0 (J/mol·K)"/"a0 / a1 / a2 / a3", and
    // `.data-table th` similarly not for the group-additivity table's
    // "H298 contribution (kJ/mol)"/"S298 contribution (J/mol·K)" headers.
    it("computed text-transform is none on the Wilhoit block's unit-bearing dt's and the group-additivity table headers", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_gamma")
        const gammaCard = screen.getByText("thm_gamma").closest("article") as HTMLElement
        for (const label of ["Cp0 (J/mol·K)", "Cp∞ (J/mol·K)", "a0 / a1 / a2 / a3", "H0 (kJ/mol)", "S0 (J/mol·K)"]) {
            const dt = within(gammaCard).getByText(label)
            expect(getComputedStyle(dt).textTransform).toBe("none")
        }
        // "B (K)" is ordinary-cased prose either way -- pins that the fix
        // stayed scoped to the actually-affected dt's, not a page-wide
        // override of `.kv-list dt`'s own uppercase behaviour.
        expect(getComputedStyle(within(gammaCard).getByText("B (K)")).textTransform).not.toBe("none")

        const betaCard = screen.getByText("thm_beta").closest("article") as HTMLElement
        const gaTable = within(betaCard).getByRole("table", { name: "Group-additivity components" })
        for (const name of ["H298 contribution (kJ/mol)", "S298 contribution (J/mol·K)"]) {
            expect(getComputedStyle(within(gaTable).getByRole("columnheader", { name })).textTransform).toBe("none")
        }
    })

    // SCIENTIFIC ERROR regression guard, same class as the tests above:
    // the Evaluated-points table is the SAME "Cp (J/mol·K)" header the
    // live Cp chart already had (`ThermoCpChart.test.tsx`'s own guard) --
    // this is the table-header sibling of that exact defect.
    it("computed text-transform is none on the Evaluated-points table's Cp/H/S/G headers", async () => {
        const records = mockRecords()
        const withPoints = {
            ...records[0],
            model_kind: "points",
            points: [{ temperature_k: 298.15, cp_j_mol_k: 33.6, h_kj_mol: 0, s_j_mol_k: 240.1, g_kj_mol: -71.5 }],
        }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [withPoints, records[1], records[2]] }))))
        page()
        await screen.findByText("thm_alpha")
        const alphaCard = screen.getByText("thm_alpha").closest("article") as HTMLElement
        fireEvent.click(within(alphaCard).getByText(/temperature point/))
        const table = within(alphaCard).getByRole("table", { name: /Evaluated thermo points/ })
        expect(getComputedStyle(within(table).getByRole("columnheader", { name: "T (K)" })).textTransform).not.toBe("none")
        for (const name of ["Cp (J/mol·K)", "H (kJ/mol)", "S (J/mol·K)", "G (kJ/mol)"]) {
            expect(getComputedStyle(within(table).getByRole("columnheader", { name })).textTransform).toBe("none")
        }
    })

    it("shows the evaluated Cp to 6 significant figures with the stored value as its title", async () => {
        const records = mockRecords()
        const withPoints = { ...records[0], model_kind: "points", points: [{ temperature_k: 300, cp_j_mol_k: 38.92638673392166, h_kj_mol: 0, s_j_mol_k: 240.1, g_kj_mol: -71.5 }] }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [withPoints, records[1], records[2]] }))))
        page()
        const alphaCard = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        fireEvent.click(within(alphaCard).getByText(/temperature point/))
        const shown = within(alphaCard).getByText("38.9264")
        expect(shown.getAttribute("title")).toBe("38.92638673392166")
    })

    it("shows every evaluated-point number through one rule, and a note only when one is rounded", async () => {
        const records = mockRecords()
        const withPoints = {
            ...records[0], model_kind: "points",
            points: [{ temperature_k: 298.1500000001, cp_j_mol_k: 33.6, h_kj_mol: 12.3456789, s_j_mol_k: 240.123456789, g_kj_mol: -71.123456789 }],
        }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [withPoints, records[1], records[2]] }))))
        page()
        const alphaCard = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        fireEvent.click(within(alphaCard).getByText(/temperature point/))
        const table = within(alphaCard).getByRole("table", { name: /Evaluated thermo points/ })
        const cell = (label: string) => table.querySelector(`td[data-label="${label}"] data`)
        expect(cell("T (K)")).toHaveAttribute("title", "298.1500000001")
        expect(cell("T (K)")).toHaveTextContent("298.15")
        expect(cell("H (kJ/mol)")).toHaveAttribute("title", "12.3456789")
        expect(cell("H (kJ/mol)")).toHaveTextContent("12.3457")
        expect(cell("S (J/mol·K)")).toHaveAttribute("title", "240.123456789")
        expect(cell("G (kJ/mol)")).toHaveAttribute("title", "-71.123456789")
        expect(cell("Cp (J/mol·K)")).toBeNull()
        expect(within(alphaCard).getAllByText("6 significant figures; hover for the stored value.")).toHaveLength(1)
    })

    it("shows no note when no evaluated-point number is rounded", async () => {
        const records = mockRecords()
        const withPoints = { ...records[0], model_kind: "points", points: [{ temperature_k: 300, cp_j_mol_k: 33.6, h_kj_mol: 0, s_j_mol_k: 240.1, g_kj_mol: null }] }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [withPoints, records[1], records[2]] }))))
        page()
        const alphaCard = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        fireEvent.click(within(alphaCard).getByText(/temperature point/))
        expect(within(alphaCard).queryByText(/6 significant figures/)).not.toBeInTheDocument()
    })

    it("rounds a NASA end, a coverage bound and the extrapolation distance, keeping the stored value as title", async () => {
        const records = mockRecords()
        const rounded = {
            ...records[0],
            nasa: { ...records[0].nasa, t_low: 100.0000001 },
            temperature_coverage: { record_min_k: 100.0000002, record_max_k: 3000, requested_min_k: 90, requested_max_k: 3100, covers_requested_range: false, extrapolation_distance_k: 10.0000003 },
        }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [rounded, records[1], records[2]] }))))
        page()
        const alphaCard = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        expect(within(alphaCard).getByText("T low (K)").nextElementSibling?.querySelector("data")).toHaveAttribute("title", "100.0000001")
        expect(within(alphaCard).getByText("Record range (K)").nextElementSibling?.querySelector("data")).toHaveAttribute("title", "100.0000002")
        expect(within(alphaCard).getByText("Extrapolation distance (K)").nextElementSibling?.querySelector("data")).toHaveAttribute("title", "10.0000003")
        expect(within(alphaCard).getByText("Requested range (K)").nextElementSibling).toHaveTextContent("90–3100")
    })

    it("binds NASA-7's T-low and T-high scalars to their own labelled row — never swapped", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        const alphaCard = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        // thm_alpha's fixture: t_low: 100, t_mid: 1000, t_high: 3000 — three
        // distinct values, so a T-low/T-high swap is observable.
        expect(ddFor(alphaCard, "T low (K)")).toBe("100")
        expect(ddFor(alphaCard, "T mid (K)")).toBe("1000")
        expect(ddFor(alphaCard, "T high (K)")).toBe("3000")
    })

    it("binds Wilhoit's Cp0 and Cp-infinity to their own labelled row — never swapped", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        const gammaCard = (await screen.findByText("thm_gamma")).closest("article") as HTMLElement
        // thm_gamma's fixture: cp0_j_mol_k: 33.3, cp_inf_j_mol_k: 99.9.
        expect(ddFor(gammaCard, "Cp0 (J/mol·K)")).toBe("33.3")
        expect(ddFor(gammaCard, "Cp∞ (J/mol·K)")).toBe("99.9")
    })

    it("renders each NASA-9 interval's own row exactly, with a1..a9 in their own columns — never transposed, never with T min/T max inverted", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        const betaCard = (await screen.findByText("thm_beta")).closest("article") as HTMLElement
        const table = within(betaCard).getByRole("table", { name: /NASA-9 intervals/ })
        const row = within(table).getAllByRole("row")[1] // header row, then one interval row
        // thm_beta's fixture: interval_index 0, t_min_k 100, t_max_k 1000,
        // a1..a9 = 1..9 — twelve distinct values, so any column transposition
        // (a1<->a2, T min<->T max, or any other pair) is observable.
        expect(cellAt(row, "Interval")).toBe("0")
        expect(cellAt(row, "T min (K)")).toBe("100")
        expect(cellAt(row, "T max (K)")).toBe("1000")
        for (let index = 1; index <= 9; index += 1) {
            expect(cellAt(row, `a${index}`)).toBe(String(index))
        }
    })

    // A card renders only the model block matching the record's own
    // `model_kind` (not all of NASA-7/NASA-9/Wilhoit/points), so a `nasa` record
    // carries no empty "NASA-9 polynomial", "Wilhoit form" or "Evaluated
    // points" box beneath its NASA-7 table. Only the
    // ONE block matching the record's own declared `model_kind` renders;
    // the other three model-kind headings are absent entirely, not
    // present-with-an-absence-line.
    it("renders only the ONE model block matching the record's own model_kind — never the other three as empty boxes", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")

        // thm_alpha: model_kind nasa, nasa populated. NASA-7 renders; the
        // other three model-kind headings (and their absence text) do not
        // exist on this card at all.
        const alphaCard = screen.getByText("thm_alpha").closest("article") as HTMLElement
        expect(within(alphaCard).getByRole("table", { name: /NASA-7 coefficients/ })).toBeVisible()
        expect(within(alphaCard).queryByText("NASA-9 polynomial")).not.toBeInTheDocument()
        expect(within(alphaCard).queryByText("Wilhoit form")).not.toBeInTheDocument()
        expect(within(alphaCard).queryByText("Evaluated points")).not.toBeInTheDocument()
        expect(within(alphaCard).queryByText(/not requested/i)).not.toBeInTheDocument()

        // thm_beta: model_kind nasa9, nasa9 populated. Only NASA-9 renders
        // -- NASA-7's own heading (and its "not recorded" line) is absent,
        // not present-and-empty.
        const betaCard = screen.getByText("thm_beta").closest("article") as HTMLElement
        expect(within(betaCard).getByRole("table", { name: /NASA-9 intervals/ })).toBeVisible()
        expect(within(betaCard).queryByText("NASA-7 polynomial")).not.toBeInTheDocument()
        expect(within(betaCard).queryByText("No NASA-7 polynomial recorded for this record.")).not.toBeInTheDocument()

        // thm_gamma: model_kind wilhoit, wilhoit populated. Only Wilhoit
        // renders -- neither NASA-7 nor NASA-9's heading exists on this
        // card.
        const gammaCard = screen.getByText("thm_gamma").closest("article") as HTMLElement
        expect(within(gammaCard).getByText("Cp0 (J/mol·K)")).toBeVisible()
        expect(within(gammaCard).queryByText("NASA-7 polynomial")).not.toBeInTheDocument()
        expect(within(gammaCard).queryByText("NASA-9 polynomial")).not.toBeInTheDocument()
    })

    // A `model_kind` claiming data it doesn't have is still the record's
    // OWN declared kind -- `ModelBlock` still renders that one block
    // defensively (its own "No X recorded" line), it just never falls
    // back to rendering a DIFFERENT kind's block instead.
    it("still renders the record's own declared model_kind's block defensively when its data is null — never falls back to a different kind's block", async () => {
        const [alpha] = mockRecords()
        const claimsNasaButEmpty = { ...alpha, thermo_ref: "thm_empty_nasa", nasa: null }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [claimsNasaButEmpty] }))))
        page()
        const card = (await screen.findByText("thm_empty_nasa")).closest("article") as HTMLElement
        expect(within(card).getByText("No NASA-7 polynomial recorded for this record.")).toBeVisible()
        expect(within(card).queryByText("NASA-9 polynomial")).not.toBeInTheDocument()
        expect(within(card).queryByText("Wilhoit form")).not.toBeInTheDocument()
        expect(within(card).queryByText("Evaluated points")).not.toBeInTheDocument()
    })

    // "REQUESTED RANGE (K): No temperature filter applied" /
    // "COVERS REQUESTED RANGE: Yes" / "EXTRAPOLATION DISTANCE (K): 0"
    // describe the REQUEST, not the record -- this page never sends a
    // temperature filter, so these three rows must not print on a record
    // whose `temperature_coverage.requested_min_k`/`requested_max_k` are
    // both null. `Record range (K)` is a fact of the record and stays.
    it("omits the request-scoped temperature-coverage rows when no range was requested, but keeps the record's own range", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        // thm_alpha's fixture: requested_min_k/requested_max_k both null,
        // record_min_k: 100, record_max_k: 3000.
        const alphaCard = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        expect(ddFor(alphaCard, "Record range (K)")).toBe("100–3000")
        expect(within(alphaCard).queryByText("Requested range (K)")).not.toBeInTheDocument()
        expect(within(alphaCard).queryByText("Covers requested range")).not.toBeInTheDocument()
        expect(within(alphaCard).queryByText("Extrapolation distance (K)")).not.toBeInTheDocument()
        expect(within(alphaCard).queryByText("No temperature filter applied")).not.toBeInTheDocument()
    })

    it("shows the request-scoped temperature-coverage rows when a range genuinely was requested", async () => {
        const [alpha, ...rest] = mockRecords()
        const requested = {
            ...alpha,
            thermo_ref: "thm_requested",
            temperature_coverage: {
                ...alpha.temperature_coverage,
                requested_min_k: 200, requested_max_k: 2000,
                covers_requested_range: false, extrapolation_distance_k: 50,
            },
        }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [requested, ...rest] }))))
        page()
        const card = (await screen.findByText("thm_requested")).closest("article") as HTMLElement
        expect(ddFor(card, "Requested range (K)")).toBe("200–2000")
        expect(ddFor(card, "Covers requested range")).toBe("No")
        expect(ddFor(card, "Extrapolation distance (K)")).toBe("50")
    })

    // "MODEL KIND: nasa" under a heading that already says
    // "NASA 7-coefficient polynomial thermo record" repeats the exact word the heading just used.
    it("never prints a 'Model kind' row that repeats the card's own heading", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        const alphaCard = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        expect(within(alphaCard).queryByText("Model kind")).not.toBeInTheDocument()
        // The heading itself is unaffected -- this isn't "nothing about
        // the model kind renders at all".
        expect(within(alphaCard).getByText("NASA 7-coefficient polynomial thermo record 1")).toBeVisible()
    })

    it("names the replacing record by its number on the page and links to its card, when it is listed", async () => {
        const [alpha, beta, gamma] = mockRecords()
        const pointing = { ...beta, supersession: { superseded_by: "thm_gamma", current: "thm_alpha", reason: "corrected", superseded_at: "2026-08-15T00:00:00", chain_length: 2 } }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [alpha, pointing, gamma] }))))
        page()
        await screen.findByText("thm_beta")
        const card = screen.getByText("thm_beta").closest("article") as HTMLElement
        const notice = card.querySelector(".supersession-notice") as HTMLElement
        expect(within(notice).getByRole("link", { name: "Thermo record 3" })).toHaveAttribute("href", "#thermo-heading-thm_gamma")
        expect(within(notice).getByRole("link", { name: "Thermo record 1" })).toHaveAttribute("href", "#thermo-heading-thm_alpha")
        expect(notice.textContent).not.toMatch(/thm_/)
        expect(document.getElementById("thermo-heading-thm_gamma")).not.toBeNull()
    })

    it("never hides a superseded record — renders the notice alongside the record, not instead of it", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_beta")

        const betaCard = screen.getByText("thm_beta").closest("article") as HTMLElement
        expect(within(betaCard).getByText("Superseded")).toBeVisible()
        // Position-bound, not "both refs appear somewhere": superseded_by
        // must be the ref in the "replaced by" sentence and current must be
        // the ref in the "current record in this chain is" sentence — a
        // direction swap (superseded_by <-> current) renders identically
        // under a presence-only check, since both refs are on the card
        // either way. See `codeAfter`'s docstring.
        expect(betaCard).toHaveTextContent("replaced by a newer record")
        expect(betaCard).toHaveTextContent("current record in this chain is a newer record")
        expect(betaCard.querySelector(".supersession-notice code")).toBeNull()
        expect(refValue(betaCard, "Replaced by")).toBe("thm_beta_v2")
        expect(refValue(betaCard, "Current record in this chain")).toBe("thm_beta_v3")
        expect(within(betaCard).getByText(/corrected transcription error/)).toBeVisible()
        // The record's own data is still fully present, not replaced by the
        // notice. `getByText` only reads an element's own direct text-node
        // children (see `ddFor`'s docstring above), and the unit now
        // renders in its own `<span>` (so it can be styled/read
        // independently, per the digits-table rule that "the unit belongs
        // on screen in its own element") -- so this reads the H298 row the
        // same way the binding test above does, rather than a plain
        // `getByText` that would never match a value split across elements.
        expect(ddFor(betaCard, "H298")).toBe("333.30 kJ/mol")

        // The two non-superseded records carry no notice at all.
        const alphaCard = screen.getByText("thm_alpha").closest("article") as HTMLElement
        expect(within(alphaCard).queryByText("Superseded")).not.toBeInTheDocument()
    })

    // An empty "Group-additivity estimation" box must not render on every
    // card, including `nasa`/computed records that never have one --
    // group-additivity is a scheme only an ESTIMATED record ever carries at
    // all, unlike nasa/nasa9/wilhoit/points (the four possible SHAPES of the
    // one model kind every record declares). The section renders only for the
    // record that actually has it.
    it("renders group-additivity data only for the record that has it, and renders nothing at all (no section) for one that doesn't", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_beta")
        const betaCard = screen.getByText("thm_beta").closest("article") as HTMLElement
        expect(within(betaCard).getByText("Group-additivity estimation")).toBeVisible()
        expect(within(betaCard).getByText("gas_1")).toBeVisible()
        // The scheme name/version/commit and the group label are depositor free text: not printed.
        for (const typed of ["Benson v2", "2.0", "abc123", "C/H3"]) expect(betaCard.innerHTML).not.toContain(typed)

        // thm_alpha has group_additivity: null — no section at all, not a
        // heading over an explicit "not recorded" line.
        const alphaCard = screen.getByText("thm_alpha").closest("article") as HTMLElement
        expect(within(alphaCard).queryByText("Group-additivity estimation")).not.toBeInTheDocument()
        expect(within(alphaCard).queryByText("No group-additivity estimation recorded for this record.")).not.toBeInTheDocument()
    })

    // PRIMARY CALCULATION and SINGLE-POINT CALCULATION must not
    // list the same ref twice, under two separate headings, whenever a
    // record's SP energy came from its own optimization
    // (`feedback_sp_vs_opt_energy`) -- reading as though two different
    // calculations happened to match. thm_alpha's fixture is deliberately
    // that case (`primary_calculation.calculation_ref` ===
    // `sp_calculation_ref` === "calc_alpha_sp"): the two roles now merge
    // into ONE row, said once.
    it("merges Primary calculation and Single-point calculation into one row when they cite the SAME calculation ref, and links each distinct ref once", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        const alphaCard = screen.getByText("thm_alpha").closest("article") as HTMLElement

        // calc_alpha_sp: exactly ONE link, under a row naming BOTH roles.
        const spLinks = within(alphaCard).getAllByRole("link", { name: "Calculation: Single-point energy" })
        expect(spLinks).toHaveLength(1)
        expect(spLinks[0]).toHaveAttribute("href", "/calculations/calc_alpha_sp")
        expect(ddFor(alphaCard, "Primary calculation / Single-point calculation")).toBe("Single-point energy")
        expect(within(alphaCard).queryByText("Primary calculation")).not.toBeInTheDocument()
        expect(within(alphaCard).queryByText("Single-point calculation")).not.toBeInTheDocument()

        // calc_alpha_freq is a genuinely DIFFERENT calculation -- its own
        // row, own link, never folded into the merged row above.
        expect(within(alphaCard).getByRole("link", { name: "Calculation: Frequency calculation" })).toHaveAttribute("href", "/calculations/calc_alpha_freq")
        expect(ddFor(alphaCard, "Frequency calculation")).toBe("Frequency calculation")

        expect(ddFor(alphaCard, "Statmech")).toBe("linked")
        expect(within(alphaCard).queryByRole("link", { name: /^Statmech/ })).not.toBeInTheDocument()
    })

    it("keeps Primary/Frequency/Single-point calculation as three separate rows when all three cite different refs", async () => {
        const [, beta] = mockRecords()
        const distinctRefs = {
            ...beta,
            thermo_ref: "thm_distinct_refs",
            provenance: {
                ...beta.provenance,
                primary_calculation: { calculation_ref: "calc_primary", calculation_type: "opt", converged: true, geometry_validation_status: "not_present", scf_stability_status: "not_present", level_of_theory: null, software: null },
                freq_calculation_ref: "calc_freq",
                sp_calculation_ref: "calc_sp",
            },
        }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [distinctRefs] }))))
        page()
        const card = (await screen.findByText("thm_distinct_refs")).closest("article") as HTMLElement
        expect(ddFor(card, "Primary calculation")).toBe("Calculation")
        expect(ddFor(card, "Frequency calculation")).toBe("Frequency calculation")
        expect(ddFor(card, "Single-point calculation")).toBe("Single-point energy")
        const hrefs = Array.from(card.querySelectorAll("dd a")).map((link) => link.getAttribute("href"))
        expect(hrefs).toEqual(expect.arrayContaining(["/calculations/calc_primary", "/calculations/calc_freq", "/calculations/calc_sp"]))
    })


    it("renders the thermo's OWN software/workflow-tool provenance when populated — never 'not recorded' for a served value", async () => {
        // Every other fixture in this file carries `software_release: null` /
        // `workflow_tool_release: null`, which would render "not recorded"
        // whether the API served the keys correctly or a regression dropped
        // them entirely — a null-only fixture cannot distinguish "served" from
        // "dropped". This is the one populated case.
        const [alpha, ...rest] = mockRecords()
        const populated = {
            ...alpha,
            thermo_ref: "thm_delta",
            provenance: {
                ...alpha.provenance,
                software_release: { software_release_ref: "srel_arkane", software: "Arkane", version: "1.0" },
                workflow_tool_release: { workflow_tool_release_ref: "wfr_arc", workflow_tool: "ARC", version: "1.1.0" },
            },
        }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [populated, ...rest] }))))
        page()
        await screen.findByText("thm_delta")
        const deltaCard = screen.getByText("thm_delta").closest("article") as HTMLElement
        expect(ddFor(deltaCard, "Software")).toBe("Arkane 1.0")
        expect(ddFor(deltaCard, "Workflow tool")).toBe("ARC 1.1.0")
    })

    it("never falls back to the calculation's software when the thermo's own is absent", async () => {
        // thm_alpha IS population A: primary_calculation.software is a real
        // Gaussian summary, but provenance.software_release is null. A
        // fixture where BOTH are null (as every other one in this file is)
        // cannot catch a fallback from software_release to
        // primary_calculation.software -- it never fires when there's
        // nothing to fall back to. This is the one fixture with the
        // combination that matters: thermo software absent, calculation
        // software present.
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        const alphaCard = screen.getByText("thm_alpha").closest("article") as HTMLElement
        expect(ddFor(alphaCard, "Software")).toBe("not recorded")
    })

    it("states honestly when no thermo records are deposited for this entry", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [] }))))
        page()
        expect(await screen.findByText("No thermochemistry records are deposited for this entry.")).toBeVisible()
    })

    it("distinguishes loading from a 404 archive response", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json({ detail: "not found" }, { status: 404 })))
        page()
        expect(screen.getByRole("heading", { name: "Loading thermochemistry…" })).toBeVisible()
        expect(await screen.findByRole("heading", { name: "Thermochemistry not found" })).toBeVisible()
    })

    it("says which records are on screen when the list is longer than the page, with the real deposit total as the headline count", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
            records: mockRecords().slice(0, 2),
            pagination: { offset: 0, limit: 2, returned: 2, total: 5 },
        }))))
        page()
        // "5 records" is the deposit total (`pagination.total`), never
        // `pagination.returned` (2) printed in its place, and the pager says
        // plainly which slice of the 5 is on screen.
        expect(await screen.findByText("5 records · review: 1 approved · 2 not reviewed")).toBeVisible()
        expect(screen.getByText("Showing 1\u20132 of 5 thermochemistry records.")).toBeVisible()
        expect(screen.queryByText(/^2 records/)).not.toBeInTheDocument()
    })

    it("pages the thermo list: Next asks the archive for the following window and shows those records", async () => {
        const seen: Array<{ offset: string | null; limit: string | null }> = []
        server.use(http.get(ENDPOINT, ({ request }) => {
            const url = new URL(request.url)
            const offset = url.searchParams.get("offset")
            const limit = url.searchParams.get("limit")
            seen.push({ offset, limit })
            const all = mockRecords()
            const start = offset ? Number(offset) : 0
            const size = limit ? Number(limit) : 2
            return HttpResponse.json(mockResponse({
                records: all.slice(start, start + size),
                pagination: { offset: start, limit: size, returned: all.slice(start, start + size).length, total: all.length },
            }))
        }))
        page()
        await screen.findByText("thm_alpha")
        const total = mockRecords().length
        expect(total).toBeGreaterThan(2)
        // The first request names no window (the archive's default page); the pager reads the window it was given.
        fireEvent.click(await screen.findByRole("button", { name: "Next" }))
        expect(await screen.findByText(`Showing 3\u2013${total} of ${total} thermochemistry records.`)).toBeVisible()
        expect(seen.at(-1)).toEqual({ offset: "2", limit: "2" })
        expect(screen.queryByText("thm_alpha")).not.toBeInTheDocument()
        // Last page: Next is disabled, Previous goes back to the start.
        expect(screen.getByRole("button", { name: "Next" })).toBeDisabled()
        fireEvent.click(screen.getByRole("button", { name: "Previous" }))
        expect(await screen.findByText("thm_alpha")).toBeInTheDocument()
        expect(seen.at(-1)).toEqual({ offset: "0", limit: "2" })
    })

    it("numbers the records of a later page after those of the earlier pages, not from 1 again", async () => {
        server.use(http.get(ENDPOINT, ({ request }) => {
            const url = new URL(request.url)
            const start = Number(url.searchParams.get("offset") ?? 0)
            const size = Number(url.searchParams.get("limit") ?? 2)
            const all = mockRecords()
            return HttpResponse.json(mockResponse({
                records: all.slice(start, start + size),
                pagination: { offset: start, limit: size, returned: all.slice(start, start + size).length, total: all.length },
            }))
        }))
        page()
        await screen.findByText("thm_alpha")
        const numberOf = () => screen.getAllByRole("heading", { level: 3 }).flatMap((heading) => (/thermo record (\d+)$/.exec(heading.textContent ?? "") ? [Number(/(\d+)$/.exec(heading.textContent ?? "")![1])] : []))
        expect(numberOf()).toEqual([1, 2])
        fireEvent.click(await screen.findByRole("button", { name: "Next" }))
        await screen.findByText(/Showing 3/)
        expect(numberOf()).toEqual([3])
    })

    function pagedHandler(seen: Array<{ offset: number; limit: number }>) {
        return http.get(ENDPOINT, ({ request }) => {
            const url = new URL(request.url)
            const start = Number(url.searchParams.get("offset") ?? 0)
            const size = Number(url.searchParams.get("limit") ?? 2)
            seen.push({ offset: start, limit: size })
            const all = mockRecords()
            return HttpResponse.json(mockResponse({
                records: all.slice(start, start + size),
                pagination: { offset: start, limit: size, returned: all.slice(start, start + size).length, total: all.length },
            }))
        })
    }

    function renderAt(hash: string) {
        return render(
            <MemoryRouter initialEntries={[`/${hash}`]}>
                <EntryThermoSection entryRef={entryRef} />
            </MemoryRouter>,
        )
    }

    it("opens on the page that holds the record a fragment names, when that record is not on the first page", async () => {
        const seen: Array<{ offset: number; limit: number }> = []
        server.use(pagedHandler(seen))
        renderAt("#thermo-heading-thm_gamma")
        expect(await screen.findByText("Showing 3\u20133 of 3 thermochemistry records.")).toBeVisible()
        expect(document.getElementById("thermo-heading-thm_gamma")).not.toBeNull()
        expect(screen.queryByText("thm_alpha")).not.toBeInTheDocument()
        expect(seen.at(-1)).toEqual({ offset: 2, limit: 2 })
    })

    it("finds a record a grouped card carries a suffix for", async () => {
        server.use(pagedHandler([]))
        renderAt("#thermo-heading-thm_gamma-group")
        expect(await screen.findByText("Showing 3\u20133 of 3 thermochemistry records.")).toBeVisible()
    })

    it("stays on the first page and says so when the fragment names a record the list does not hold", async () => {
        const seen: Array<{ offset: number; limit: number }> = []
        server.use(pagedHandler(seen))
        renderAt("#thermo-heading-thm_missing")
        expect(await screen.findByText("The linked record isn't in this list.")).toBeVisible()
        expect(screen.getByText("thm_alpha")).toBeInTheDocument()
        expect(screen.getByText("Showing 1\u20132 of 3 thermochemistry records.")).toBeVisible()
        expect(seen.length).toBeLessThanOrEqual(2)
        for (const request of seen) expect(request.offset).toBeGreaterThanOrEqual(0)
    })

    it("says the search was cut short when the list is longer than the walk reads", async () => {
        server.use(http.get(ENDPOINT, ({ request }) => {
            const url = new URL(request.url)
            const start = Number(url.searchParams.get("offset") ?? 0)
            const size = Number(url.searchParams.get("limit") ?? 2)
            const [template] = mockRecords()
            const records = Array.from({ length: size }, (_, index) => ({ ...template, thermo_ref: `thm_n${start + index}` }))
            return HttpResponse.json(mockResponse({ records, pagination: { offset: start, limit: size, returned: size, total: 5000 } }))
        }))
        renderAt("#thermo-heading-thm_missing")
        expect(await screen.findByText("The linked record isn't among the first records of this list that were searched.")).toBeVisible()
        expect(screen.getByText("Showing 1–2 of 5000 thermochemistry records.")).toBeVisible()
    })

    it("lets go of the list read when the tab goes away mid-read", async () => {
        let laterStarted = false
        let aborted = false
        server.use(http.get(ENDPOINT, async ({ request }) => {
            const url = new URL(request.url)
            const start = Number(url.searchParams.get("offset") ?? 0)
            if (start > 0) {
                laterStarted = true
                await new Promise<void>((resolve) => request.signal.addEventListener("abort", () => { aborted = true; resolve() }))
                return HttpResponse.json({}, { status: 499 })
            }
            const all = mockRecords()
            return HttpResponse.json(mockResponse({ records: all.slice(0, 2), pagination: { offset: 0, limit: 2, returned: 2, total: all.length } }))
        }))
        const view = renderAt("#thermo-heading-thm_gamma")
        await screen.findByText("thm_alpha")
        await waitFor(() => expect(laterStarted).toBe(true))
        view.unmount()
        await waitFor(() => expect(aborted).toBe(true))
    })

    it("lets the reader page away from the linked page and back without being moved again", async () => {
        server.use(pagedHandler([]))
        renderAt("#thermo-heading-thm_gamma")
        await screen.findByText("Showing 3\u20133 of 3 thermochemistry records.")
        fireEvent.click(screen.getByRole("button", { name: "Previous" }))
        expect(await screen.findByText("Showing 1\u20132 of 3 thermochemistry records.")).toBeVisible()
        await new Promise((resolve) => setTimeout(resolve, 50))
        expect(screen.getByText("Showing 1\u20132 of 3 thermochemistry records.")).toBeVisible()
        fireEvent.click(screen.getByRole("button", { name: "Next" }))
        expect(await screen.findByText("Showing 3\u20133 of 3 thermochemistry records.")).toBeVisible()
    })

    it("states what the server said about the list: its display order and the records it hid by default", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
            request: {
                sort: {
                    kind: "display_order",
                    keys: [
                        { key: "review_rank", direction: "asc", meaning: "review status: approved first; others after" },
                        { key: "created_at", direction: "desc", meaning: "deposition time, newest first" },
                    ],
                },
                hidden_by_default: { counts: { rejected: 2, deprecated: 1 }, include_with: {}, counted: "records" },
            },
        }))))
        page()
        expect(await screen.findByText("Not listed by default: 2 rejected and 1 deprecated thermochemistry records.")).toBeVisible()
        expect(screen.getByText(/^Order: approved first, then newest deposited first;/)).toBeVisible()
        expect(screen.getByText(/not a ranking or a recommendation/)).toBeVisible()
    })

    // Selecting conformer_2 must not leave another
    // conformer's record sitting there under a heading a reader has to read carefully to
    // notice. thm_alpha's own fixture traces to no primary calculation
    // conformer at all here; give it one that names conformer_1, select
    // conformer_2, and the panel must say plainly that conformer_2 has
    // nothing -- never silently show thm_alpha as though it belonged there.
    it("says plainly when the selected conformer has no thermo record, and demotes (never deletes) a record traced to a different one", async () => {
        const [alpha, ...rest] = mockRecords()
        const tracedToOne = { ...alpha, provenance: { ...alpha.provenance, conformer_group_ref: "cg_one" } }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [tracedToOne, ...rest.map((r) => ({ ...r, provenance: { ...r.provenance, conformer_group_ref: null } })) ] }))))
        page(conformerGroups[1], conformerGroups) // conformer_2 selected
        await screen.findByRole("heading", { name: "From Conformer Group 2" })

        const answer = screen.getByText("No thermo record traces to this conformer yet.")
        expect(answer).toBeVisible()
        expect(answer).toHaveClass("conformer-attribution-answer")
        const primaryGroup = screen.getByRole("heading", { name: "From Conformer Group 2" }).closest(".conformer-evidence-group") as HTMLElement
        expect(within(primaryGroup).queryByText("thm_alpha")).not.toBeInTheDocument()

        // thm_alpha is demoted, not deleted: reachable inside the collapsed
        // other-conformers disclosure.
        const otherDetails = document.querySelector(".conformer-attribution-other") as HTMLDetailsElement
        expect(otherDetails).not.toBeNull()
        expect(otherDetails.open).toBe(false)
        expect(within(otherDetails).getByText("thm_alpha")).toBeInTheDocument()
        expect(within(otherDetails).getByRole("heading", { name: "From Conformer Group 1" })).toBeInTheDocument()
    })

    it("renders the selected conformer's own thermo record plainly, with no other-conformers disclosure at all, when it's the only one that traces anywhere", async () => {
        const [alpha, ...rest] = mockRecords()
        const tracedToTwo = { ...alpha, provenance: { ...alpha.provenance, conformer_group_ref: "cg_two" } }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [tracedToTwo, ...rest.map((r) => ({ ...r, provenance: { ...r.provenance, conformer_group_ref: null } })) ] }))))
        page(conformerGroups[1], conformerGroups) // conformer_2 selected
        await screen.findByRole("heading", { name: "From Conformer Group 2" })
        const primaryGroup = screen.getByRole("heading", { name: "From Conformer Group 2" }).closest(".conformer-evidence-group") as HTMLElement
        expect(within(primaryGroup).getByText("thm_alpha")).toBeInTheDocument()
        expect(document.querySelector(".conformer-attribution-other")).toBeNull()
    })

    // `renderThermoRecords` (built by
    // `makeThermoGroupedRenderer`) groups by scientific fingerprint INSIDE
    // whatever record list it's called with -- and `ConformerAttributionGroups`
    // calls it once per bucket (this-conformer / other-conformer / no-link),
    // never once over the whole entry. No test proved that a record traced
    // to a DIFFERENT conformer than the selected one, but reporting
    // IDENTICAL H298/S298/NASA-7 values, stays its own ungrouped card in
    // its OWN bucket rather than being folded into a cross-bucket
    // "2 records with identical values" group.
    it("never groups two identical-value records together when they trace to DIFFERENT conformers -- each bucket groups its own records only", async () => {
        const [alpha] = mockRecords()
        const tracedToOne = { ...alpha, thermo_ref: "thm_g1", provenance: { ...alpha.provenance, conformer_group_ref: "cg_one" } }
        const tracedToTwo = { ...alpha, thermo_ref: "thm_g2", provenance: { ...alpha.provenance, conformer_group_ref: "cg_two" } }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [tracedToOne, tracedToTwo] }))))
        page(conformerGroups[0], conformerGroups) // conformer_1 selected

        await screen.findByRole("heading", { name: "From Conformer Group 1" })

        // The selected conformer's own bucket shows ONLY its own record,
        // as a plain (ungrouped) card -- never the "N records with
        // identical values" wrapper a same-bucket duplicate would get.
        const primaryGroup = screen.getByRole("heading", { name: "From Conformer Group 1" }).closest(".conformer-evidence-group") as HTMLElement
        expect(within(primaryGroup).getByText("thm_g1")).toBeInTheDocument()
        expect(within(primaryGroup).queryByText("thm_g2")).not.toBeInTheDocument()
        expect(within(primaryGroup).queryByText(/records with identical values/)).not.toBeInTheDocument()

        // The other-conformer record is demoted into its own collapsed
        // disclosure, same as any other cross-conformer record -- not
        // merged into the primary bucket's card just because the two
        // report the same numbers.
        const otherDetails = document.querySelector(".conformer-attribution-other") as HTMLDetailsElement
        expect(otherDetails).not.toBeNull()
        expect(within(otherDetails).getByText("thm_g2")).toBeInTheDocument()
        expect(within(otherDetails).queryByText("thm_g1")).not.toBeInTheDocument()
        expect(within(otherDetails).queryByText(/records with identical values/)).not.toBeInTheDocument()

        // Nowhere on the page do the two get grouped under one card --
        // the bug this test guards against would show exactly this text.
        expect(screen.queryByText(/records with identical values/)).not.toBeInTheDocument()
    })
})

// ---------------------------------------------------------------------------
// the
// provenance block renders "Level of theory ref"/"Statmech ref" as
// `.data` refs, like the calc refs two rows below on the
// same card -- a ref is a ref regardless of whether this page happens to
// link it.
// ---------------------------------------------------------------------------
describe("EntryThermoSection: the reproducibility assessment states what it was made under", () => {
    function renderWithAssessments(reproducibility: Record<string, unknown> | undefined) {
        const [alpha] = mockRecords()
        const record = reproducibility === undefined ? alpha : { ...alpha, assessments: { reproducibility } }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [record] }))))
        page()
    }
    const rubric = { rubric: "tckdb_reproducibility", current_rubric: "tckdb_reproducibility" }

    it("current: the grade and a current made-under line", async () => {
        renderWithAssessments({
            state: "current", grade: "rerunnable",
            made_under: { ...rubric, assessed_version: 1, current_version: 1, state: "current" },
        })
        await screen.findByRole("heading", { name: "Reproducibility assessment" })
        expect(screen.getByText("rerunnable")).toHaveClass("value-pill")
        expect(screen.getByText(/complete enough to attempt a rerun/)).toBeVisible()
        expect(document.querySelector('[data-component="made-under"]')).toHaveAttribute("data-state", "current")
    })

    it("stale under an older rubric version: a Stale badge and the current version", async () => {
        renderWithAssessments({
            state: "stale", grade: "described",
            made_under: { ...rubric, assessed_version: 1, current_version: 2, state: "stale", stale_reason: "rubric_version" },
        })
        await screen.findByRole("heading", { name: "Reproducibility assessment" })
        expect(screen.getByText("stale")).toBeVisible()
        expect(screen.getByText(/The current version is 2\. It has not been re-assessed under the current version\./)).toBeVisible()
    })

    it("version 0: stale, worded as having no recorded version", async () => {
        renderWithAssessments({
            state: "stale", grade: "described",
            made_under: { ...rubric, assessed_version: 0, current_version: 1, state: "stale", stale_reason: "rubric_version" },
        })
        await screen.findByRole("heading", { name: "Reproducibility assessment" })
        expect(screen.getByText(/no version recorded/)).toBeVisible()
    })

    it("unassessed: Not assessed, with no grade and no Stale badge", async () => {
        renderWithAssessments({ state: "unassessed", grade: null, made_under: { state: "unassessed" } })
        await screen.findByRole("heading", { name: "Reproducibility assessment" })
        expect(screen.getByText("not assessed")).toBeVisible()
        expect(screen.queryByText("stale")).toBeNull()
    })

    it("renders no assessment section when the API served none", async () => {
        renderWithAssessments(undefined)
        await screen.findByText("thm_alpha")
        expect(screen.queryByRole("heading", { name: /Reproducibility assessment/ })).toBeNull()
    })
})

describe("EntryThermoSection: trust and deposit warnings per record", () => {
    const TRUST = {
        review_status: "not_reviewed", trust_status: "partial",
        evidence: { passed_count: 1, possible_count: 3, rubric: "computed_thermo", rubric_version: 1, checks: { freq_source_present: "missing" }, hard_fail_reason: null },
    }
    const item = (message: string) => ({ code: "c", message, field: "thermo[*]", register_entry: 8, check_version: 1 })

    it("asks for trust and shows each record's own trust and its own warnings only", async () => {
        const [alpha, beta] = mockRecords()
        let includes: string[] = []
        server.use(http.get(ENDPOINT, ({ request }) => {
            includes = new URL(request.url).searchParams.getAll("include")
            return HttpResponse.json({
                ...mockResponse({ records: [{ ...alpha, trust: TRUST }, beta] }),
                record_warnings: [{ record_ref: alpha.thermo_ref, status: "recorded", items: [item("Alpha has a warning.")] }],
                deposit_warnings: [{ items: [item("The whole deposit has one.")] }],
            })
        }))
        page()
        await screen.findByText(alpha.thermo_ref)
        expect(includes).toEqual(expect.arrayContaining(["trust", "assessments"]))
        expect(screen.getAllByText("Alpha has a warning.")).toHaveLength(1)
        expect(screen.getAllByText("The whole deposit has one.")).toHaveLength(1)
        expect(screen.getAllByText("1 of 3 weighted checks passed")).toHaveLength(1)
        const card = screen.getByText("Alpha has a warning.").closest("article") as HTMLElement
        expect(card).toHaveTextContent(alpha.thermo_ref)
    })

    it("shows no warnings heading when none are served", async () => {
        const [alpha] = mockRecords()
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [alpha] }))))
        page()
        await screen.findByText(alpha.thermo_ref)
        expect(screen.queryByText("Deposit warnings")).toBeNull()
    })
})

describe("EntryThermoSection: provenance reads as words, never as refs", () => {
    it("has no Level of theory ref row, and reads the statmech link as 'linked' with no ref", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        const alphaCard = screen.getByText("thm_alpha").closest("article") as HTMLElement

        expect(Array.from(alphaCard.querySelectorAll("dt")).some((el) => el.textContent === "Level of theory ref")).toBe(false)
        expect(Array.from(alphaCard.querySelectorAll("dt")).some((el) => el.textContent === "Statmech ref")).toBe(false)
        expect(ddFor(alphaCard, "Statmech")).toBe("linked")
        const provenance = alphaCard.querySelector(".kv-list") as HTMLElement
        expect(provenance.textContent).not.toMatch(/lot_alpha|sm_alpha/)
    })

    it("shows 'none' for the statmech and every calculation ref of an UNLINKED record, in the card and in the table", async () => {
        const [alpha] = mockRecords()
        const unlinked = {
            ...alpha,
            thermo_ref: "thm_unlinked",
            provenance: {
                ...alpha.provenance,
                statmech_id: null,
                statmech_ref: null,
                primary_calculation: null,
                level_of_theory: null,
                freq_calculation_ref: null,
                sp_calculation_ref: null,
            },
        }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [unlinked] }))))
        page()
        await screen.findByText("thm_unlinked")
        const card = screen.getByText("thm_unlinked").closest("article") as HTMLElement

        expect(ddFor(card, "Statmech")).toBe("none")
        expect(ddFor(card, "Primary calculation")).toBe("none")
        expect(ddFor(card, "Frequency calculation")).toBe("none")
        expect(ddFor(card, "Single-point calculation")).toBe("none")
        expect(card.textContent).not.toContain("sm_alpha")
    })

    it("renders plain 'none' for the conformer, and no Level of theory ref row, when nothing is linked", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_beta")
        const betaCard = screen.getByText("thm_beta").closest("article") as HTMLElement

        expect(Array.from(betaCard.querySelectorAll("dt")).some((el) => el.textContent === "Level of theory ref")).toBe(false)
        expect(ddFor(betaCard, "Conformer")).toBe("none")
        // Software is the record's own nullable column, not a link.
        expect(ddFor(betaCard, "Software")).toBe("not recorded")
    })

    it("says 'not recorded' (not 'none') for the conformer of a record that IS linked but whose fields are NULL", async () => {
        const [alpha] = mockRecords()
        const linkedNoLevel = {
            ...alpha,
            provenance: { ...alpha.provenance, level_of_theory: null, primary_calculation: null, statmech_ref: "sm_alpha" },
            levels: null,
        }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [linkedNoLevel] }))))
        page()
        await screen.findByText("thm_alpha")
        const card = screen.getByText("thm_alpha").closest("article") as HTMLElement
        expect(Array.from(card.querySelectorAll("dt")).some((el) => el.textContent === "Level of theory ref")).toBe(false)
        expect(ddFor(card, "Conformer")).toBe("not recorded")
    })

    it("reads 'none' in the identical-group table's Statmech cell for unlinked records", async () => {
        const [alpha] = mockRecords()
        const unlinked = (ref: string) => ({
            ...alpha,
            thermo_ref: ref,
            provenance: {
                ...alpha.provenance,
                statmech_ref: null, primary_calculation: null, level_of_theory: null,
                freq_calculation_ref: null, sp_calculation_ref: null,
            },
            levels: null,
        })
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [unlinked("thm_u1"), unlinked("thm_u2")] }))))
        page()
        await screen.findByText("2 records with identical values")
        const refsTable = screen.getByRole("table", { name: "Records sharing these identical values" })
        const row = refsTable.querySelector("tbody tr") as HTMLElement
        expect(cellAt(row, "Record")).toBe("Record 1")
        expect(cellAt(row, "Statmech")).toBe("none")
        expect(cellAt(row, "Primary calculation")).toBe("none")
    })
})

// ---------------------------------------------------------------------------
// The Thermochemistry tab's ToC lists a NASA-7 Thermo
// record (for example) when it exists. `thm_alpha` in
// `mockRecords()` is nasa/NASA-7, `thm_beta` is nasa9/NASA-9, `thm_gamma` is
// wilhoit -- a fixture already shaped so a "which model kind is present"
// mistake (registering by `model_kind` alone rather than by whether the
// matching data block is actually non-null) would be unobservable no
// differently from a correct implementation, since every record here HAS
// the data its own `model_kind` names. See `EntryThermoSection.tsx`'s
// `hasModelKindData` for the case that isn't true of every record on the
// live archive (a declared kind outliving its data).
// ---------------------------------------------------------------------------
describe("EntryThermoSection: thermo records register in the ToC", () => {
    it("registers a NASA-7 thermo record as a ToC entry, linking to a real element id, when the record actually has NASA-7 data", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        pageWithToc()
        await screen.findByText("thm_alpha")

        // `findByRole`, not `getByRole`: the record text above renders on
        // the data commit, but a ToC entry registers from an effect that
        // lands a tick later -- under full-suite load that tick was
        // sometimes still pending, and the sync query missed the link.
        const link = await screen.findByRole("link", { name: "NASA 7-coefficient polynomial thermo record 1" })
        expect(link).toHaveAttribute("href", "#thermo-heading-thm_alpha")
        // The href doesn't merely look plausible -- the id it points to is
        // a real element actually on the page.
        expect(document.getElementById("thermo-heading-thm_alpha")).not.toBeNull()

        // The two other present model kinds register too, each under its
        // own label -- not just NASA-7.
        expect(await screen.findByRole("link", { name: "NASA 9-coefficient polynomial thermo record 2" }))
            .toHaveAttribute("href", "#thermo-heading-thm_beta")
        expect(await screen.findByRole("link", { name: "Wilhoit polynomial thermo record 3" }))
            .toHaveAttribute("href", "#thermo-heading-thm_gamma")
    })

    it("registers no NASA-7 ToC entry when no deposited record actually has NASA-7 data", async () => {
        // thm_gamma alone: wilhoit only, no nasa/nasa9/points anywhere in
        // this response.
        const [, , gamma] = mockRecords()
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [gamma] }))))
        pageWithToc()
        await screen.findByText("thm_gamma")

        // Positive check FIRST, and awaited: the ONE present model kind is
        // in the ToC, so registration has actually run by the time the
        // absence below is asserted. Asserting the absence before that
        // wait would pass trivially on an unregistered nav.
        expect(await screen.findByRole("link", { name: "Wilhoit polynomial thermo record" })).toBeVisible()
        expect(screen.queryByRole("link", { name: /NASA-7/ })).not.toBeInTheDocument()
    })

    it("does not register a ToC entry for a record whose declared model_kind has no matching data -- a claimed kind is not the same as data", async () => {
        // A record that CLAIMS nasa but whose `nasa` field is null -- the
        // defensive case `NasaBlock` already renders around ("No NASA-7
        // polynomial recorded for this record."). Checking `model_kind`
        // alone (ignoring whether the data is actually there) would
        // register this as a ToC entry pointing at that exact empty
        // message -- an empty destination, which a ToC entry must
        // never be.
        const [alpha] = mockRecords()
        const claimsNasaButEmpty = { ...alpha, thermo_ref: "thm_empty_nasa", nasa: null }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [claimsNasaButEmpty] }))))
        pageWithToc()
        await screen.findByText("thm_empty_nasa")

        // Positive check first, awaited: registration has run before the absence is asserted.
        expect(await screen.findByRole("link", { name: "Heat capacity vs. temperature" })).toBeVisible()
        expect(screen.queryByRole("link", { name: /NASA-7/ })).not.toBeInTheDocument()
        // Positive: the record itself still rendered (its own defensive
        // "No NASA-7 polynomial recorded" message), so this isn't "nothing
        // rendered at all" passing for the wrong reason.
        expect(screen.getByText("No NASA-7 polynomial recorded for this record.")).toBeVisible()
    })

    it("numbers two records of the same model kind by their place in the list rather than repeating one label", async () => {
        const [alpha, beta, gamma] = mockRecords()
        const secondNasa = { ...gamma, thermo_ref: "thm_delta", model_kind: "nasa", nasa: alpha.nasa, nasa9: null, wilhoit: null, points: null }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [alpha, beta, gamma, secondNasa] }))))
        pageWithToc()
        await screen.findByText("thm_delta")

        const first = await screen.findByRole("link", { name: "NASA 7-coefficient polynomial thermo record 1" })
        const second = await screen.findByRole("link", { name: "NASA 7-coefficient polynomial thermo record 4" })
        // Absence asserted after the positive waits, so the nav has registered.
        expect(screen.queryByRole("link", { name: "NASA 7-coefficient polynomial thermo record" })).not.toBeInTheDocument()
        expect(document.getElementById("thermo-heading-thm_delta")).toHaveTextContent("NASA 7-coefficient polynomial thermo record 4")
        expect(first).toHaveAttribute("href", "#thermo-heading-thm_alpha")
        expect(second).toHaveAttribute("href", "#thermo-heading-thm_delta")
    })
})

// ---------------------------------------------------------------------------
// Seven byte-identical thermo records render as one card, not fourteen
// full cards (12,000px of scrolling to learn one fact).
// `domain/identicalRecordGroups.ts`'s `thermoRecordFingerprint`
// compares model_kind, scientific_origin, H298/S298 (+ uncertainties), the
// full model block (nasa/nasa9/wilhoit/points), and the record's own
// temperature range -- never ref, date, review status, or provenance.
// ---------------------------------------------------------------------------
describe("EntryThermoSection: identical-value records group under one card", () => {
    /** Three clones of thm_alpha, identical in every fingerprinted field,
     *  differing only in `thermo_ref` and one PROVENANCE field
     *  (`provenance.software_release`) -- the worked case:
     *  provenance that differs across identical-value records must stay
     *  visible even though the records are grouped. */
    function identicalClones() {
        const [alpha] = mockRecords()
        return [
            { ...alpha, thermo_ref: "thm_g1", provenance: { ...alpha.provenance, software_release: null } },
            { ...alpha, thermo_ref: "thm_g2", provenance: { ...alpha.provenance, software_release: null } },
            { ...alpha, thermo_ref: "thm_g3", provenance: { ...alpha.provenance, software_release: { software_release_ref: "srel_arkane", software: "Arkane", version: "1.0" } } },
        ]
    }

    it("groups records reporting identical H298/S298/NASA-7 coefficients under one card, listing every ref", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: identicalClones() }))))
        page()
        await screen.findByText("3 records with identical values")

        // Exactly ONE group card -- never three separate ones.
        expect(document.querySelectorAll("article.identical-record-group")).toHaveLength(1)
        const groupCard = document.querySelector("article.identical-record-group") as HTMLElement
        // The group's OWN heading, scoped to its own heading row (not the
        // three member headings nested inside the collapsed "show all"
        // detail -- jsdom's default queries do not filter those out by
        // visibility, so this reads the DOM structure directly instead).
        const ownHeadingRow = groupCard.querySelector(":scope > .science-record-heading") as HTMLElement
        expect(ownHeadingRow.querySelector("h3")?.textContent).toBe("NASA 7-coefficient polynomial thermo record 1")
        // Every record is still listed, by number, in the always-visible
        // group table (not hidden behind "show all"), with no ref printed.
        const refsTable = within(groupCard).getByRole("table", { name: "Records sharing these identical values" })
        expect(within(refsTable).getAllByRole("columnheader")[0]).toHaveTextContent("Record")
        expect(within(refsTable).getByText("Record 1")).toBeInTheDocument()
        expect(within(refsTable).getByText("Record 2")).toBeInTheDocument()
        expect(within(refsTable).getByText("Record 3")).toBeInTheDocument()
        expect(refsTable.textContent).not.toMatch(/thm_g/)
        // The shared scientific content itself renders once in the group's
        // own body (outside the collapsed detail) -- not once per record.
        const detail = groupCard.querySelector(".identical-record-group-detail") as HTMLElement
        const bodyOutsideDetail = Array.from(groupCard.querySelectorAll("dd"))
            .filter((el) => !detail.contains(el))
            .filter((el) => el.textContent === "111.10 kJ/mol")
        expect(bodyOutsideDetail).toHaveLength(1)
    })

    it("keeps provenance that differs across an identical-value group visible per ref, never collapsed away by grouping", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: identicalClones() }))))
        page()
        await screen.findByText("3 records with identical values")
        const refsTable = screen.getByRole("table", { name: "Records sharing these identical values" })
        const rows = within(refsTable).getAllByRole("row").slice(1)
        const g1Row = rows.find((row) => cellAt(row, "Record") === "Record 1")!
        const g3Row = rows.find((row) => cellAt(row, "Record") === "Record 3")!
        // The fitting program is named in the method cell, after the divider; a record that names none has no divider.
        const programs = (row: HTMLElement) => row.querySelector(".method-cell-programs")?.textContent ?? ""
        expect(programs(g1Row)).not.toContain("Arkane")
        expect(programs(g3Row)).toContain("Arkane")
    })

    it("gives every element of the page one id, the group table's rows and the member cards' headings included", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: identicalClones() }))))
        page()
        await screen.findByText("3 records with identical values")
        const ids = [...document.querySelectorAll("[id]")].map((node) => node.id)
        expect(new Set(ids).size).toBe(ids.length)
        expect(document.getElementById("identical-thm_g1")).not.toBeNull()
        expect(document.getElementById("thermo-heading-thm_g1")).not.toBeNull()
    })

    it("show-all is a real disclosure, closed by default, that mounts every member's own full card underneath the group card", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: identicalClones() }))))
        page()
        await screen.findByText("3 records with identical values")

        const detail = screen.getByText("Show all 3 records individually").closest("details") as HTMLDetailsElement
        expect(detail.open).toBe(false)
        // Three member cards mounted inside it -- one full `<article>` per
        // record in the group, each anchored by its own heading id.
        const memberCards = within(detail).getAllByRole("article") as HTMLElement[]
        expect(memberCards).toHaveLength(3)
        const memberIds = memberCards.map((card) => card.querySelector("h3")?.id)
        expect(memberIds.sort()).toEqual(["thermo-heading-thm_g1", "thermo-heading-thm_g2", "thermo-heading-thm_g3"])

        fireEvent.click(screen.getByText("Show all 3 records individually"))
        expect(detail.open).toBe(true)
    })

    it("never wraps a lone record in a '1 identical' group -- a single record renders as a plain card", async () => {
        const [alpha] = mockRecords()
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [alpha] }))))
        page()
        await screen.findByText("thm_alpha")
        expect(screen.queryByText(/records with identical values/)).not.toBeInTheDocument()
        expect(screen.queryByText(/Show all \d+ records individually/)).not.toBeInTheDocument()
        expect(screen.queryByText("Records in this group")).not.toBeInTheDocument()
    })

    it("keeps records that differ in ANY scientific value as separate cards, never grouped", async () => {
        // The file's own mockRecords() fixture: three records deliberately
        // differing in every field under test (see its own docstring) --
        // no grouping should occur at all.
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        expect(screen.queryByText(/records with identical values/)).not.toBeInTheDocument()
        expect(screen.getByText("thm_alpha")).toBeInTheDocument()
        expect(screen.getByText("thm_beta")).toBeInTheDocument()
        expect(screen.getByText("thm_gamma")).toBeInTheDocument()
    })

    /**
     * Three clones sharing every fingerprinted field (including LoT) but
     * citing THREE DIFFERENT primary/freq/SP calculations and three
     * different statmech refs -- the live bug this fix was written
     * against: the group card must not print `records[0]`'s
     * provenance under an unqualified "Provenance" heading as though it
     * held for all three, which is false the moment the records cite
     * different calculations.
     */
    function clonesWithDifferentCalculations() {
        const [alpha] = mockRecords()
        return ["c1", "c2", "c3"].map((suffix) => ({
            ...alpha,
            thermo_ref: `thm_${suffix}`,
            provenance: {
                ...alpha.provenance,
                primary_calculation: { ...alpha.provenance.primary_calculation, calculation_ref: `calc_${suffix}_primary` },
                freq_calculation_ref: `calc_${suffix}_freq`,
                sp_calculation_ref: `calc_${suffix}_sp`,
                statmech_ref: `sm_${suffix}`,
            },
        }))
    }

    it("lists each record's OWN primary/freq/SP calculation and statmech ref in the group table, on the card, without expanding anything -- never one record's provenance standing in for the whole group", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: clonesWithDifferentCalculations() }))))
        page()
        await screen.findByText("3 records with identical values")

        const groupCard = document.querySelector("article.identical-record-group") as HTMLElement
        const detail = groupCard.querySelector(".identical-record-group-detail") as HTMLElement
        const refsTable = within(groupCard).getByRole("table", { name: "Records sharing these identical values" })
        // Reachable WITHOUT expanding "Show all" -- the table sits outside
        // the collapsed detail entirely.
        expect(detail.contains(refsTable)).toBe(false)

        const rows = within(refsTable).getAllByRole("row").slice(1)
        expect(rows).toHaveLength(3)

        for (const [index, suffix] of ["c1", "c2", "c3"].entries()) {
            const row = rows[index]
            expect(cellAt(row, "Record")).toBe(`Record ${index + 1}`)
            // Each record's own calculations stay distinct: same words, own link target.
            expect(cellAt(row, "Primary calculation")).toBe("Optimisation")
            expect(cellAt(row, "Freq calculation")).toBe("Frequency calculation")
            expect(cellAt(row, "SP calculation")).toBe("Single-point energy")
            const hrefs = Array.from(row.querySelectorAll('a[href^="/calculations/"]')).map((link) => link.getAttribute("href"))
            expect(hrefs).toEqual([`/calculations/calc_${suffix}_primary`, `/calculations/calc_${suffix}_freq`, `/calculations/calc_${suffix}_sp`])
            expect(cellAt(row, "Statmech")).toBe("linked")
            expect(row.textContent).not.toMatch(/calc_|sm_/)
        }

        // The shared body (outside the table, outside "Show all") never
        // attributes any ONE record's provenance to the group -- no
        // "Provenance" block renders there at all.
        const provenanceHeadingsOutsideDetail = Array.from(groupCard.querySelectorAll("h4"))
            .filter((heading) => heading.textContent === "Provenance" && !detail.contains(heading))
        expect(provenanceHeadingsOutsideDetail).toHaveLength(0)
    })

    /**
     * The group-refs table must not show the same calculation ref
     * twice, once under "Primary calculation" and again under a second
     * role's column. The SP
     * column repeats the Primary ref (an SP-from-optimization
     * record cites the same job for both roles), not the Freq
     * column (a frequency job is a structurally separate calculation run).
     * The dedup is applied to BOTH columns identically rather than
     * hard-coded to SP, so it stays correct if a record's Freq ref
     * ever does collapse onto Primary; this fixture exercises that Freq
     * "same" branch directly.
     */
    function cloneWithMixedCalculationOverlap() {
        const [alpha] = mockRecords()
        // A second clone, identical in every fingerprinted (H298/S298/
        // NASA-7) field to the first -- required for either row to reach
        // the group-refs table at all (a lone record renders as a plain
        // card with no such table, per the "never wraps a lone record"
        // test above).
        // Also carries a null Freq ref -- the group table's third branch
        // (no other test covers "not recorded" in this table).
        const plain = { ...alpha, thermo_ref: "thm_plain", provenance: { ...alpha.provenance, freq_calculation_ref: null } }
        const overlap = {
            ...alpha,
            thermo_ref: "thm_overlap",
            provenance: {
                ...alpha.provenance,
                primary_calculation: { ...alpha.provenance.primary_calculation, calculation_ref: "calc_shared" },
                // SAME as primary -- collapses to "same as primary".
                freq_calculation_ref: "calc_shared",
                // DIFFERENT from primary -- keeps its own ref/link.
                sp_calculation_ref: "calc_distinct_sp",
            },
        }
        return [plain, overlap]
    }

    it("collapses a Freq/SP calculation cell to 'same as primary' when it cites the SAME calculation as Primary, but keeps a differing ref linked in full", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: cloneWithMixedCalculationOverlap() }))))
        page()
        await screen.findByText("2 records with identical values")

        const refsTable = screen.getByRole("table", { name: "Records sharing these identical values" })
        const tableRows = within(refsTable).getAllByRole("row").slice(1)
        const row = tableRows.find((candidate) => cellAt(candidate, "Record") === "Record 2") as HTMLElement

        // Primary keeps its own link, in words -- the anchor every other
        // column is compared against.
        expect(cellAt(row, "Primary calculation")).toBe("Optimisation")
        expect(within(row).getByRole("link", { name: "Calculation: Optimisation" })).toHaveAttribute("href", "/calculations/calc_shared")

        // Freq cites the IDENTICAL calculation -- collapsed to prose, never a
        // second link to the same record.
        expect(cellAt(row, "Freq calculation")).toBe("same as primary")
        expect(row.querySelectorAll('a[href="/calculations/calc_shared"]')).toHaveLength(1)

        // SP cites a DIFFERENT calculation -- stays its own link, never hidden or
        // collapsed just because a sibling column collapsed.
        expect(cellAt(row, "SP calculation")).toBe("Single-point energy")
        expect(within(row).getByRole("link", { name: "Calculation: Single-point energy" })).toHaveAttribute("href", "/calculations/calc_distinct_sp")

        // The sibling row's null Freq ref hits the cell's third branch --
        // "none" (an absent link reads "none", never a borrowed ref),
        // plain text, never a link and never confused with the "same as
        // primary" collapse (a null ref is not a match).
        const plainRow = tableRows.find((candidate) => cellAt(candidate, "Record") === "Record 1") as HTMLElement
        expect(cellAt(plainRow, "Freq calculation")).toBe("none")
        const plainFreqCell = cellEl(plainRow, "Freq calculation")
        expect(within(plainFreqCell).queryByRole("link")).toBeNull()
    })

    it("shows the shared Geometry/Frequencies/Energy levels once on the group card -- it is in the identity fingerprint, so every grouped record has it", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: clonesWithDifferentCalculations() }))))
        page()
        await screen.findByText("3 records with identical values")
        const groupCard = document.querySelector("article.identical-record-group") as HTMLElement
        // Positive: the levels facts are ON the group card, outside the
        // collapsed per-record detail -- not merely "no Provenance heading".
        // Query the dl by its own aria-label: the collapsed per-record detail
        // also contains a <dt>Geometry</dt> inside each ProvenanceBlock, so a
        // text query alone would match twice.
        const shared = groupCard.querySelector('dl[aria-label="Shared levels of theory"]') as HTMLElement | null
        expect(shared).not.toBeNull()
        expect(within(shared as HTMLElement).getByText("Geometry", { selector: "dt" })).toBeInTheDocument()
        expect(within(shared as HTMLElement).getByText("Frequencies", { selector: "dt" })).toBeInTheDocument()
        expect(within(shared as HTMLElement).getByText("Energy", { selector: "dt" })).toBeInTheDocument()
        expect(within(shared as HTMLElement).getByText("all at the same level")).toBeInTheDocument()
        expect((shared as HTMLElement).closest(".identical-record-group-detail")).toBeNull()
    })

    it("never mints a duplicate DOM id between the group card's own elements and the same representative record's card inside 'Show all'", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: identicalClones() }))))
        page()
        await screen.findByText("3 records with identical values")
        // Expand "Show all" so the representative's own (unmodified) card
        // -- and its ids -- are actually mounted alongside the group's.
        fireEvent.click(screen.getByText("Show all 3 records individually"))

        const idCounts = new Map<string, number>()
        document.querySelectorAll("[id]").forEach((el) => {
            idCounts.set(el.id, (idCounts.get(el.id) ?? 0) + 1)
        })
        const duplicates = [...idCounts.entries()].filter(([, count]) => count > 1)
        expect(duplicates).toEqual([])
    })
})

describe("EntryThermoSection: design-system adoption (design/species-entry)", () => {
    // Same four invariants as `EntryStatmechSection.test.tsx`'s matching
    // block, checked against this tab's own disclosures ("Full checklist",
    // "Show all N records individually") and record tables (NASA-7,
    // NASA-9) -- rendering the real component tree, not inferred from
    // source text.

    it("never renders an <h2>/<h3>/<h4> inside a <summary>", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        document.querySelectorAll("details > summary").forEach((summary) => fireEvent.click(summary))
        const headingsInsideSummaries = document.querySelectorAll("summary h1, summary h2, summary h3, summary h4, summary h5, summary h6")
        expect(headingsInsideSummaries).toHaveLength(0)
    })

    // The "N records · review: …"
    // line carries `.records-note` (layout-only, entry-science.css) at
    // every call site, but must ALSO carry `.note` (design-system.css) --
    // `.records-note` is margin-only, so without `.note`
    // this line falls back to 16px unstyled body ink with no
    // max-width.
    it("the 'N records · review: …' line renders through .note, not a bare unstyled paragraph", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        const recordsNote = document.querySelector(".records-note")
        expect(recordsNote).not.toBeNull()
        expect(recordsNote!.className.split(" ")).toContain("note")
    })

    it("every <details> on this tab (Full checklist, evidence-completeness) is the shared Disclosure component -- carries the `disclosure` class", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        const detailsElements = Array.from(document.querySelectorAll("details"))
        expect(detailsElements.length).toBeGreaterThan(0)
        for (const details of detailsElements) {
            expect(details.className.split(" ")).toContain("disclosure")
        }
    })

    it("'not reviewed' renders in exactly one pill style -- .value-pill--muted, never .review-badge", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        const notReviewedPills = screen.getAllByText("not reviewed")
        expect(notReviewedPills.length).toBeGreaterThan(0)
        for (const pill of notReviewedPills) {
            expect(pill.className.split(" ")).toContain("value-pill--muted")
            expect(pill.className.split(" ")).not.toContain("review-badge")
        }
    })

    it("every record table on this tab (NASA-7, NASA-9) is the shared .data-table primitive inside .table-scroll, never .stage-table or a stacked fallback", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        const tables = Array.from(document.querySelectorAll("table"))
        expect(tables.length).toBeGreaterThanOrEqual(2) // NASA-7 (thm_alpha) + NASA-9 (thm_beta)
        for (const table of tables) {
            expect(table.className.split(" ")).toContain("data-table")
            expect(table.className.split(" ")).not.toContain("stage-table")
            expect(table.closest(".table-scroll")).not.toBeNull()
        }
    })
})

// ---------------------------------------------------------------------------
// A thermo record can use different levels of
// theory for its optimised geometry, its frequencies, and its electronic
// energy. These prove `domain/productLevels.ts`'s rendering rule end to end
// on the thermo surface, mirroring `EntryStatmechSection.test.tsx`'s own
// coverage: ALWAYS three labelled facts -- Geometry/Frequencies/Energy --
// never collapsed to one "Level of theory" fact even when all three agree, and
// read identically whether the server sends the additive `levels` field
// directly or this client derives it from `source_calculations[]` roles
// (thermo's own eager field -- no separate include token, unlike
// statmech's).
// ---------------------------------------------------------------------------
const geomLot = { method: "b3lyp", basis: "def2tzvp", display: "b3lyp/def2tzvp", level_of_theory_ref: "lot_geom" }
const energyLot = { method: "ccsd(t)", basis: "cc-pvtz", display: "ccsd(t)/cc-pvtz", level_of_theory_ref: "lot_energy" }

function levelsRecord(overrides: Record<string, unknown> = {}) {
    return {
        thermo_ref: "thm_alpha",
        scientific_origin: "computed",
        model_kind: "nasa",
        review: { status: "not_reviewed", reviewed_at: null, reviewer_kind: null },
        supersession: null,
        h298_kj_mol: 111.1,
        s298_j_mol_k: 222.2,
        h298_uncertainty_kj_mol: null,
        s298_uncertainty_j_mol_k: null,
        nasa: {
            t_low: 100, t_mid: 1000, t_high: 3000,
            low_temperature_coefficients: [1, 2, 3, 4, 5, 6, 7],
            high_temperature_coefficients: [8, 9, 10, 11, 12, 13, 14],
        },
        nasa9: null,
        wilhoit: null,
        points: null,
        temperature_coverage: null,
        evidence_completeness: { score: 6, max: 8, checklist: {} },
        provenance: {
            primary_calculation: null,
            level_of_theory: geomLot,
            software_release: null,
            workflow_tool_release: null,
            statmech_ref: null,
            freq_calculation_ref: null,
            sp_calculation_ref: null,
        },
        group_additivity: null,
        ...overrides,
    }
}

describe("EntryThermoSection -- geometry/frequency/energy levels of theory", () => {
    it("still renders all three Geometry/Frequencies/Energy facts, plus an 'all at the same level' note, when the record carries no source_calculations (oldest fallback: provenance.level_of_theory reused for all three)", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records: [levelsRecord()] }))))
        page()
        const card = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        await within(card).findByText("Geometry", { selector: "dt" })
        expect(ddFor(card, "Geometry")).toBe("b3lyp/def2tzvp")
        expect(ddFor(card, "Frequencies")).toBe("b3lyp/def2tzvp")
        expect(ddFor(card, "Energy")).toBe("b3lyp/def2tzvp")
        expect(within(card).queryByText("Level of theory", { selector: "dt" })).not.toBeInTheDocument()
        expect(within(card).getByText("all at the same level")).toBeInTheDocument()
    })

    // `productLevelsAgree` alone treats all-three-`null` as
    // agreeing (a shared "not recorded" fact, correct for its OTHER
    // callers) -- reachable here via a literature-origin thermo record
    // with no `levels`, no `source_calculations`, and no
    // `provenance.level_of_theory` at all (`thermoRecordProductLevels`'s
    // own fallback chain bottoms out at `EMPTY_PRODUCT_LEVELS` in that
    // case). Without the extra non-null guard, this would print "not
    // recorded" three times followed by "all at the same level" -- a
    // claim ("compared and found equal") this case never actually
    // established.
    it("shows three 'not recorded' facts but NO 'all at the same level' note when the record carries no levels at all", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
            records: [levelsRecord({
                provenance: {
                    primary_calculation: null,
                    level_of_theory: null,
                    software_release: null,
                    workflow_tool_release: null,
                    statmech_ref: null,
                    freq_calculation_ref: null,
                    sp_calculation_ref: null,
                },
            })],
        }))))
        page()
        const card = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        await within(card).findByText("Geometry", { selector: "dt" })
        expect(ddFor(card, "Geometry")).toBe("not recorded")
        expect(ddFor(card, "Frequencies")).toBe("not recorded")
        expect(ddFor(card, "Energy")).toBe("not recorded")
        expect(within(card).queryByText("all at the same level")).not.toBeInTheDocument()
    })

    it("expands to Geometry/Frequencies/Energy facts, with a note under Energy, when source_calculations puts sp at a different level than opt/freq", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
            records: [levelsRecord({
                source_calculations: [
                    { role: "opt", calculation_ref: "calc_opt", level_of_theory: geomLot },
                    { role: "freq", calculation_ref: "calc_freq", level_of_theory: geomLot },
                    { role: "sp", calculation_ref: "calc_sp", level_of_theory: energyLot },
                ],
            })],
        }))))
        page()
        const card = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        await within(card).findByText("Geometry", { selector: "dt" })
        expect(ddFor(card, "Geometry")).toBe("b3lyp/def2tzvp")
        expect(ddFor(card, "Frequencies")).toBe("b3lyp/def2tzvp")
        expect(ddFor(card, "Energy")).toContain("ccsd(t)/cc-pvtz")
        expect(ddFor(card, "Energy")).toContain("single point on the optimised geometry")
        expect(within(card).queryByText("Level of theory", { selector: "dt" })).not.toBeInTheDocument()
        // The single-record "Level of theory ref" row is dropped once three
        // distinct levels (and so up to three distinct refs) are in play --
        // no one of them is "the" ref this row could report.
        expect(within(card).queryByText("Level of theory ref", { selector: "dt" })).not.toBeInTheDocument()
    })

    it("renders the agreeing case identically whether the server sends `levels` directly or this client derives it from source_calculations", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
            records: [levelsRecord({ levels: { geometry: geomLot, frequency: geomLot, energy: geomLot, energy_source: "opt" } })],
        }))))
        page()
        const card = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        await within(card).findByText("Geometry", { selector: "dt" })
        expect(ddFor(card, "Geometry")).toBe("b3lyp/def2tzvp")
        expect(ddFor(card, "Frequencies")).toBe("b3lyp/def2tzvp")
        expect(ddFor(card, "Energy")).toBe("b3lyp/def2tzvp")
        expect(within(card).queryByText("Level of theory", { selector: "dt" })).not.toBeInTheDocument()
        expect(within(card).getByText("all at the same level")).toBeInTheDocument()
    })

    it("renders the differing case identically whether the server sends `levels` directly or this client derives it from source_calculations", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
            records: [levelsRecord({ levels: { geometry: geomLot, frequency: geomLot, energy: energyLot, energy_source: "sp" } })],
        }))))
        page()
        const card = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        await within(card).findByText("Geometry", { selector: "dt" })
        expect(ddFor(card, "Geometry")).toBe("b3lyp/def2tzvp")
        expect(ddFor(card, "Frequencies")).toBe("b3lyp/def2tzvp")
        expect(ddFor(card, "Energy")).toContain("ccsd(t)/cc-pvtz")
        expect(ddFor(card, "Energy")).toContain("single point on the optimised geometry")
    })

    it("shows a composite/imported energy_source as a muted pill, not a note", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
            records: [levelsRecord({ levels: { geometry: geomLot, frequency: geomLot, energy: null, energy_source: "imported" } })],
        }))))
        page()
        const card = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        await within(card).findByText("Geometry", { selector: "dt" })
        const energyDt = Array.from(card.querySelectorAll("dt")).find((el) => el.textContent === "Energy")!
        const energyDd = energyDt.nextElementSibling as HTMLElement
        expect(within(energyDd).getByText("imported")).toHaveClass("value-pill", "value-pill--muted")
        expect(energyDd).not.toHaveTextContent("single point on the optimised geometry")
    })

    it("shows an UNRECOGNISED energy_source ('ambiguous', not composite/imported/opt/sp) as a muted pill too, never 'not recorded'", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
            records: [levelsRecord({ levels: { geometry: geomLot, frequency: geomLot, energy: null, energy_source: "ambiguous" } })],
        }))))
        page()
        const card = (await screen.findByText("thm_alpha")).closest("article") as HTMLElement
        await within(card).findByText("Geometry", { selector: "dt" })
        const energyDt = Array.from(card.querySelectorAll("dt")).find((el) => el.textContent === "Energy")!
        const energyDd = energyDt.nextElementSibling as HTMLElement
        expect(within(energyDd).getByText("ambiguous")).toHaveClass("value-pill", "value-pill--muted")
        expect(energyDd).not.toHaveTextContent("not recorded")
    })

    describe("in the identical-values group", () => {
        function threeIdenticalRecords(perRecordOverrides: Record<string, unknown>[]) {
            return perRecordOverrides.map((overrides, index) => levelsRecord({
                thermo_ref: `thm_g${index + 1}`,
                ...overrides,
            }))
        }

        it("lifts one shared Geometry/Frequencies/Energy fact above the table, and still shows three columns in the table, when every member's own levels agree with every other member's", async () => {
            server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
                records: threeIdenticalRecords([{}, {}, {}]),
            }))))
            page()
            await screen.findByText("3 records with identical values")
            const groupCard = document.querySelector("article.identical-record-group") as HTMLElement
            const shared = groupCard.querySelector('dl[aria-label="Shared levels of theory"]') as HTMLElement
            expect(shared).not.toBeNull()
            expect(within(shared).getByText("Geometry", { selector: "dt" })).toBeInTheDocument()
            expect(ddFor(shared, "Geometry")).toBe("b3lyp/def2tzvp")
            expect(ddFor(shared, "Frequencies")).toBe("b3lyp/def2tzvp")
            expect(ddFor(shared, "Energy")).toBe("b3lyp/def2tzvp")
            expect(within(shared).getByText("all at the same level")).toBeInTheDocument()

            // The table names the method in one column, not one column per stage.
            const refsTable = within(groupCard).getByRole("table", { name: "Records sharing these identical values" })
            const headers = within(refsTable).getAllByRole("columnheader").map((cell) => cell.textContent)
            expect(headers).toContain("Method")
            expect(headers).not.toEqual(expect.arrayContaining(["Geometry", "Frequencies"]))
            expect(headers).not.toContain("Level of theory")
        })

        it("shows nothing above the table, but each member's own method in it, the moment any one member's own energy level disagrees", async () => {
            server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
                records: threeIdenticalRecords([
                    {},
                    {},
                    {
                        source_calculations: [
                            { role: "opt", calculation_ref: "calc_opt_g3", level_of_theory: geomLot },
                            { role: "sp", calculation_ref: "calc_sp_g3", level_of_theory: energyLot },
                        ],
                    },
                ]),
            }))))
            page()
            await screen.findByText("3 records with identical values")
            const groupCard = document.querySelector("article.identical-record-group") as HTMLElement

            // No lifted shared fact -- the group's members don't all agree.
            expect(groupCard.querySelector('dl[aria-label="Shared levels of theory"]')).toBeNull()

            const refsTable = within(groupCard).getByRole("table", { name: "Records sharing these identical values" })
            const g3Row = within(refsTable).getByText("Record 3", { selector: "th" }).closest("tr") as HTMLElement
            expect(cellAt(g3Row, "Method")).toContain("ccsd(t)/cc-pvtz")
            const g1Row = within(refsTable).getByText("Record 1", { selector: "th" }).closest("tr") as HTMLElement
            expect(cellAt(g1Row, "Method")).toContain("b3lyp/def2tzvp")
            expect(cellAt(g1Row, "Method")).not.toContain("ccsd(t)/cc-pvtz")
        })

        it("says in each sp-sourced row's details that the energy is a single point on the optimised geometry", async () => {
            server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
                records: threeIdenticalRecords([
                    { levels: { geometry: geomLot, frequency: geomLot, energy: geomLot, energy_source: "sp" } },
                    { levels: { geometry: geomLot, frequency: geomLot, energy: energyLot, energy_source: "sp" } },
                    { levels: { geometry: geomLot, frequency: geomLot, energy: geomLot, energy_source: "sp" } },
                ]),
            }))))
            page()
            await screen.findByText("3 records with identical values")
            const refsTable = screen.getByRole("table", { name: "Records sharing these identical values" })
            await within(refsTable).findByText("Record 1", { selector: "th" })
            for (const name of ["Record 1", "Record 2", "Record 3"]) {
                const row = within(refsTable).getByText(name, { selector: "th" }).closest("tr") as HTMLElement
                // One row's details are open at a time.
                fireEvent.click(within(row).getByRole("button", { name: new RegExp(`^Method of ${name}:`) }))
                expect(within(refsTable).getAllByText("Energy: single point on the optimised geometry")).toHaveLength(1)
            }
        })

        it("shows an unrecognised energy_source as a muted pill in the row's details, never nothing", async () => {
            server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
                records: threeIdenticalRecords([
                    { levels: { geometry: geomLot, frequency: geomLot, energy: null, energy_source: "ambiguous" } },
                    { levels: { geometry: geomLot, frequency: geomLot, energy: energyLot, energy_source: "sp" } },
                    { levels: { geometry: geomLot, frequency: geomLot, energy: energyLot, energy_source: "sp" } },
                ]),
            }))))
            page()
            await screen.findByText("3 records with identical values")
            const refsTable = screen.getByRole("table", { name: "Records sharing these identical values" })
            const g1Row = within(refsTable).getByText("Record 1", { selector: "th" }).closest("tr") as HTMLElement
            fireEvent.click(within(g1Row).getByRole("button", { name: /^Method of Record 1:/ }))
            expect(within(refsTable).getByText("ambiguous")).toHaveClass("value-pill", "value-pill--muted")
        })
    })

    it("says 'every' only when the whole list is on screen: a page of a longer list says it is the records on this page, in the intro and the chart", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({
            records: mockRecords().slice(0, 2),
            pagination: { offset: 0, limit: 2, returned: 2, total: 5 },
        }))))
        page()
        await screen.findByText("thm_alpha")
        expect(screen.getByText(/The 2 thermo records on this page \(of 5 deposited for this entry\), each shown independently/)).toBeVisible()
        expect(screen.getByText(/The thermo records on this page's own evaluated points/)).toBeVisible()
        expect(screen.queryByText(/Every thermo record deposited for this entry/)).not.toBeInTheDocument()
        expect(screen.queryByText(/Every deposited thermo record's own/)).not.toBeInTheDocument()
    })

    it("a list that fits one page keeps the 'every' wording", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        expect(screen.getByText(/Every thermo record deposited for this entry, each shown independently/)).toBeVisible()
        expect(screen.getByText(/Every deposited thermo record's own evaluated points/)).toBeVisible()
    })
})

describe("EntryThermoSection -- no depositor-typed text", () => {
    it("prints none of the typed fields: group-additivity scheme and group labels, notes, conformer labels", async () => {
        const planted = plantSentinels(mockResponse(), ["scheme_name", "scheme_version", "code_commit", "group_label", "note"])
        expectPlanted(planted)
        server.use(http.get(ENDPOINT, () => HttpResponse.json(planted.value)))
        const typedGroups = plantSentinels(conformerGroups, ["label"])
        expectPlanted(typedGroups)
        page(typedGroups.value[0], typedGroups.value)
        // The fixture reached the page: the record refs and the group-additivity section rendered.
        await screen.findByText("thm_beta")
        expect(screen.getByText("Group-additivity estimation")).toBeVisible()

        expectNoDepositorText()
    })
})

describe("EntryThermoSection: what a record rests on", () => {
    it("shows the withdrawn label on the card of the record whose source was withdrawn, and only there", async () => {
        const [alpha, beta, gamma] = mockRecords() as Record<string, unknown>[]
        const withdrawn = restsOnWithdrawn([{ ref: CALC_REF, kind: "calculation", status: "rejected", direct: true }])
        const records = [{ ...alpha, review: { ...(alpha.review as object), rests_on: withdrawn } }, beta, gamma]
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records }))))
        page()
        await screen.findByText("thm_alpha")
        const labels = screen.getAllByText("A source was withdrawn")
        expect(labels).toHaveLength(1)
        expect(labels[0].closest("article")).toHaveTextContent("thm_alpha")
        expect(screen.getByRole("link", { name: CALC_REF })).toHaveAttribute("href", `/calculations/${CALC_REF}`)
    })

    it("shows the quieter label for a record resting on sources that are not approved", async () => {
        const [alpha, beta, gamma] = mockRecords() as Record<string, unknown>[]
        const records = [{ ...alpha, review: { ...(alpha.review as object), rests_on: restsOnNotApproved() } }, beta, gamma]
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse({ records }))))
        page()
        await screen.findByText("thm_alpha")
        expect(screen.getByText(/Rests on 2 sources not yet approved/)).toBeInTheDocument()
        expect(screen.queryByText("A source was withdrawn")).toBeNull()
    })

    it("shows no label when no record has anything to say", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("thm_alpha")
        expect(document.querySelector("[data-rests-on]")).toBeNull()
    })
})
