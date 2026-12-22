import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { Link, MemoryRouter, Route, Routes } from "react-router-dom"
import ReactionOverviewPage from "./ReactionOverviewPage"
import { ADVERSARIAL, expectNoAdversarialText, expectNoDepositorText, expectPlanted, plantSentinels, setAt } from "../test/depositorSentinel"
import { titleHasKind } from "../test/routeTitleKinds"
import { matchNarrow, resetMatchMedia } from "../test/matchMedia"
import { DENSITY_KEY } from "../components/table/useTableDensity"

/** The cell of `row` under the column headed `header`: the table keeps no per-cell label, so it is found by the header's place. */
function cellOf(row: Element, header: string): Element | null {
    const headers = [...(row.closest("table") as HTMLTableElement).querySelectorAll("thead th")].map((th) => th.textContent)
    return row.children[headers.indexOf(header)] ?? null
}

const REACTION_REF = "rxn_naeqmg4l5wyqex5cl5tir2vt2y"
const server = setupServer()

beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    resetMatchMedia()
    Reflect.deleteProperty(window, "localStorage")
    server.resetHandlers()
    cleanup()
})
afterAll(() => server.close())

function page(ref: string) {
    return render(
        <MemoryRouter initialEntries={[`/reactions/${ref}`]}>
            <Routes>
                <Route path="/reactions/:reactionRef" element={<ReactionOverviewPage />} />
                <Route path="/reaction-entries/:entryRef" element={<div>reaction entry page for {ref}</div>} />
            </Routes>
        </MemoryRouter>,
    )
}

const participant = (ref: string, formula: string, smiles: string, label?: string) => ({
    species_entry_ref: ref, formula, smiles, participant_index: 0, species_entry_label: label ?? null,
    // The computed facets, which are what the page renders chips from.
    species_entry_kind: "minimum", electronic_state_kind: "ground", stereo_label: label ?? null, stereo_descriptor: label ?? null,
})

function searchResponse() {
    return {
        review_summary: { total: 4, not_reviewed: 4, approved: 0, under_review: 0, deprecated: 0, rejected: 0 },
        records: [
            {
                reaction_ref: REACTION_REF,
                reaction_entry_ref: "rxe_tku6xu2lt3girf2rsiwl5uds4e",
                deposit_position: 1,
                equation: "NN = [H][H] + N=N",
                family: null,
                review: { status: "not_reviewed" },
                reactants: [participant("spe_wi6mz65sb47vzsyop3tqrqrcai", "H4N2", "NN")],
                products: [
                    participant("spe_7ioiqvdqm6cyumgnrammbhefum", "H2", "[H][H]"),
                    participant("spe_cft35qrkqphdifcfqlcenqgdau", "H2N2", "N=N", "Z"),
                ],
                availability: { has_kinetics: false, has_transition_state: true, has_path_search: false, kinetics_count: 0 },
            },
            {
                reaction_ref: REACTION_REF,
                reaction_entry_ref: "rxe_kftcgjn7zalusaouojwi23z3gy",
                deposit_position: 2,
                equation: "NN = [H][H] + N=N",
                family: null,
                review: { status: "not_reviewed" },
                reactants: [participant("spe_wi6mz65sb47vzsyop3tqrqrcai", "H4N2", "NN")],
                products: [
                    participant("spe_7ioiqvdqm6cyumgnrammbhefum", "H2", "[H][H]"),
                    participant("spe_cft35qrkqphdifcfqlcenqgdau", "H2N2", "N=N"),
                ],
                // Deliberately the OPPOSITE of row 0's flags (has_kinetics
                // true here, false there) -- a swap between the two columns
                // (or between the two rows) is only distinguishable from a
                // correct render when the two rows/columns actually differ.
                availability: { has_kinetics: true, has_transition_state: false, has_path_search: false, kinetics_count: 3 },
            },
        ],
        pagination: { offset: 0, limit: 50, returned: 2, total: 2 },
    }
}

describe("ReactionOverviewPage -- named by SMILES, never by formulas", () => {
    it("reads the title and breadcrumb as SMILES", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(searchResponse())))
        page(REACTION_REF)
        const h1 = await screen.findByRole("heading", { level: 1, name: /^NN\b/ })
        expect(h1.textContent).toContain("[H][H]")
        expect(h1.textContent).not.toMatch(/H4N2|H2N2/)
        expect(screen.getByRole("navigation", { name: "Breadcrumb" }).textContent).not.toMatch(/H4N2|H2N2/)
    })

    it("tells two entries that share a formula apart by their SMILES", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => {
            const response = searchResponse()
            response.records[0].reactants = [participant("spe_z", "C4H8", "C/C=C\\C", "Z")]
            response.records[0].products = [participant("spe_e", "C4H8", "C/C=C/C", "E")]
            return HttpResponse.json(response)
        }))
        page(REACTION_REF)
        const h1 = await screen.findByRole("heading", { level: 1, name: /C\/C=C\\C/ })
        expect(h1.textContent).toContain("C/C=C/C")
        expect(h1.textContent).not.toContain("C4H8")
    })
})

describe("ReactionOverviewPage -- the header of the page that lists every version", () => {
    it("says it lists all deposited versions, shows breadcrumbs and a lede, and offers the compare link", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(searchResponse())))
        page(REACTION_REF)
        await screen.findByRole("heading", { level: 1, name: /^NN\b/ })
        expect(screen.getByText("Reaction · all deposited versions")).toBeVisible()
        const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" })
        expect(crumbs.querySelector('a[href="/reactions"]')).toHaveTextContent("Reactions")
        expect(document.querySelector(".record-lede")).toHaveTextContent("2 deposited versions; none is chosen for you.")
        expect(screen.getByRole("link", { name: "Compare these values" })).toHaveAttribute("href", `/reactions/${REACTION_REF}/compare`)
        expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1)
    })
})

describe("ReactionOverviewPage -- the compare link threshold", () => {
    const counts = (first: number, second: number) => {
        const response = searchResponse()
        response.records[0].availability.kinetics_count = first
        response.records[1].availability.kinetics_count = second
        return response
    }

    it.each([[0, 0], [0, 1], [1, 0]])("offers no compare link for %i + %i rate records", async (first, second) => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(counts(first, second))))
        page(REACTION_REF)
        await screen.findByRole("heading", { level: 1, name: /^NN\b/ })
        expect(screen.queryByRole("link", { name: "Compare these values" })).not.toBeInTheDocument()
    })

    it.each([[1, 1], [0, 2], [2, 0]])("offers the compare link for %i + %i rate records", async (first, second) => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(counts(first, second))))
        page(REACTION_REF)
        expect(await screen.findByRole("link", { name: "Compare these values" })).toBeInTheDocument()
    })
})

describe("ReactionOverviewPage", () => {
    it("an rxe_ ref redirects to /reaction-entries/:ref by prefix check alone -- no request issued", async () => {
        // No handler is registered for reactions/search at all; `server.listen`
        // is configured `onUnhandledRequest: "error"`, so any request this
        // page fired would fail the test outright.
        page("rxe_ed66mj3ohtyien5rm2x3sb3rdu")
        expect(await screen.findByText("reaction entry page for rxe_ed66mj3ohtyien5rm2x3sb3rdu")).toBeVisible()
    })

    it("lists every deposited entry as a numbered version, with review pill, and has-kinetics/has-TS/kinetics-count flags", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(searchResponse())))
        page(REACTION_REF)

        expect(await screen.findByRole("link", { name: "Reaction entry: Version 1" }))
            .toHaveAttribute("href", "/reaction-entries/rxe_tku6xu2lt3girf2rsiwl5uds4e")
        await waitFor(() => expect(titleHasKind(document.title, "/reactions/:ref")).toBe(true))
        expect(screen.getByRole("link", { name: "Reaction entry: Version 2" }))
            .toHaveAttribute("href", "/reaction-entries/rxe_kftcgjn7zalusaouojwi23z3gy")

        const rows = screen.getAllByRole("row").slice(1) // drop header row
        expect(rows).toHaveLength(2)
        expect(document.querySelector("table.data-table")!.textContent).not.toMatch(/rxe_|spe_/)
        expect(rows[0].textContent).toContain("not reviewed")

        // Precise per-cell assertions (not a loose `.toContain("no"/"yes")`
        // on the whole row, which "not reviewed" alone already satisfies
        // for "no") -- and the two rows are DELIBERATELY given opposite
        // flags in the fixture above, so a swap between the has-kinetics
        // and has-TS columns (or between the two rows) is caught.
        expect(cellOf(rows[0], "Has kinetics")?.textContent).toBe("no")
        expect(cellOf(rows[0], "Has TS")?.textContent).toBe("yes")
        expect(cellOf(rows[0], "Kinetics count")?.textContent).toBe("0")
        expect(cellOf(rows[1], "Has kinetics")?.textContent).toBe("yes")
        expect(cellOf(rows[1], "Has TS")?.textContent).toBe("no")
        expect(cellOf(rows[1], "Kinetics count")?.textContent).toBe("3")

        // Review, across all entries.
        expect(screen.getByText("Not reviewed").closest("div")?.textContent).toContain("4")
    })

    it("renders the h1 from the first entry's participants, joined by →", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(searchResponse())))
        page(REACTION_REF)
        // `findByRole` retries until a match appears -- the LOADING state
        // also renders an `<h1>` ("Loading reaction…"), so this specifically
        // waits for the one carrying the equation, not just any h1.
        const h1 = await screen.findByRole("heading", { level: 1, name: /^NN\b/ })
        expect(h1.querySelector('[aria-label="reacts to form"]')?.textContent).toBe("→")
        expect(h1.textContent).not.toContain("⇌")
        expect(h1.textContent).not.toMatch(/ = /)
    })

    it("is the shared record table, with no toolbar of its own, and a list of one article per entry at a phone width", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(searchResponse())))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        const table = screen.getByRole("table", { name: "Reaction entries" })
        expect(table).toHaveClass("record-table")
        expect(within(table).getAllByRole("rowheader")).toHaveLength(2)
        expect(document.querySelector(".record-table-toolbar")).toBeNull()
        cleanup()
        matchNarrow(true)
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        expect(screen.queryByRole("table", { name: "Reaction entries" })).toBeNull()
        expect(within(document.querySelector(".record-list") as HTMLElement).getAllByRole("article")).toHaveLength(2)
    })

    it("marks an entry's family outside TCKDB's own as the depositor's, and reads not recorded only for none at all", async () => {
        const response = searchResponse()
        Object.assign(response.records[0], { depositor_supplied: { reaction_family: "My Own family", reaction_family_source_note: "named in our group notes" } })
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(response)))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        const cells = screen.getAllByRole("row").slice(1).map((row) => cellOf(row, "Family") as HTMLElement)
        expect(cells[0].querySelector(".depositor-stated")?.textContent).toBe("Stated by the depositor: My Own family")
        expect(cells[0].textContent).not.toMatch(/not recorded/)
        expect(cells[1].textContent).toBe("not recorded")
    })

    it("shows the families derived for an entry under its declared family", async () => {
        const response = searchResponse()
        response.records[0].family = "H_Abstraction" as unknown as null
        Object.assign(response.records[0], {
            family_display_name: "Hydrogen Abstraction",
            family_derivation: {
                status: "derived", method_version: "1", checked_families: ["H_Abstraction"], inconclusive_families: [], warnings: [],
                matches: [{ family: "H_Abstraction", display_name: "Hydrogen Abstraction", route: "product_match", direction: "as_written" }],
                declared_family_check: "fits",
            },
        })
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(response)))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        const cells = screen.getAllByRole("row").slice(1).map((row) => cellOf(row, "Family") as HTMLElement)
        expect(cells[0].textContent).toBe("Hydrogen AbstractionDerived from the structures: Hydrogen Abstraction (product match).")
        expect(cells[1].querySelector(".derived-families")).toBeNull()
    })

    it("shows the families derived for an entry that states none, marked, in the Family column", async () => {
        const response = searchResponse()
        response.records[0].family = null
        Object.assign(response.records[0], { family_display: { source: "derived", stored_copy: "current", inconclusive_families: [], families: [{ family: "H_Abstraction", display_name: "Hydrogen Abstraction" }, { family: "R_Recombination", display_name: "Radical Recombination" }] } })
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(response)))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        const cell = cellOf(screen.getAllByRole("row")[1], "Family") as HTMLElement
        expect(cell.textContent).toContain("Hydrogen Abstraction or Radical Recombination*")
        fireEvent.click(within(cell).getByRole("button", { name: "Why Hydrogen Abstraction or Radical Recombination are listed" }))
        expect(within(cell).getByRole("tooltip", { hidden: true })).toHaveAttribute("data-open", "true")
    })

    it("shows the family whole in a compact row, so its name and its mark are never cut off", async () => {
        // This jsdom has no `localStorage`; the stand-in holds the reader's choice of compact rows.
        Object.defineProperty(window, "localStorage", { value: { getItem: (key: string) => (key === DENSITY_KEY ? "compact" : null) }, configurable: true })
        const response = searchResponse()
        Object.assign(response.records[0], { family_display: { source: "derived", stored_copy: "current", inconclusive_families: [], families: [{ family: "TCKDB_1,1_H2_elimination", display_name: "1,1-Elimination of H2", origin: "tckdb" }] } })
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(response)))
        const { container } = page(REACTION_REF)
        await screen.findByRole("button", { name: "Why 1,1-Elimination of H2 is marked" })
        const table = container.querySelector(".record-table") as HTMLElement
        expect(table.dataset.density).toBe("compact")
        const cut = [...container.querySelectorAll("tbody tr[id]")].map((row) =>
            ["Family", "Has TS"].map((header) => cellOf(row, header)?.querySelector(".record-table-text-clip") != null))
        expect(cut).toEqual([[false, true], [false, true]])
    })

    it("states the family per entry, never one family or a reversibility for the whole reaction", async () => {
        const response = searchResponse()
        response.records[0].family = "H_Abstraction" as unknown as null
        Object.assign(response.records[0], { family_display_name: "Hydrogen Abstraction" })
        response.records[1].family = "Disproportionation" as unknown as null
        Object.assign(response.records[1], { family_display_name: "Disproportionation" })
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(response)))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        const rows = screen.getAllByRole("row").slice(1)
        expect(cellOf(rows[0], "Family")?.textContent).toBe("Hydrogen Abstraction")
        expect(cellOf(rows[1], "Family")?.textContent).toBe("Disproportionation")
        const header = document.querySelector(".record-identity-facts") as HTMLElement
        expect(within(header).queryByText("Family")).not.toBeInTheDocument()
        expect(within(header).queryByText("Reversible")).not.toBeInTheDocument()
    })

    // Every participant cell renders the SMILES link and the stereo-label chip, one per line.
    it("each participant sits in its own line with its structured stereo chip, and prints no ref or copy button", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(searchResponse())))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })

        // Appears in BOTH rows -- the fixture's two entries share the same
        // products -- so the first occurrence (row 0, where the "Z" label
        // is set) is what this test targets.
        const link = screen.getAllByRole("link", { name: /^Species entry: N=N$/ })[0]
        expect(link).toHaveAttribute("href", "/species-entries/spe_cft35qrkqphdifcfqlcenqgdau")
        const cell = link.closest("td")!
        expect(cell.querySelector(".copy-button")).toBeNull()
        expect(cell.querySelectorAll("ul.participant-lines > li")).toHaveLength(2)
        expect(link.closest("li")!.textContent).toContain("(Z isomer)")
        expect(cell.textContent).not.toContain("spe_cft35qrkqphdifcfqlcenqgdau")
    })

    // Each participant is its own list line, so a stereo chip cannot read as a
    // third product; the chip stays parenthesised and bound to its participant.
    it("the products cell is unambiguous: two lines, no separator glyph, and the stereo chip stays in its participant's line", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(searchResponse())))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        const rows = screen.getAllByRole("row").slice(1)
        const productsCell = cellOf(rows[0], "Right side as written")!
        const lines = productsCell.querySelectorAll("ul.participant-lines > li")
        expect(lines).toHaveLength(2)
        expect(productsCell.textContent).not.toContain("·")
        expect(lines[0].textContent).not.toContain("Z isomer")
        expect(lines[1].textContent).toContain("(Z isomer)")
    })

    it("the identity header carries the record's own Equation (as deposited) fact", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(searchResponse())))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        const dt = Array.from(document.querySelectorAll(".record-identity-header dt")).find((el) => el.textContent === "Equation (as deposited)")
        expect(dt).not.toBeUndefined()
        expect(dt!.nextElementSibling?.textContent).toBe("NN → [H][H] + N=N")
    })

    // `EvidenceChecklist`'s collapsed summary must not be a fixed 6-row
    // count regardless of the real total. This fixture's `review_summary.total: 4` (distinct
    // from the fixed 6-row count) proves the collapsed summary is wired to
    // the real total, not the row list's own length -- and that opening
    // the card reaches the same rows a reader could always see.
    it("the review card's collapsed summary is the TRUE total, never the fixed 6-row count", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(searchResponse())))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })

        const reviewSection = document.querySelector('section[aria-labelledby="review-heading"]')!
        const card = reviewSection.querySelector(".card.card--derived.coverage-card") as HTMLElement
        const rollup = card.querySelector(".coverage-checklist-summary") as HTMLElement
        expect(rollup).toHaveTextContent("4 joined records")
        expect(rollup.textContent).not.toContain("6 rows")

        const details = card.querySelector("details") as HTMLDetailsElement
        const checklist = card.querySelector(".coverage-checklist") as HTMLElement
        expect(details.open).toBe(false)
        expect(checklist).not.toBeVisible()
        fireEvent.click(details.querySelector("summary")!)
        expect(checklist).toBeVisible()
        const dt = Array.from(checklist.querySelectorAll("dt")).find((el) => el.textContent === "Total")
        expect(dt?.nextElementSibling?.textContent).toBe("4")
    })
})

describe("ReactionOverviewPage: version numbers", () => {
    it("prints the server's deposit position, not a count from the page offset, and leaves gaps where an entry is hidden", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => {
            const response = searchResponse()
            const records = [{ ...response.records[0], deposit_position: 3 }, { ...response.records[1], deposit_position: 7 }]
            return HttpResponse.json({ ...response, records, pagination: { offset: 40, limit: 50, returned: 2, total: 9 } })
        }))
        page(REACTION_REF)
        expect(await screen.findByRole("link", { name: "Reaction entry: Version 3" })).toHaveAttribute("href", "/reaction-entries/rxe_tku6xu2lt3girf2rsiwl5uds4e")
        expect(screen.getByRole("link", { name: "Reaction entry: Version 7" })).toHaveAttribute("href", "/reaction-entries/rxe_kftcgjn7zalusaouojwi23z3gy")
        expect(screen.queryByRole("link", { name: "Reaction entry: Version 41" })).toBeNull()
        expect(screen.getByText("Title from Version 3; versions can differ.")).toBeVisible()
        // The map beside the page names the same versions by the same numbers as the table.
        const toFirst = screen.getAllByRole("link").filter((link) => link.getAttribute("href") === "/reaction-entries/rxe_tku6xu2lt3girf2rsiwl5uds4e")
        expect(toFirst.length).toBeGreaterThanOrEqual(2)
        expect(toFirst.some((link) => link.closest("table") === null && /Version 3/.test(link.textContent ?? ""))).toBe(true)
        expect(document.body.textContent).not.toMatch(/Reaction version \d|first reaction version/)
    })
})

describe("ReactionOverviewPage: what the page says it chose, and paging", () => {
    it("says the title and equation come from Version 1 when there are several versions", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(searchResponse())))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        expect(screen.getByText("Title from Version 1; versions can differ.")).toBeVisible()
    })

    it("names no title source for a single entry, since nothing else could be the source", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => {
            const response = searchResponse()
            return HttpResponse.json({ ...response, records: response.records.slice(0, 1), pagination: { offset: 0, limit: 50, returned: 1, total: 1 } })
        }))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        expect(screen.queryByText(/Title from/)).not.toBeInTheDocument()
    })

    it("pages the entries: the headline count is the archive's total and Next asks for the following window", async () => {
        const seen: string[] = []
        server.use(http.get("/api/v1/scientific/reactions/search", ({ request }) => {
            const params = new URL(request.url).searchParams
            const offset = Number(params.get("offset") ?? 0)
            const limit = Number(params.get("limit") ?? 1)
            seen.push(`${offset}:${limit}`)
            const response = searchResponse()
            const records = response.records.slice(offset, offset + limit)
            return HttpResponse.json({ ...response, records, pagination: { offset, limit, returned: records.length, total: 2 } })
        }))
        page(REACTION_REF)
        expect(await screen.findByText("Showing 1\u20131 of 2 reaction entries.")).toBeVisible()
        expect(screen.getByText(/2 deposited versions; none is chosen for you/)).toBeVisible()
        fireEvent.click(screen.getByRole("button", { name: "Next" }))
        expect(await screen.findByText("Showing 2\u20132 of 2 reaction entries.")).toBeVisible()
        expect(seen).toContain("1:1")
        expect(await screen.findByRole("link", { name: "Reaction entry: Version 2" })).toBeVisible()
    })

    it("keeps the title and its source when the reader pages to an entry that differs", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", ({ request }) => {
            const params = new URL(request.url).searchParams
            const offset = Number(params.get("offset") ?? 0)
            const limit = Number(params.get("limit") ?? 1)
            const response = searchResponse()
            // The second entry's products are a different species, so a title taken from the page on screen would change.
            response.records[1].products = [participant("spe_other", "CH4O", "CO")]
            const records = response.records.slice(offset, offset + limit)
            return HttpResponse.json({ ...response, records, pagination: { offset, limit, returned: records.length, total: 2 } })
        }))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        const titleBefore = document.querySelector("h1")?.textContent
        expect(titleBefore).toContain("N=N")
        expect(titleBefore).not.toContain("CO")
        fireEvent.click(screen.getByRole("button", { name: "Next" }))
        await screen.findByRole("link", { name: "Reaction entry: Version 2" })
        expect(document.querySelector("h1")?.textContent).toBe(titleBefore)
        expect(screen.getByText("Title from Version 1; versions can differ.")).toBeVisible()
    })

    it("returns to the first page when the reaction changes while the page stays mounted", async () => {
        const seen: string[] = []
        server.use(http.get("/api/v1/scientific/reactions/search", ({ request }) => {
            const params = new URL(request.url).searchParams
            const offset = Number(params.get("offset") ?? 0)
            const limit = Number(params.get("limit") ?? 1)
            seen.push(`${params.get("reaction_ref")}@${offset}`)
            const response = searchResponse()
            const records = response.records.slice(offset, offset + limit)
            return HttpResponse.json({ ...response, records, pagination: { offset, limit, returned: records.length, total: 2 } })
        }))
        render(
            <MemoryRouter initialEntries={[`/reactions/${REACTION_REF}`]}>
                <Link to="/reactions/rxn_other">other reaction</Link>
                <Routes><Route path="/reactions/:reactionRef" element={<ReactionOverviewPage />} /></Routes>
            </MemoryRouter>,
        )
        await screen.findByText("Showing 1\u20131 of 2 reaction entries.")
        fireEvent.click(screen.getByRole("button", { name: "Next" }))
        await screen.findByText("Showing 2\u20132 of 2 reaction entries.")
        fireEvent.click(screen.getByRole("link", { name: "other reaction" }))
        expect(await screen.findByText("Showing 1\u20131 of 2 reaction entries.")).toBeVisible()
        expect(seen.at(-1)).toBe("rxn_other@0")
    })
})

describe("ReactionOverviewPage -- no depositor-typed text", () => {
    it("prints none of the participants' joined species labels, and builds no stereo wording from them", async () => {
        const planted = plantSentinels(searchResponse(), ["species_entry_label"])
        expectPlanted(planted)
        const { value } = planted
        setAt(value, "records.0.products.1.species_entry_label", `${ADVERSARIAL.stereoMark} ${ADVERSARIAL.smilesWord}`)
        // No structured stereo on these participants: the typed R in the joined label must yield no stereo wording.
        setAt(value, "records.0.products.1.stereo_label", null)
        setAt(value, "records.0.products.1.stereo_descriptor", null)
        setAt(value, "records.0.reactants.0.species_entry_label", ADVERSARIAL.joinedLabel)
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(value)))
        page(REACTION_REF)
        // The fixture reached the page: both reaction entries rendered with their participants.
        expect(await screen.findByRole("link", { name: "Reaction entry: Version 1" })).toBeVisible()
        expect(screen.getAllByRole("link", { name: /^Species entry: N=N$/ }).length).toBeGreaterThan(0)

        expectNoDepositorText()
        expectNoAdversarialText()
    })
})

describe("ReactionOverviewPage -- electronic-state labels and term symbols", () => {
    it("shows S1 and T1 chips beside the participants, and hides a label outside the grammar", async () => {
        const value = searchResponse()
        const products = value.records[0].products as Record<string, unknown>[]
        Object.assign(products[0], { electronic_state_kind: "excited", electronic_state_label: "S1", term_symbol: "¹A₁" })
        Object.assign(products[1], { electronic_state_kind: "excited", electronic_state_label: "R", term_symbol: "DEPOSITOR_SENTINEL_term" })
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(value)))
        page(REACTION_REF)
        expect(await screen.findByRole("link", { name: "Reaction entry: Version 1" })).toBeVisible()
        const text = document.body.textContent ?? ""
        expect(text).toContain("state S1")
        expect(text).toContain("¹A₁")
        expect(text).not.toMatch(/state R|DEPOSITOR_SENTINEL/)
        expectNoDepositorText()
    })
})

describe("ReactionOverviewPage -- every entry hidden by default", () => {
    const HIDDEN_REF = "rxn_allentrieshiddenabcdefghijk"

    function allHidden(status: "rejected" | "deprecated") {
        const reads: URLSearchParams[] = []
        server.use(http.get("/api/v1/scientific/reactions/search", ({ request }) => {
            const query = new URL(request.url).searchParams
            reads.push(query)
            if (query.get(`include_${status}`) === "true") {
                const response = searchResponse()
                response.records = response.records.map((record) => ({ ...record, reaction_ref: HIDDEN_REF, review: { status } }))
                return HttpResponse.json(response)
            }
            return HttpResponse.json({
                review_summary: { total: 0, not_reviewed: 0, approved: 0, under_review: 0, deprecated: 0, rejected: 0 },
                records: [],
                pagination: { offset: 0, limit: 50, returned: 0, total: 0 },
                request: { hidden_by_default: { counts: { rejected: 0, deprecated: 0, [status]: 2 }, include_with: { rejected: "include_rejected=true", deprecated: "include_deprecated=true" }, counted: "reaction_entries" } },
            })
        }))
        page(HIDDEN_REF)
        return reads
    }

    it("lists the entries under a banner when every one was deprecated", async () => {
        const reads = allHidden("deprecated")
        expect(await screen.findByText("Every entry of this reaction was deprecated")).toBeVisible()
        expect(screen.getByText(/left out of default lists/)).toBeVisible()
        expect(screen.queryByText("Reaction not found")).not.toBeInTheDocument()
        expect(screen.getAllByRole("row").slice(1)).toHaveLength(2)
        expect(reads.some((query) => query.has("include_deprecated"))).toBe(true)
        expect(reads.some((query) => query.has("include_rejected"))).toBe(false)
    })

    it("names rejected entries as rejected", async () => {
        allHidden("rejected")
        expect(await screen.findByText("Every entry of this reaction was rejected")).toBeVisible()
    })

    it("still says not found after one read when the reaction does not exist", async () => {
        const reads: URLSearchParams[] = []
        server.use(http.get("/api/v1/scientific/reactions/search", ({ request }) => {
            reads.push(new URL(request.url).searchParams)
            return HttpResponse.json({
                review_summary: { total: 0, not_reviewed: 0, approved: 0, under_review: 0, deprecated: 0, rejected: 0 },
                records: [], pagination: { offset: 0, limit: 50, returned: 0, total: 0 },
            })
        }))
        page("rxn_doesnotexistabcdefghijklmn")
        expect(await screen.findByText("Reaction not found")).toBeVisible()
        expect(reads.every((query) => !query.has("include_rejected") && !query.has("include_deprecated"))).toBe(true)
    })

    it("shows no banner and asks for no hidden records when the reaction is visible", async () => {
        const reads: URLSearchParams[] = []
        server.use(http.get("/api/v1/scientific/reactions/search", ({ request }) => {
            reads.push(new URL(request.url).searchParams)
            return HttpResponse.json(searchResponse())
        }))
        page(REACTION_REF)
        await screen.findByRole("link", { name: "Reaction entry: Version 1" })
        expect(screen.queryByText(/Every entry of this reaction/)).not.toBeInTheDocument()
        expect(reads.every((query) => !query.has("include_rejected") && !query.has("include_deprecated"))).toBe(true)
    })
})
