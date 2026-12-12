import { CALC_REF, restsOn, restsOnNotApproved, restsOnWithdrawn } from "../test/restsOnFixtures"
import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { EntryTransportSection } from "./EntryTransportSection"
import { ADVERSARIAL, expectNoAdversarialText, expectNoDepositorText, expectPlanted, plantSentinels } from "../test/depositorSentinel"
// `design-system.css` is normally reached only via `index.css`'s `@import`
// -- see `ReactionEntryPage.test.tsx`'s identical import for why a
// component test rendered in isolation needs it directly to exercise
// `.t-preserve-case`'s real computed style.
import "../design-system.css"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.resetHandlers()
    cleanup()
})
afterAll(() => server.close())

const entryRef = "spe_test_ch3"
const ENDPOINT = `/api/v1/scientific/species-entries/${entryRef}/transport`

function page() {
    return render(
        <MemoryRouter>
            <EntryTransportSection entryRef={entryRef} />
        </MemoryRouter>,
    )
}

function mockRecord(overrides: Record<string, unknown> = {}) {
    return {
        transport: {
            transport_ref: "trn_one",
            scientific_origin: "computed",
            sigma_angstrom: 3.8,
            epsilon_over_k_k: 250.1,
            dipole_debye: null,
            polarizability_angstrom3: null,
            rotational_relaxation: null,
            note: null,
            created_at: "2026-07-21T12:14:32.845900",
            review: { status: "not_reviewed", reviewed_at: null, reviewer_kind: null },
        },
        supersession: null,
        species: {
            species_ref: "spc_ch3", species_entry_ref: entryRef, species_entry_label: null,
            canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", charge: 0, multiplicity: 2,
        },
        software_release: null,
        workflow_tool_release: null,
        literature: null,
        evidence_summary: {
            source_calculation_count: 1, has_source_calculations: true, has_lj_parameters: true,
            has_dipole_moment: false, has_polarizability: false, has_rotational_relaxation: false,
            has_literature_source: false,
        },
        available_sections: { has_source_calculations: true, has_review: false },
        ...overrides,
    }
}

function mockResponse(records: unknown[] = [mockRecord()]) {
    return {
        review_summary: { approved: 0, under_review: 0, not_reviewed: records.length, deprecated: 0, rejected: 0, total: records.length },
        records,
        pagination: { offset: 0, limit: 50, returned: records.length, total: records.length },
    }
}

/**
 * Binds a `<dt>` label to its own `<dd>` value by DOM adjacency — see the
 * identical helper's docstring in `EntryThermoSection.test.tsx`.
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

describe("EntryTransportSection", () => {
    it("the live zero-transport case: a 200 with an empty list is a real answer, not a load failure", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse([]))))
        page()
        expect(await screen.findByText(
            "No transport records are deposited for this entry. This is the archive's own answer — "
            + "not a failed request — so nothing further will load if you retry.",
        )).toBeVisible()
        // Never the vocabulary RecordStatus uses for a genuine failure.
        expect(screen.queryByRole("alert")).not.toBeInTheDocument()
        expect(screen.queryByText(/could not load/i)).not.toBeInTheDocument()
        expect(screen.queryByText(/unavailable/i)).not.toBeInTheDocument()
    })

    it("a genuine load failure reads entirely differently from the empty-list case", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json({ detail: "archive down" }, { status: 503 })))
        page()
        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent("Transport unavailable")
        expect(screen.queryByText("No transport records are deposited for this entry.")).not.toBeInTheDocument()
    })

    it("shows polarizability to 6 significant figures with the stored value as title, and a note only then", async () => {
        const base = mockRecord()
        const record = { ...base, transport: { ...base.transport, polarizability_angstrom3: 2.123456789, rotational_relaxation: 1 } }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse([record]))))
        page()
        const card = (await screen.findByText("trn_one")).closest("article") as HTMLElement
        const shown = within(card).getByText("2.12346")
        expect(shown).toHaveAttribute("title", "2.123456789")
        expect(within(card).getAllByText("6 significant figures; hover for the stored value.")).toHaveLength(1)
    })

    it("has no rounding note when the transport values are absent or need no rounding", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("trn_one")
        expect(screen.queryByText(/6 significant figures/)).not.toBeInTheDocument()
    })

    it("renders a deposited transport record and never hides or reverses a superseded one", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse([
            mockRecord({
                // Distinct refs, chain_length > 1: see the identical note on
                // EntryStatmechSection.test.tsx's fixture — identical refs
                // or chain_length: 1 cannot detect a direction reversal or
                // exercise the "current" sentence at all.
                supersession: {
                    superseded_by: "trn_one_v2", current: "trn_one_v3", reason: "corrected sigma",
                    superseded_at: "2026-08-10T00:00:00", chain_length: 2,
                },
            }),
        ]))))
        page()
        await screen.findByText("trn_one")
        const card = screen.getByText("trn_one").closest("article") as HTMLElement
        expect(within(card).getByText("Superseded")).toBeVisible()
        expect(card).toHaveTextContent("replaced by a newer record")
        expect(card).toHaveTextContent("current record in this chain is a newer record")
        expect(card.querySelector(".supersession-notice code")).toBeNull()
        expect(refValue(card, "Replaced by")).toBe("trn_one_v2")
        expect(refValue(card, "Current record in this chain")).toBe("trn_one_v3")
        // Sigma is now formatted at 3dp (`quantityFormat.ts`'s digits table).
        expect(within(card).getByText("3.800")).toBeVisible()
    })

    it("binds sigma and epsilon/k to their own labelled row — never swapped", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse([
            mockRecord({ transport: { ...mockRecord().transport, sigma_angstrom: 3.8, epsilon_over_k_k: 250.1 } }),
        ]))))
        page()
        const card = (await screen.findByText("trn_one")).closest("article") as HTMLElement
        // Sigma is now formatted at 3dp (`quantityFormat.ts`'s digits table);
        // epsilon/k at 1dp already matched its input's own precision.
        expect(ddFor(card, "Sigma (Å)")).toBe("3.800")
        expect(ddFor(card, "Epsilon / k (K)")).toBe("250.1")
    })

    // SCIENTIFIC ERROR regression guard (sweep finding, same class as
    // `ArrheniusChart.test.tsx`'s "s⁻¹"/"log₁₀ k" guards): `.kv-list dt`
    // (design-system.css) uppercases every fact label via `--type-label-
    // transform`. "Epsilon / k (K)" is the sharpest instance -- lower-case
    // `k` here is the Boltzmann constant, and upper-casing it collides
    // visually with the unrelated unit "(K)" right after it: "EPSILON / K
    // (K)". A `textContent` assertion (the test above) cannot see this --
    // the DOM text stays correctly-cased; only the COMPUTED style differs
    // -- so this asserts `getComputedStyle`, per `vite.config.ts`'s
    // `test.css: true`.
    it("computed text-transform is none on the Sigma/Epsilon-k/Dipole/Polarizability dt's", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse([
            mockRecord({ transport: { ...mockRecord().transport, sigma_angstrom: 3.8, epsilon_over_k_k: 250.1 } }),
        ]))))
        page()
        const card = (await screen.findByText("trn_one")).closest("article") as HTMLElement
        for (const label of ["Sigma (Å)", "Epsilon / k (K)", "Dipole (Debye)", "Polarizability (Å³)"]) {
            expect(getComputedStyle(within(card).getByText(label)).textTransform).toBe("none")
        }
        // Ordinary prose stays uppercased -- pins that the fix is scoped
        // to these four dt's, not a page-wide override of `.kv-list dt`.
        expect(getComputedStyle(within(card).getByText("Rotational relaxation")).textTransform).not.toBe("none")
    })

    it("formats dipole at its own 3dp spec, not the 1dp epsilon/k spec", async () => {
        // 1.8523 rounds to "1.852" at 3dp but "1.9" at 1dp -- a table-row
        // swap (using `transport_epsilon_over_k_k` here instead of
        // `transport_dipole_debye`) produces a visibly different string.
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse([
            mockRecord({ transport: { ...mockRecord().transport, dipole_debye: 1.8523 } }),
        ]))))
        page()
        const card = (await screen.findByText("trn_one")).closest("article") as HTMLElement
        expect(ddFor(card, "Dipole (Debye)")).toBe("1.852")
    })

    it("renders Software and Workflow through their own label rules, not stuttered and not swapped", async () => {
        // Same rationale as the identical test in EntryStatmechSection.test.tsx.
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse([
            mockRecord({
                software_release: { software_release_ref: "srel_1", software: "Gaussian", version: "Gaussian 16, Revision C.02" },
                workflow_tool_release: { workflow_tool_release_ref: "wfr_1", workflow_tool: "ARC", version: "2.1.0" },
            }),
        ]))))
        page()
        const card = (await screen.findByText("trn_one")).closest("article") as HTMLElement
        const softwareLine = within(card).getByText(/^Software:/).closest("p") as HTMLElement
        expect(softwareLine.textContent).toContain("Gaussian 16, Revision C.02")
        expect(softwareLine.textContent).not.toMatch(/Gaussian Gaussian/)
        expect(softwareLine.textContent).toContain("ARC 2.1.0")
    })

    it("fetches an opened on-demand section's own token only, once", async () => {
        const requestedIncludeSets: string[][] = []
        server.use(http.get(ENDPOINT, ({ request }) => {
            requestedIncludeSets.push(new URL(request.url).searchParams.getAll("include"))
            return HttpResponse.json(mockResponse())
        }))
        page()
        await screen.findByText("trn_one")
        // The list itself is asked for with the source calculations, so the numbers table on the page shares the request.
        expect(requestedIncludeSets).toEqual([["source_calculations", "trust", "assessments"]])

        const section = screen.getByText("Source calculations", { selector: "summary" }).closest("details") as HTMLDetailsElement
        fireEvent.click(screen.getByText("Source calculations", { selector: "summary" }))
        await within(section).findByText("Source calculations loaded.")
        // The list already carried the source calculations, so opening the disclosure asks for nothing more.
        expect(requestedIncludeSets).toEqual([["source_calculations", "trust", "assessments"]])

        // "Review history" was never opened, so it must never be requested.
        expect(requestedIncludeSets.flat()).not.toContain("review")
    })
})

describe("EntryTransportSection: trust, reproducibility and deposit warnings", () => {
    const TRUST = { review_status: "not_reviewed", trust_status: "sparse", evidence: { passed_count: 1, possible_count: 5, rubric: "computed_transport", rubric_version: 1, checks: { epsilon_present: "missing" } } }
    const ASSESSMENTS = { reproducibility: { state: "current", grade: "auditable", made_under: { state: "inputs_unchecked", rubric: "reproducibility", assessed_version: 1, current_version: 1 } } }
    const withEvidence = () => {
        const base = mockResponse()
        return { ...base, records: base.records.map((record) => ({ ...(record as Record<string, unknown>), trust: TRUST, assessments: ASSESSMENTS })) }
    }

    it("shows trust and reproducibility from the list, and reads no warnings until the reader asks", async () => {
        let reads = 0
        server.use(
            http.get(ENDPOINT, () => HttpResponse.json(withEvidence())),
            http.get("/api/v1/scientific/transport/trn_one", () => {
                reads += 1
                return HttpResponse.json({
                    record: {},
                    record_warnings: [{ record_ref: "trn_one", status: "recorded", items: [{ code: "c", message: "Transport warning text.", field: "transport[*]", register_entry: 12, check_version: 1 }] }],
                })
            }),
        )
        page()
        await screen.findByText("trn_one")
        expect(screen.getByText("1 of 5 weighted checks passed")).toBeVisible()
        expect(screen.getByText("auditable")).toBeVisible()
        await new Promise((resolve) => setTimeout(resolve, 50))
        expect(reads).toBe(0)
        fireEvent.click(screen.getByRole("button", { name: "Show deposit warnings of transport record" }))
        expect(await screen.findByText("Transport warning text.")).toBeVisible()
        expect(reads).toBe(1)
    })

    it("says the warnings could not be loaded and still renders the record", async () => {
        server.use(
            http.get(ENDPOINT, () => HttpResponse.json(withEvidence())),
            http.get("/api/v1/scientific/transport/trn_one", () => HttpResponse.json({ detail: "down" }, { status: 500 })),
        )
        page()
        await screen.findByText("trn_one")
        fireEvent.click(screen.getByRole("button", { name: "Show deposit warnings of transport record" }))
        expect(await screen.findByText("Deposit warnings could not be loaded for this record.")).toBeVisible()
        expect(screen.getByText("1 of 5 weighted checks passed")).toBeVisible()
    })

    it("shows no warnings heading when the by-ref read has none", async () => {
        server.use(
            http.get(ENDPOINT, () => HttpResponse.json(mockResponse())),
            http.get("/api/v1/scientific/transport/trn_one", () => HttpResponse.json({ record: {}, record_warnings: [], deposit_warnings: [] })),
        )
        page()
        await screen.findByText("trn_one")
        fireEvent.click(screen.getByRole("button", { name: "Show deposit warnings of transport record" }))
        expect(await screen.findByText("No deposit warnings are recorded for this record.")).toBeVisible()
        expect(screen.queryByRole("heading", { name: "Deposit warnings" })).toBeNull()
    })
})

describe("EntryTransportSection: design-system adoption (design/species-entry)", () => {
    // Same four invariants as `EntryStatmechSection.test.tsx`'s matching
    // block, checked against this tab's own "Source calculations"/"Review
    // history" disclosures and record table.

    it("never renders an <h2>/<h3>/<h4> inside a <summary>", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("trn_one")
        document.querySelectorAll("details > summary").forEach((summary) => fireEvent.click(summary))
        const headingsInsideSummaries = document.querySelectorAll("summary h1, summary h2, summary h3, summary h4, summary h5, summary h6")
        expect(headingsInsideSummaries).toHaveLength(0)
    })

    // This tab's own "N records · review: …" line carries `.note` itself
    // (`.records-note` is margin-only), so it is not unstyled body text.
    it("the 'N records · review: …' line renders through .note, not a bare unstyled paragraph", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("trn_one")
        const recordsNote = document.querySelector(".records-note")
        expect(recordsNote).not.toBeNull()
        expect(recordsNote!.className.split(" ")).toContain("note")
    })

    it("every <details> on this tab is the shared Disclosure component -- carries the `disclosure` class", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("trn_one")
        const detailsElements = Array.from(document.querySelectorAll("details"))
        expect(detailsElements.length).toBeGreaterThan(0)
        for (const details of detailsElements) {
            expect(details.className.split(" ")).toContain("disclosure")
        }
    })

    it("'not reviewed' renders in exactly one pill style -- .value-pill--muted, never .review-badge", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("trn_one")
        const notReviewedPills = screen.getAllByText("not reviewed")
        expect(notReviewedPills.length).toBeGreaterThan(0)
        for (const pill of notReviewedPills) {
            expect(pill.className.split(" ")).toContain("value-pill--muted")
            expect(pill.className.split(" ")).not.toContain("review-badge")
        }
    })

    it("every record table on this tab (Source calculations, Review history) is the shared .data-table primitive inside .table-scroll, never .stage-table or a stacked fallback", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse([
            mockRecord({
                available_sections: { has_source_calculations: true, has_review: true },
                source_calculations: [{
                    role: "opt", calculation_ref: "calc_1", calculation_type: "opt",
                    created_at: "2026-07-21T12:14:32.845900",
                    review: { status: "not_reviewed" }, level_of_theory: null,
                }],
                review_history: [{ status: "not_reviewed", reviewed_at: null, note: null }],
            }),
        ]))))
        page()
        await screen.findByText("trn_one")
        fireEvent.click(screen.getByText("Source calculations", { selector: "summary" }))
        await screen.findByRole("table", { name: "Source calculations" })
        fireEvent.click(screen.getByText("Review history", { selector: "summary" }))
        await screen.findByRole("table", { name: "Review history" })
        const tables = Array.from(document.querySelectorAll("table"))
        expect(tables.length).toBeGreaterThan(0)
        for (const table of tables) {
            expect(table.className.split(" ")).toContain("data-table")
            expect(table.className.split(" ")).not.toContain("stage-table")
            expect(table.closest(".table-scroll")).not.toBeNull()
        }
    })
})

describe("EntryTransportSection: paging", () => {
    it("pages a list longer than one window and asks for the following offset", async () => {
        const seen: string[] = []
        server.use(http.get(ENDPOINT, ({ request }) => {
            const params = new URL(request.url).searchParams
            const offset = Number(params.get("offset") ?? 0)
            const limit = Number(params.get("limit") ?? 1)
            seen.push(`${offset}:${limit}`)
            const all = [mockRecord(), mockRecord({ transport: { ...mockRecord().transport, transport_ref: "trn_two" } })]
            const records = all.slice(offset, offset + limit)
            return HttpResponse.json({
                ...mockResponse(records),
                pagination: { offset, limit, returned: records.length, total: all.length },
            })
        }))
        page()
        expect(await screen.findByText("Showing 1–1 of 2 transport records.")).toBeVisible()
        expect(screen.getByText("trn_one")).toBeInTheDocument()
        fireEvent.click(screen.getByRole("button", { name: "Next" }))
        expect(await screen.findByText("Showing 2–2 of 2 transport records.")).toBeVisible()
        expect(seen).toContain("1:1")
        expect(screen.getByText("trn_two")).toBeInTheDocument()
        expect(screen.queryByText("trn_one")).not.toBeInTheDocument()
    })

    it("opens on the page holding the record a fragment names", async () => {
        server.use(http.get(ENDPOINT, ({ request }) => {
            const params = new URL(request.url).searchParams
            const offset = Number(params.get("offset") ?? 0)
            const limit = Number(params.get("limit") ?? 1)
            const all = [mockRecord(), mockRecord({ transport: { ...mockRecord().transport, transport_ref: "trn_two" } })]
            const records = all.slice(offset, offset + limit)
            return HttpResponse.json({ ...mockResponse(records), pagination: { offset, limit, returned: records.length, total: all.length } })
        }))
        render(<MemoryRouter initialEntries={["/#transport-heading-trn_two"]}><EntryTransportSection entryRef={entryRef} /></MemoryRouter>)
        expect(await screen.findByText("Showing 2\u20132 of 2 transport records.")).toBeVisible()
        expect(document.getElementById("transport-heading-trn_two")).not.toBeNull()
    })

    it("a list that fits one window shows no paging buttons", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse())))
        page()
        await screen.findByText("trn_one")
        expect(screen.queryByRole("button", { name: "Next" })).not.toBeInTheDocument()
    })
})

describe("EntryTransportSection -- no depositor-typed text", () => {
    it("prints none of the typed fields, and never wording built from the joined species label", async () => {
        const planted = plantSentinels(mockResponse(), ["note"])
        expectPlanted(planted)
        const { value } = planted
        for (const record of value.records as { species: { species_entry_label: string | null } }[]) {
            record.species.species_entry_label = ADVERSARIAL.joinedLabel
        }
        server.use(http.get(ENDPOINT, () => HttpResponse.json(value)))
        page()
        // The fixture reached the page: the record's own ref and its Lennard-Jones sigma rendered.
        await screen.findByText("trn_one")
        expect(screen.getAllByText("trn_one").length).toBeGreaterThan(0)

        expectNoDepositorText()
        expectNoAdversarialText()
    })
})

describe("EntryTransportSection: what a record rests on", () => {
    function withRestsOn(restsOn: unknown) {
        type Loose = Record<string, unknown>
        const record = mockRecord() as unknown as Loose
        const transport = record.transport as Loose
        return [{ ...record, transport: { ...transport, review: { ...(transport.review as Loose), rests_on: restsOn } } }]
    }

    it("shows the withdrawn label on the card", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse(withRestsOn(restsOnWithdrawn([{ ref: CALC_REF, kind: "calculation", status: "deprecated" }]))))))
        page()
        await screen.findByText("trn_one")
        expect(screen.getByText("A source was withdrawn")).toBeInTheDocument()
        expect(screen.getByText(CALC_REF).closest("li")).toHaveTextContent("deprecated")
    })

    it("shows the quieter label when a source is not approved", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse(withRestsOn(restsOnNotApproved())))))
        page()
        await screen.findByText("trn_one")
        expect(screen.getByText(/Rests on 2 sources not yet approved/)).toBeInTheDocument()
    })

    it("shows no label when every source is approved", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(mockResponse(withRestsOn(restsOn())))))
        page()
        await screen.findByText("trn_one")
        expect(document.querySelector("[data-rests-on]")).toBeNull()
    })
})
