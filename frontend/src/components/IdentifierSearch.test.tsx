import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { IdentifierSearch } from "./IdentifierSearch"
import { Announcer } from "./Announcer"
import { forbidRequests } from "../test/forbidRequests"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.resetHandlers()
    cleanup()
    vi.useRealTimers()
})
afterAll(() => server.close())

/**
 * Real `<Route>`s for every destination this component can `navigate()`
 * to (a reference-shaped input routes directly, see `runReferenceLookup`),
 * each rendering a distinct marker -- so a navigation test can assert
 * WHERE the app landed, not just that no error was thrown.
 */
function page() {
    return render(
        <MemoryRouter initialEntries={["/"]}>
            <Routes>
                <Route path="/" element={<><IdentifierSearch /><Announcer /></>} />
                <Route path="/reactions/:ref" element={<div>landed on reaction record</div>} />
                <Route path="/reaction-entries/:ref" element={<div>landed on reaction-entry record</div>} />
                <Route path="/species/:ref" element={<div>landed on species record</div>} />
                <Route path="/species-entries/:ref" element={<div>landed on species-entry record</div>} />
            </Routes>
        </MemoryRouter>,
    )
}

/**
 * Two matches that differ in *every* chemistry field -- formula, SMILES,
 * charge, and multiplicity -- plus a distinct entry count. This is a
 * deliberate departure from a "realistic" fixture: two species that only
 * differed by name (e.g. two waters) would let a row-mixing bug hide
 * behind two identical-looking fields. See the file-level comment on the
 * mutation coverage below for what this specifically guards against.
 */
const methylRadical = {
    species_ref: "spc_methyl00000000000000000radi",
    formula: "CH3",
    canonical_smiles: "[CH3]",
    charge: 0,
    multiplicity: 2,
    entries: [{ species_entry_ref: "spe_methylentry00000000000ground" }],
}

const hydroxideIon = {
    species_ref: "spc_hydroxide0000000000000anion",
    formula: "HO",
    canonical_smiles: "[OH-]",
    charge: -1,
    multiplicity: 1,
    entries: [
        { species_entry_ref: "spe_hydroxide0000000000000000a" },
        { species_entry_ref: "spe_hydroxide0000000000000000b" },
        { species_entry_ref: "spe_hydroxide0000000000000000c" },
    ],
}

async function switchToReactions(user: ReturnType<typeof userEvent.setup>) {
    await user.click(await screen.findByRole("radio", { name: "Reactions" }))
}

async function searchSpecies(user: ReturnType<typeof userEvent.setup>, value: string) {
    await user.type(await screen.findByLabelText("Molecule: name, formula, SMILES, InChI, InChIKey or TCKDB ref"), value)
    await user.click(screen.getByRole("button", { name: "Search" }))
}

/**
 * `fireEvent.change`, not `user.type`: an equation routinely contains `[`
 * and `]` (`[NH2]`, `[NH4+]`), which `userEvent`'s keyboard parser reads as
 * special key-descriptor syntax rather than literal SMILES characters --
 * setting the value directly sidesteps that entirely, the same escape
 * hatch this file's own pre-existing 429 tests already use for a reason
 * unrelated to brackets (fake timers).
 */
async function searchReactions(user: ReturnType<typeof userEvent.setup>, value: string) {
    await switchToReactions(user)
    fireEvent.change(await screen.findByLabelText("Reaction: exact equation, SMILES or TCKDB ref"), { target: { value } })
    await user.click(screen.getByRole("button", { name: "Search" }))
}

/**
 * A minimal, schema-valid `/scientific/reactions/browse` row --
 * `reactionBrowseRecordSchema` (`api/browseApi.ts`) requires `review` and
 * `availability`, which the old participation-only fixtures never needed.
 */
function reactionRecord(entryRef: string, entryOrientation: string | null = null, over: Record<string, unknown> = {}) {
    return {
        reaction_ref: `rxn_${entryRef.slice(4)}`,
        reaction_entry_ref: entryRef,
        entry_orientation: entryOrientation,
        ...over,
        review: { status: "not_reviewed" },
        reactants: [{ species_entry_ref: "spe_h2n_a", smiles: "[NH2]", stoichiometry: 2, participant_index: 0 }],
        products: [{ species_entry_ref: "spe_nn_a", smiles: "NN", stoichiometry: 1, participant_index: 0 }],
        availability: { has_kinetics: false, has_transition_state: false },
    }
}

function reactionsBrowseHandler(records: unknown[] = [], total = records.length) {
    let capturedUrl: URL | undefined
    const handler = http.get("/api/v1/scientific/reactions/browse", ({ request }) => {
        capturedUrl = new URL(request.url)
        return HttpResponse.json({ records, pagination: { offset: 0, limit: 5, returned: records.length, total } })
    })
    return { handler, capturedUrl: () => capturedUrl }
}

describe("Species mode is the default and is labelled/placeholder-ed for species only", () => {
    it("shows the species-only label, placeholder, and help text by default", async () => {
        page()
        const input = await screen.findByLabelText("Molecule: name, formula, SMILES, InChI, InChIKey or TCKDB ref")
        expect(input.getAttribute("placeholder")).toContain("spc_/spe_ ref")
        expect(input.getAttribute("placeholder")).not.toMatch(/rxn_|rxe_/)
        expect(screen.getByText("Formula, SMILES, InChI, InChIKey, TCKDB ref, or a name such as water.")).toBeVisible()
    })
})

describe("IdentifierSearch chemistry-first results (species mode)", () => {
    it("renders each match's own SMILES, charge, spin, entry count, and no formula or ref -- not a neighbour's", async () => {
        server.use(http.get("/api/v1/scientific/species/search", () => HttpResponse.json({
            records: [methylRadical, hydroxideIon],
        })))
        const user = userEvent.setup(); page()
        await searchSpecies(user, "CH3")

        const rows = await screen.findAllByRole("listitem")
        expect(rows).toHaveLength(2)

        const methylRow = within(rows[0])
        expect(methylRow.getByRole("link", { name: /^\[CH3\] charge/ })).toHaveAttribute(
            "href", `/species/${methylRadical.species_ref}`,
        )
        expect(methylRow.getByText("charge 0 · spin doublet (2) · 1 entry", { exact: false })).toBeVisible()
        expect(methylRow.queryByText(methylRadical.species_ref)).not.toBeInTheDocument()

        const hydroxideRow = within(rows[1])
        expect(hydroxideRow.getByRole("link", { name: /^\[OH-\] charge/ })).toHaveAttribute(
            "href", `/species/${hydroxideIon.species_ref}`,
        )
        expect(hydroxideRow.getByText("charge −1 · spin singlet (1) · 3 entries", { exact: false })).toBeVisible()
        expect(hydroxideRow.queryByText(hydroxideIon.species_ref)).not.toBeInTheDocument()

        expect(methylRow.queryByText("[OH-]")).not.toBeInTheDocument()
        expect(hydroxideRow.queryByText("[CH3]")).not.toBeInTheDocument()
        // The formula is a field of the molecule page, not a name.
        for (const row of rows) {
            expect(row.querySelector("sub")).toBeNull()
            expect(row.querySelector(".species-face-formula")).toBeNull()
            expect(row.textContent).not.toMatch(/\(CH3\)|\(HO\)/)
        }
    })

    it("prints no ref beside the chemistry: the row is a link named by the molecule, with no code run", async () => {
        server.use(http.get("/api/v1/scientific/species/search", () => HttpResponse.json({ records: [methylRadical] })))
        const user = userEvent.setup(); page()
        await searchSpecies(user, "CH3")

        const link = await screen.findByRole("link", { name: /^\[CH3\] charge/ })
        const row = link.closest("li") as HTMLElement
        expect(row.textContent).not.toContain(methylRadical.species_ref)
        expect(row.querySelector(".search-result-ref")).toBeNull()
        expect([...row.querySelectorAll("code")].map((code) => code.textContent)).not.toContain(methylRadical.species_ref)
        expect(screen.queryByText(methylRadical.species_ref)).not.toBeInTheDocument()
    })

    it("names a match by its SMILES alone, and says nothing about a formula the archive does not have", async () => {
        server.use(http.get("/api/v1/scientific/species/structure-search", () => HttpResponse.json({
            records: [{
                species_ref: "spc_ethanol0000000000000000000",
                species_entry_ref: "spe_ethanol0000000000000000000",
                smiles: "CCO",
                charge: 0,
                multiplicity: 1,
            }],
        })))
        const user = userEvent.setup(); page()
        await searchSpecies(user, "smiles:CCO")

        const row = within(await screen.findByRole("listitem"))
        expect(row.queryByText("formula not available")).not.toBeInTheDocument()
        expect(row.getByRole("link", { name: /^CCO charge/ })).toHaveAttribute(
            "href", "/species-entries/spe_ethanol0000000000000000000",
        )
        expect(row.queryByText("spe_ethanol0000000000000000000")).not.toBeInTheDocument()
    })
})

describe("SMILES/InChI search routes through structure-search (chemical identity, not string equality)", () => {
    const propanoicAcid = {
        species_ref: "spc_propanoic00000000000000acid",
        species_entry_ref: "spe_propanoic00000000000000acid",
        smiles: "CCC(=O)O",
        charge: 0,
        multiplicity: 1,
    }

    it.each([
        ["OC(=O)CC"],
        ["C(CC)(=O)O"],
    ])("finds propanoic acid from the non-canonical spelling \"%s\"", async (nonCanonical) => {
        let capturedUrl: URL | undefined
        server.use(http.get("/api/v1/scientific/species/structure-search", ({ request }) => {
            capturedUrl = new URL(request.url)
            return HttpResponse.json({ records: [propanoicAcid] })
        }))
        const user = userEvent.setup(); page()
        await searchSpecies(user, nonCanonical)

        expect(await screen.findByRole("link", { name: /^CCC\(=O\)O/ })).toBeVisible()
        expect(screen.queryByText(propanoicAcid.species_entry_ref)).not.toBeInTheDocument()
        expect(screen.queryByText(/No exact/)).not.toBeInTheDocument()
        expect(capturedUrl?.pathname).toBe("/api/v1/scientific/species/structure-search")
        expect(capturedUrl?.searchParams.get("query_smiles")).toBe(nonCanonical)
        expect(capturedUrl?.searchParams.get("mode")).toBe("exact")
    })

    it("routes InChI the same way -- through structure-search mode=exact, not string equality", async () => {
        let capturedUrl: URL | undefined
        server.use(http.get("/api/v1/scientific/species/structure-search", ({ request }) => {
            capturedUrl = new URL(request.url)
            return HttpResponse.json({ records: [propanoicAcid] })
        }))
        const user = userEvent.setup(); page()
        const inchi = "InChI=1S/C3H6O2/c1-2-3(4)5/h2H2,1H3,(H,4,5)"
        await searchSpecies(user, inchi)

        expect(await screen.findByRole("link", { name: /^CCC\(=O\)O/ })).toBeVisible()
        expect(screen.queryByText(propanoicAcid.species_entry_ref)).not.toBeInTheDocument()
        expect(capturedUrl?.searchParams.get("query_inchi")).toBe(inchi)
        expect(capturedUrl?.searchParams.get("mode")).toBe("exact")
    })

    it("a formula query still goes through the formula path, never through RDKit/structure-search", async () => {
        let capturedUrl: URL | undefined
        server.use(http.get("/api/v1/scientific/species/search", ({ request }) => {
            capturedUrl = new URL(request.url)
            return HttpResponse.json({ records: [methylRadical] })
        }))
        const user = userEvent.setup(); page()
        await searchSpecies(user, "CH3")

        expect(await screen.findByRole("link", { name: /^\[CH3\] charge/ })).toBeVisible()
        expect(screen.queryByText(methylRadical.species_ref)).not.toBeInTheDocument()
        expect(capturedUrl?.pathname).toBe("/api/v1/scientific/species/search")
        expect(capturedUrl?.searchParams.get("formula")).toBe("CH3")
        expect(capturedUrl?.searchParams.has("query_smiles")).toBe(false)
    })

    it("reports an unparseable SMILES as invalid, distinct from 'not found' and from a generic failure", async () => {
        server.use(http.get("/api/v1/scientific/species/structure-search", () =>
            HttpResponse.json(
                {
                    code: "invalid_structure_query",
                    detail: "invalid_structure_query: RDKit could not parse the SMILES supplied as query_smiles.",
                },
                { status: 422 },
            )
        ))
        const user = userEvent.setup(); page()
        await searchSpecies(user, "smiles:not((a valid smiles")

        const message = await screen.findByText(/could not be parsed/i)
        expect(message).toBeVisible()
        expect(screen.queryByText(/No exact/)).not.toBeInTheDocument()
        expect(screen.queryByText(/archive could not complete that search/i)).not.toBeInTheDocument()
    })

    it("reports a double 429 in the same plain-language wording as everywhere else, not the generic failure message", async () => {
        server.use(http.get("/api/v1/scientific/species/search", () => (
            HttpResponse.json({ code: "rate_limited" }, { status: 429, headers: { "Retry-After": "20" } })
        )))
        page()
        fireEvent.change(await screen.findByLabelText("Molecule: name, formula, SMILES, InChI, InChIKey or TCKDB ref"), { target: { value: "CH3" } })
        fireEvent.click(screen.getByRole("button", { name: "Search" }))

        vi.useFakeTimers()
        await act(async () => { await vi.advanceTimersByTimeAsync(0) })
        await act(async () => { await vi.advanceTimersByTimeAsync(20_000) })

        const message = screen.getByText(/receiving too many requests right now/)
        expect(message).toHaveTextContent(
            "The archive is receiving too many requests right now. Wait about 20 seconds and reload the page.",
        )
        expect(message.textContent).not.toMatch(/\d+s\b/)
        expect(screen.queryByText(/archive could not complete that search/i)).not.toBeInTheDocument()
    })

    it("reports a genuine zero-record structure-search result as 'not found', not as invalid", async () => {
        server.use(http.get("/api/v1/scientific/species/structure-search", () =>
            HttpResponse.json({ records: [] })
        ))
        const user = userEvent.setup(); page()
        await searchSpecies(user, "smiles:CCO")

        const message = await screen.findByText(/No exact SMILES record was found/i)
        expect(message).toBeVisible()
        expect(screen.queryByText(/could not be parsed/i)).not.toBeInTheDocument()
    })

    it("leaves a no-match result to the existing status message, with no second announcement", async () => {
        server.use(http.get("/api/v1/scientific/species/structure-search", () => HttpResponse.json({ records: [] })))
        // The announcer sets its message on a short timer; fake that timer so it can be flushed instead of waited for.
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true })
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime }); page()
        await searchSpecies(user, "smiles:CCO")
        expect(await screen.findByRole("status")).toHaveTextContent(/No exact SMILES record was found/)
        act(() => { vi.runOnlyPendingTimers() })
        expect(document.querySelector(".announcer")).toBeEmptyDOMElement()
    })

    it("announces the number of matches through the live region", async () => {
        server.use(http.get("/api/v1/scientific/species/structure-search", () =>
            HttpResponse.json({ records: [
                { species_ref: "spc_ethanol0000000000000000000", species_entry_ref: "spe_ethanol0000000000000000000", smiles: "CCO", charge: 0, multiplicity: 1 },
                { species_ref: "spc_ethanol0000000000000000001", species_entry_ref: "spe_ethanol0000000000000000001", smiles: "OCC", charge: 0, multiplicity: 1 },
            ] })
        ))
        const user = userEvent.setup(); page()
        await searchSpecies(user, "smiles:CCO")
        await waitFor(() => expect(document.querySelector(".announcer")).toHaveTextContent("2 matches"))
    })
})

/**
 * Species mode fires no "Reactions involving …" group automatically for a
 * structure query -- species mode means "search species", full stop. A small cross-link
 * that switches to reaction mode and runs the participation search only
 * when the reader asks for it.
 */
describe("species mode no longer auto-searches reactions -- a cross-link replaces it", () => {
    const nn = {
        species_ref: "spc_hydrazine00000000000000nn",
        species_entry_ref: "spe_hydrazine00000000000000nn",
        smiles: "NN",
        charge: 0,
        multiplicity: 1,
    }

    it.each([
        {
            kind: "structure",
            text: "smiles:NN",
            endpoint: "/api/v1/scientific/species/structure-search",
            body: { records: [nn] },
            link: /^NN/,
        },
        {
            kind: "formula",
            text: "CH3",
            endpoint: "/api/v1/scientific/species/search",
            body: { records: [methylRadical] },
            link: /^\[CH3\] charge/,
        },
    ])("never calls the reactions/browse endpoint for a species search by $kind", async ({ text, endpoint, body, link }) => {
        server.use(
            http.get(endpoint, () => HttpResponse.json(body)),
            // A normal answer, so a request that did happen could not fail the test by accident.
            reactionsBrowseHandler().handler,
        )
        const reactionRequests = forbidRequests(server, "/api/v1/scientific/reactions/browse")
        const user = userEvent.setup(); page()
        await searchSpecies(user, text)

        await screen.findByRole("link", { name: link })
        // Let any request the result handler started reach the network before looking.
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
        expect(screen.queryByRole("region", { name: "Reactions found" })).not.toBeInTheDocument()
        expect(reactionRequests).toEqual([])
    })

    it("offers a cross-link into reaction mode for a structure match, which switches mode and runs the search", async () => {
        server.use(
            http.get("/api/v1/scientific/species/structure-search", () => HttpResponse.json({ records: [nn] })),
            reactionsBrowseHandler([reactionRecord("rxe_a0000000000000000000000001")], 1).handler,
        )
        const user = userEvent.setup(); page()
        await searchSpecies(user, "smiles:NN")
        await screen.findByRole("link", { name: /^NN/ })

        const link = screen.getByRole("button", { name: /Also search reactions involving/ })
        await user.click(link)

        // Switched to reaction mode -- the label proves it, not just the result.
        expect(await screen.findByLabelText("Reaction: exact equation, SMILES or TCKDB ref")).toBeInTheDocument()
        expect(screen.getByRole("radio", { name: "Reactions" })).toHaveAttribute("aria-checked", "true")
        const region = await screen.findByRole("region", { name: "Reactions found" })
        expect(within(region).queryByText("rxe_a0000000000000000000000001")).not.toBeInTheDocument()
        expect(within(within(region).getByRole("listitem")).getByRole("link")).toHaveAttribute(
            "href", "/reaction-entries/rxe_a0000000000000000000000001",
        )
    })

    it("offers no cross-link for a formula query -- a reaction has no formula", async () => {
        server.use(http.get("/api/v1/scientific/species/search", () => HttpResponse.json({ records: [methylRadical] })))
        const user = userEvent.setup(); page()
        await searchSpecies(user, "CH3")

        await screen.findByRole("link", { name: /^\[CH3\] charge/ })
        expect(screen.queryByRole("button", { name: /Also search reactions/ })).not.toBeInTheDocument()
    })
})

describe("recognized public references route directly, regardless of which mode is selected", () => {
    it("gives a clear message for a recognized-but-unrouted reference, without attempting a structure search", async () => {
        const user = userEvent.setup(); page()
        await searchSpecies(user, "thm_aaaaaaaaaaaaaaaaaaaaaaaaaa")

        const message = await screen.findByText(/does not have a page for that record type yet/)
        expect(message).toBeVisible()
        expect(screen.queryByText(/could not be parsed/i)).not.toBeInTheDocument()
    })

    // A reaction ref fed to structure search and
    // reported unparseable must not occur in the mode-switch shape.
    it("a rxe_ reference typed while SPECIES mode is selected still routes to the reaction-entry page, not a structure-search failure", async () => {
        // No species-search handler registered at all, and no
        // reactions/browse handler either -- `onUnhandledRequest: "error"`
        // means a regression that funnelled this through EITHER search
        // endpoint (instead of navigating directly, as an `rxe_` reference
        // always should) would fail here for that reason alone.
        const user = userEvent.setup(); page()
        expect(screen.getByRole("radio", { name: "Molecules" })).toHaveAttribute("aria-checked", "true")
        await searchSpecies(user, "rxe_aaaaaaaaaaaaaaaaaaaaaaaaaa")

        expect(await screen.findByText("landed on reaction-entry record")).toBeVisible()
    })

    it("a spc_ reference typed while REACTION mode is selected still resolves and navigates to the species page, not a parse failure", async () => {
        // A properly-shaped 26-char body (`REF_BODY` convention,
        // `recordModel.test.ts`) -- `methylRadical.species_ref` above is a
        // realistic-LOOKING fixture but is one character too long to match
        // the ref shape itself, which is not what this test is about.
        const validSpeciesRef = "spc_aaaaaaaaaaaaaaaaaaaaaaaaaa"
        server.use(http.get("/api/v1/scientific/species/search", ({ request }) => {
            const url = new URL(request.url)
            expect(url.searchParams.get("species_ref")).toBe(validSpeciesRef)
            return HttpResponse.json({ records: [{ ...methylRadical, species_ref: validSpeciesRef }] })
        }))
        const user = userEvent.setup(); page()
        await searchReactions(user, validSpeciesRef)

        expect(await screen.findByText("landed on species record")).toBeVisible()
        expect(screen.queryByText(/more than one reaction arrow|both sides|Enter a structure/i)).not.toBeInTheDocument()
    })
})

describe("identifier option ordering (species mode)", () => {
    it("offers SMILES before Formula when a value is ambiguous", async () => {
        const user = userEvent.setup(); page()
        await searchSpecies(user, "CCO")
        const choices = await screen.findAllByRole("button", { name: /^(SMILES|Formula)$/ })
        expect(choices.map((button) => button.textContent)).toEqual(["SMILES", "Formula"])
    })

    it("lists the accepted kinds in the input placeholder, name first", async () => {
        page()
        const placeholder = (await screen.findByLabelText("Molecule: name, formula, SMILES, InChI, InChIKey or TCKDB ref"))
            .getAttribute("placeholder") ?? ""
        expect(placeholder).toBe("Name, formula, SMILES, InChI, InChIKey or spc_/spe_ ref")
    })

    it("the ambiguity picker never appears in reaction mode -- reactions have no formula concept", async () => {
        const user = userEvent.setup(); page()
        await searchReactions(user, "CCO")
        expect(screen.queryByRole("button", { name: "Formula" })).not.toBeInTheDocument()
    })
})

// ---------------------------------------------------------------------------
// Reaction mode
// ---------------------------------------------------------------------------

describe("reaction mode: label, placeholder, and help text are reaction-specific", () => {
    it("updates the accessible label, placeholder, and help text the moment reaction mode is selected", async () => {
        const user = userEvent.setup(); page()
        expect(screen.getByLabelText("Molecule: name, formula, SMILES, InChI, InChIKey or TCKDB ref")).toBeInTheDocument()

        await switchToReactions(user)

        // Mutation-table item (b): the label must not stay on the species
        // wording once reaction mode is active.
        expect(screen.queryByLabelText("Molecule: name, formula, SMILES, InChI, InChIKey or TCKDB ref")).not.toBeInTheDocument()
        const input = screen.getByLabelText("Reaction: exact equation, SMILES or TCKDB ref")
        expect(input.getAttribute("placeholder")).toMatch(/rxn_|rxe_/)
        expect(input.getAttribute("placeholder")).toContain("NN,[H] -> N,[NH2]")
        expect(input.getAttribute("placeholder")).not.toContain("<>")
        expect(input.getAttribute("placeholder")).not.toContain("formula")
        expect(screen.getByText(/Entries written either way round are found/)).toBeVisible()
        // The help text does not explain arrow semantics at all -- every
        // arrow means the same thing, so there is
        // no per-arrow behaviour left to document here.
        expect(screen.queryByText(/is forward/i)).not.toBeInTheDocument()
    })
})

describe("reaction mode: a bare structure is a participation search (either side)", () => {
    it("finds reactions for a bare SMILES with no arrow", async () => {
        const { handler, capturedUrl } = reactionsBrowseHandler(
            [reactionRecord("rxe_a0000000000000000000000001")], 20,
        )
        server.use(handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "NN")

        const region = await screen.findByRole("region", { name: "Reactions found" })
        expect(within(region).getByRole("heading", { name: /Reactions matching NN/ })).toBeVisible()
        expect(within(within(region).getByRole("listitem")).getByRole("link")).toHaveAttribute(
            "href", "/reaction-entries/rxe_a0000000000000000000000001",
        )
        expect(capturedUrl()?.searchParams.getAll("reactant_smiles")).toEqual(["NN"])
        expect(capturedUrl()?.searchParams.get("orientation")).toBe("any")
        expect(capturedUrl()?.searchParams.getAll("product_smiles")).toEqual([])
    })

    it("truncates to a handful of rows and links through to /reactions with the matching filter", async () => {
        const shown = ["a", "b", "c", "d", "e"].map((letter) => reactionRecord(`rxe_${letter}0000000000000000000000${letter}`))
        server.use(reactionsBrowseHandler(shown, 20).handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "NN")

        const region = await screen.findByRole("region", { name: "Reactions found" })
        expect(within(region).getAllByRole("listitem")).toHaveLength(5)
        const seeAll = within(region).getByRole("link", { name: /See all 20 reactions/ })
        expect(seeAll).toHaveAttribute("href", `/reactions?reactant_smiles=${encodeURIComponent("NN")}&orientation=any`)
    })

    // Mutation-table item (f): commas -- never `+` -- separate species on
    // one side. A charged SMILES like `[NH4+]` must reach the request
    // intact, as ONE `reactant_smiles` value, not split at the `+`.
    it("sends a comma-list as several reactant_smiles values, leaving a `+`-bearing SMILES intact", async () => {
        const { handler, capturedUrl } = reactionsBrowseHandler([], 0)
        server.use(handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "NN,[NH4+]")

        await screen.findByText(/No reaction in this archive lists/)
        expect(capturedUrl()?.searchParams.getAll("reactant_smiles")).toEqual(["NN", "[NH4+]"])
    })

    it("states a genuine zero-reaction result honestly, distinguishing 'together on one side' for a multi-structure query", async () => {
        server.use(reactionsBrowseHandler([], 0).handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "NN,[H]")

        expect(await screen.findByText("No reaction in this archive lists NN and [H] together on one side.")).toBeVisible()
        expect(screen.queryByRole("region", { name: "Reactions found" })).not.toBeInTheDocument()
    })
})

/**
 * Every arrow means the same thing: all five
 * recognised arrows split reactants from products identically and the
 * request is ALWAYS `orientation=any`, regardless of which one was
 * typed. Which individual rows only matched because the archive checked
 * the reverse orientation is stated per-row instead (next describe block).
 */
describe("reaction mode: every arrow splits reactants/products the same way and always searches orientation=any", () => {
    it.each(["<=>", "<->", "<>", "=>", "->"])("arrow %s sends the identical request", async (arrow) => {
        const { handler, capturedUrl } = reactionsBrowseHandler([reactionRecord("rxe_a0000000000000000000000001")], 1)
        server.use(handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, `NN,[H] ${arrow} N,[NH2]`)

        await screen.findByRole("region", { name: "Reactions found" })
        expect(capturedUrl()?.searchParams.getAll("reactant_smiles")).toEqual(["NN", "[H]"])
        expect(capturedUrl()?.searchParams.getAll("product_smiles")).toEqual(["N", "[NH2]"])
        expect(capturedUrl()?.searchParams.get("orientation")).toBe("any")
    })

    // Mutation-table item (e'): if the request silently narrowed to
    // the default `as_queried`, a reaction the archive holds only in the
    // opposite orientation would be lost from the result entirely --
    // not mislabelled, GONE. This is the regression the always-either
    // rule exists to prevent.
    it("finds a reaction that only matches in reverse -- proving orientation=any actually reaches the request, not a narrower default", async () => {
        const { handler, capturedUrl } = reactionsBrowseHandler(
            [reactionRecord("rxe_a0000000000000000000000001", "opposite")], 1,
        )
        server.use(handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "NN,[H] -> N,[NH2]")

        const region = await screen.findByRole("region", { name: "Reactions found" })
        expect(within(region).getByRole("heading")).toBeVisible()
        expect(capturedUrl()?.searchParams.get("orientation")).toBe("any")
    })
})

/**
 * Mutation-table item (h): a reverse match that renders with no
 * indication of HOW it matched leaves a reader unable to tell a row that
 * matched as written from one that only matched because the archive also
 * checked the opposite orientation -- exactly the information the arrow
 * implies, so it is stated per row instead.
 */
describe("reaction mode: a reverse match is labelled on the row itself, the same wording /reactions uses", () => {
    it("renders 'This entry is written the other way round from your search' only for a row whose entry_orientation is opposite", async () => {
        server.use(reactionsBrowseHandler(
            [
                reactionRecord("rxe_a0000000000000000000000001", "opposite"),
                reactionRecord("rxe_b0000000000000000000000002", "as_queried"),
            ],
            2,
        ).handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "NN")

        const region = await screen.findByRole("region", { name: "Reactions found" })
        const rows = within(region).getAllByRole("listitem")
        expect(within(rows[0]).getByText("This entry is written the other way round from your search")).toBeVisible()
        expect(within(rows[1]).queryByText("This entry is written the other way round from your search")).not.toBeInTheDocument()
    })

    it("tells the entries of one reaction apart by version and family", async () => {
        const one = { reaction_ref: "rxn_same" }
        server.use(reactionsBrowseHandler(
            [
                reactionRecord("rxe_a0000000000000000000000001", "as_queried", { ...one, deposit_position: 3, family: "H_Abstraction", family_display_name: "Hydrogen Abstraction" }),
                reactionRecord("rxe_b0000000000000000000000002", "as_queried", { ...one, deposit_position: 2, family: null, depositor_supplied: { reaction_family: "My Own family", reaction_family_source_note: "named in our group notes" } }),
                reactionRecord("rxe_c0000000000000000000000003", "as_queried", { ...one, deposit_position: 1, family: null }),
            ],
            3,
        ).handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "NN")

        const region = await screen.findByRole("region", { name: "Reactions found" })
        const context = within(region).getAllByRole("listitem").map((row) => row.querySelector(".search-result-context")?.textContent)
        expect(context).toEqual([
            "Version 3 · Hydrogen Abstraction",
            "Version 2 · Family stated by the depositor: My Own family",
            "Version 1 · family not recorded",
        ])
    })

    it("shows a derived family on a search result with an asterisk button, outside the result link", async () => {
        server.use(reactionsBrowseHandler([
            reactionRecord("rxe_a0000000000000000000000001", "as_queried", {
                family: null,
                family_display: { source: "derived", stored_copy: "current", inconclusive_families: [], families: [{ family: "H_Abstraction", display_name: "Hydrogen Abstraction" }] },
            }),
        ], 1).handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "NN")

        const region = await screen.findByRole("region", { name: "Reactions found" })
        const button = within(region).getByRole("button", { name: "Why Hydrogen Abstraction is marked" })
        expect(button.closest("a")).toBeNull()
        expect(region.querySelector(".search-result-context")?.textContent).toContain("Hydrogen Abstraction*")
        await user.click(button)
        expect(within(region).getByRole("tooltip", { hidden: true })).toHaveTextContent("TCKDB derived this family")
    })

    it("renders no note at all when entry_orientation is absent (an older API) -- never asserts a fact the archive did not send", async () => {
        server.use(reactionsBrowseHandler([reactionRecord("rxe_a0000000000000000000000001", null)], 1).handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "NN")

        await screen.findByRole("region", { name: "Reactions found" })
        expect(screen.queryByText("This entry is written the other way round from your search")).not.toBeInTheDocument()
    })
})

describe("reaction mode: a malformed equation is a parse failure, distinct from an empty result", () => {
    it("rejects two arrows without ever calling the archive", async () => {
        server.use(reactionsBrowseHandler().handler)
        const archiveRequests = forbidRequests(server, "/api/v1/scientific/reactions/browse")
        const user = userEvent.setup(); page()
        await searchReactions(user, "NN => N => [H]")

        const message = await screen.findByText(/more than one reaction arrow/i)
        expect(message).toBeVisible()
        expect(screen.queryByText(/No reaction in this archive/)).not.toBeInTheDocument()
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
        expect(archiveRequests).toEqual([])
    })

    it("rejects a bare arrow with nothing on either side, without ever calling the archive", async () => {
        server.use(reactionsBrowseHandler().handler)
        const archiveRequests = forbidRequests(server, "/api/v1/scientific/reactions/browse")
        const user = userEvent.setup(); page()
        await searchReactions(user, " <> ")

        const message = await screen.findByText(/at least one side/i)
        expect(message).toBeVisible()
        expect(screen.queryByText(/No reaction in this archive/)).not.toBeInTheDocument()
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
        expect(archiveRequests).toEqual([])
    })
})

/**
 * A one-sided equation (e.g. `<>[NH2]`, for a reader who knows only the products)
 * reaches the network -- sending ONLY the side actually
 * given, never a guessed or empty-string value for the unwritten side
 * (`buildReactionBrowseQuery`/`splitSmilesList` already omit the param
 * entirely for an empty array, the same mechanic a bare "participation"
 * query's missing `product_smiles` already relies on). Still always
 * `orientation=any`, same as every other reaction-mode query -- there is
 * no separate mode this shape narrows into. The side
 * written does not filter the result (every search finds a structure on whichever side an entry
 * writes it) -- so this suite asserts the REQUEST shape and that rows
 * still carry their own honest `entryOrientation` label, never a message
 * claiming the query was narrowed by the side written.
 */
describe("reaction mode: a one-sided equation (products-only or reactants-only) sends only the side given", () => {
    it("'<> [NH2]' sends only product_smiles, no reactant_smiles, still orientation=any", async () => {
        const { handler, capturedUrl } = reactionsBrowseHandler([reactionRecord("rxe_a0000000000000000000000001")], 1)
        server.use(handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "<> [NH2]")

        await screen.findByRole("region", { name: "Reactions found" })
        expect(capturedUrl()?.searchParams.getAll("product_smiles")).toEqual(["[NH2]"])
        expect(capturedUrl()?.searchParams.getAll("reactant_smiles")).toEqual([])
        expect(capturedUrl()?.searchParams.get("orientation")).toBe("any")
    })

    it("'[NH2] <>' sends only reactant_smiles, no product_smiles, still orientation=any", async () => {
        const { handler, capturedUrl } = reactionsBrowseHandler([reactionRecord("rxe_a0000000000000000000000001")], 1)
        server.use(handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "[NH2] <>")

        await screen.findByRole("region", { name: "Reactions found" })
        expect(capturedUrl()?.searchParams.getAll("reactant_smiles")).toEqual(["[NH2]"])
        expect(capturedUrl()?.searchParams.getAll("product_smiles")).toEqual([])
        expect(capturedUrl()?.searchParams.get("orientation")).toBe("any")
    })

    // A one-sided query's results are ordinary reaction rows, each still
    // carrying its own `entryOrientation` -- the per-row label is the
    // honest signal for how a match was found, not a sentence attached to
    // the query description explaining that the unwritten side did not
    // narrow anything.
    it("a one-sided query's rows still carry their own matched-direction label", async () => {
        server.use(reactionsBrowseHandler(
            [
                reactionRecord("rxe_a0000000000000000000000001", "opposite"),
                reactionRecord("rxe_b0000000000000000000000002", "as_queried"),
            ],
            2,
        ).handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "<> [NH2]")

        const region = await screen.findByRole("region", { name: "Reactions found" })
        const rows = within(region).getAllByRole("listitem")
        expect(within(rows[0]).getByText("This entry is written the other way round from your search")).toBeVisible()
        expect(within(rows[1]).queryByText("This entry is written the other way round from your search")).not.toBeInTheDocument()
    })

    it("the heading reads cleanly with no stray space next to the arrow on either side", async () => {
        server.use(reactionsBrowseHandler([reactionRecord("rxe_a0000000000000000000000001")], 1).handler)
        const user = userEvent.setup(); page()
        await searchReactions(user, "<> [NH2]")

        const region = await screen.findByRole("region", { name: "Reactions found" })
        expect(within(region).getByRole("heading", { name: "Reactions matching → [NH2]" })).toBeVisible()
    })
})

describe("reaction mode: rate limiting and generic failures are reported plainly", () => {
    it("reports a 429 in the same plain-language wording as species mode", async () => {
        server.use(http.get("/api/v1/scientific/reactions/browse", () => (
            HttpResponse.json({ code: "rate_limited" }, { status: 429, headers: { "Retry-After": "15" } })
        )))
        const user = userEvent.setup(); page()
        await switchToReactions(user)
        fireEvent.change(screen.getByLabelText("Reaction: exact equation, SMILES or TCKDB ref"), { target: { value: "NN" } })
        fireEvent.click(screen.getByRole("button", { name: "Search" }))

        vi.useFakeTimers()
        await act(async () => { await vi.advanceTimersByTimeAsync(0) })
        await act(async () => { await vi.advanceTimersByTimeAsync(15_000) })

        expect(screen.getByText(/receiving too many requests right now/)).toBeVisible()
    })
})
