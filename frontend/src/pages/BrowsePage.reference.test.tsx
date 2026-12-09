import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import App from "../App"
import { recordRequests, referencePagination, referenceTierEcho, referenceWindow, withSwitch } from "../test/referenceTier"

const SPECIES = "/api/v1/scientific/species/browse"
const REACTIONS = "/api/v1/scientific/reactions/browse"
const TS = "/api/v1/scientific/transition-states/browse"
const BLOCK = "Reported-only entries"

const server = setupServer(http.get("/api/v1/auth/me", () => new HttpResponse(null, { status: 401 })))
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.events.removeAllListeners()
    server.resetHandlers()
    cleanup()
    window.history.replaceState({}, "", "/")
})
afterAll(() => server.close())

const echo = { profile: "exploratory", filter: {}, include: [] }

function speciesRow(ref: string, smiles: string, entryRef: string, review = "not_reviewed") {
    return {
        species_ref: ref, canonical_smiles: smiles, inchi_key: `${ref}-KEY`, formula: null, charge: 0, multiplicity: 2, stereo_kind: "achiral",
        entries: [{
            species_entry_ref: entryRef, species_entry_kind: "minimum", electronic_state_kind: "ground",
            review: { status: review }, availability: { has_thermo: false, has_statmech: false, has_transport: false, has_conformers: false, calculation_count: 0 },
        }],
    }
}

function reactionRow(ref: string, entryRef: string, review = "not_reviewed") {
    return {
        reaction_ref: ref, reaction_entry_ref: entryRef, equation: null, entry_orientation: "as_queried", family: null, review: { status: review },
        reactants: [{ species_entry_ref: "spe_o", species_entry_label: null, smiles: "[O]", formula: "O", stoichiometry: 1, participant_index: 1 }],
        products: [{ species_entry_ref: "spe_oh", species_entry_label: null, smiles: "[OH]", formula: "OH", stoichiometry: 1, participant_index: 1 }],
        availability: { has_kinetics: false, has_transition_state: false, has_path_search: false, has_atom_map: false, kinetics_count: 0 },
    }
}

type Rows = { scientific: object[]; references: object[]; notShown: number | null }

function listing(request: Request, { scientific, references, notShown }: Rows) {
    const url = new URL(request.url)
    const offset = Number(url.searchParams.get("offset") ?? 0)
    const limit = Number(url.searchParams.get("limit") ?? 20)
    const page = scientific.slice(offset, offset + limit)
    const body: Record<string, unknown> = {
        request: { ...echo, ...(notShown === null ? {} : { reference_tier: referenceTierEcho(notShown, "entries") }) },
        review_summary: { approved: 0, under_review: 0, not_reviewed: scientific.length, deprecated: 0, rejected: 0, total: scientific.length },
        records: page,
        pagination: { offset, limit, returned: page.length, total: scientific.length },
    }
    if (url.searchParams.get("include_reference") === "true") {
        const window = referenceWindow(url)
        const slice = references.slice(window.offset, window.offset + window.limit)
        body.reference_entries = slice
        body.reference_pagination = referencePagination(window.offset, window.limit, slice.length, references.length)
    }
    return HttpResponse.json(body)
}

const speciesReference = (ref: string, smiles: string, entryRef: string) => ({ ...speciesRow(ref, smiles, entryRef, "approved"), tier: "reference" })
const reactionReference = (ref: string, entryRef: string) => ({ ...reactionRow(ref, entryRef, "approved"), tier: "reference" })

const vocabHandlers = () => ["methods", "basis-sets", "software", "workflow-tools", "software-versions", "workflow-tool-versions"].map((path) =>
    http.get(`/api/v1/scientific/meta/${path}`, () => HttpResponse.json({ results: [] })))

function serveSpecies(rows: Rows) {
    server.use(http.get(SPECIES, ({ request }) => listing(request, rows)), ...vocabHandlers())
}

function serveReactions(rows: Rows) {
    server.use(
        http.get(REACTIONS, ({ request }) => listing(request, rows)),
        http.get("/api/v1/scientific/meta/reaction-families", () => HttpResponse.json({ results: [] })),
        ...vocabHandlers(),
    )
}

function open(path: string) {
    window.history.replaceState({}, "", path)
    render(<App />)
}

const group = () => screen.findByRole("group", { name: "Reference entries" })

describe("browse reference-only entries", () => {
    it("species browse shows N reference entries not shown, singular for one", async () => {
        serveSpecies({ scientific: [speciesRow("spc_sci", "[CH3]", "spe_sci")], references: [speciesReference("spc_ref", "CC", "spe_ref")], notShown: 3 })
        open("/species")
        expect(within(await group()).getByText("3 reference entries not shown")).toBeVisible()
        expect(within(await group()).getByRole("button", { name: "Show" })).toHaveAttribute("aria-expanded", "false")
        cleanup()
        serveSpecies({ scientific: [speciesRow("spc_sci", "[CH3]", "spe_sci")], references: [speciesReference("spc_ref", "CC", "spe_ref")], notShown: 1 })
        open("/species")
        expect(await screen.findByText("1 reference entry not shown")).toBeVisible()
    })

    it("shows no line when nothing is counted or the echo is absent", async () => {
        serveSpecies({ scientific: [speciesRow("spc_sci", "[CH3]", "spe_sci")], references: [], notShown: 0 })
        open("/species")
        await screen.findByText(/records? · showing/)
        expect(screen.queryByRole("group", { name: "Reference entries" })).not.toBeInTheDocument()
        cleanup()
        serveSpecies({ scientific: [speciesRow("spc_sci", "[CH3]", "spe_sci")], references: [], notShown: null })
        open("/species")
        await screen.findByText(/records? · showing/)
        expect(screen.queryByRole("group", { name: "Reference entries" })).not.toBeInTheDocument()
    })

    it("Show requests species/browse with include_reference=true once and lists the entries apart from the scientific rows", async () => {
        serveSpecies({ scientific: [speciesRow("spc_sci", "[CH3]", "spe_sci")], references: [speciesReference("spc_ref", "CCO", "spe_ref")], notShown: 1 })
        const urls = recordRequests(server)
        open("/species")
        await screen.findByText(/records? · showing/)
        expect(withSwitch(urls)).toHaveLength(0)
        const user = userEvent.setup()
        await user.click(within(await group()).getByRole("button", { name: "Show" }))
        const block = await screen.findByRole("region", { name: BLOCK })
        await within(block).findByText("CCO")
        const switched = withSwitch(urls)
        expect(switched).toHaveLength(1)
        expect(switched[0].pathname).toBe(SPECIES)
        expect(switched[0].searchParams.get("reference_offset")).toBe("0")
        expect(switched[0].searchParams.get("reference_limit")).toBe("20")
        expect(switched[0].searchParams.get("species_entry_kind")).toBe("minimum")
        const scientificRows = document.querySelector(".browse-rows") as HTMLElement
        expect(scientificRows.querySelectorAll("li.browse-row")).toHaveLength(1)
        expect(scientificRows.textContent).not.toContain("CCO")
        expect(scientificRows).not.toContainElement(block)
        expect(block.querySelector(".browse-rows")).toBeNull()
        expect(within(block).getByText("Reference")).toBeVisible()
    })

    it("a reference species row has no review pill and links to the entry, not to the species overview", async () => {
        serveSpecies({ scientific: [], references: [speciesReference("spc_ref", "CCO", "spe_ref")], notShown: 1 })
        open("/species")
        const user = userEvent.setup()
        await user.click(within(await group()).getByRole("button", { name: "Show" }))
        const block = await screen.findByRole("region", { name: BLOCK })
        await within(block).findByText("CCO")
        expect(block.textContent).not.toMatch(/approved|not reviewed/i)
        const links = within(block).getAllByRole("link").map((link) => link.getAttribute("href"))
        expect(links).toContain("/species-entries/spe_ref")
        expect(links).not.toContain("/species/spc_ref")
    })

    it("a listing with only reference entries does not say nothing was deposited", async () => {
        serveSpecies({ scientific: [], references: [speciesReference("spc_ref", "CCO", "spe_ref")], notShown: 1 })
        open("/species")
        await group()
        expect(screen.getByText("No TCKDB scientific species records in this archive yet.")).toBeVisible()
        expect(screen.queryByText(/have been deposited/)).not.toBeInTheDocument()
    })

    it("keeps the block heading one level below the page title, and the count line drops 'not shown' while open", async () => {
        serveSpecies({ scientific: [speciesRow("spc_sci", "[CH3]", "spe_sci")], references: [speciesReference("spc_ref", "CCO", "spe_ref")], notShown: 1 })
        open("/species")
        const user = userEvent.setup()
        const countGroup = await group()
        await user.click(within(countGroup).getByRole("button", { name: "Show" }))
        const block = await screen.findByRole("region", { name: BLOCK })
        expect(within(block).getByRole("heading", { name: "Reported-only entries", level: 2 })).toBeVisible()
        expect(within(countGroup).getByText("1 reference entry")).toBeVisible()
        expect(within(countGroup).getByRole("status")).toHaveTextContent("Reported values loaded.")
    })

    it("reaction browse does the same, without availability pills", async () => {
        serveReactions({ scientific: [reactionRow("rxn_sci", "rxe_sci")], references: [reactionReference("rxn_ref", "rxe_ref")], notShown: 2 })
        const urls = recordRequests(server)
        open("/reactions")
        await screen.findByText(/records? · showing/)
        expect(within(await group()).getByText("2 reference entries not shown")).toBeVisible()
        const user = userEvent.setup()
        await user.click(within(await group()).getByRole("button", { name: "Show" }))
        const block = await screen.findByRole("region", { name: BLOCK })
        await waitFor(() => expect(within(block).getAllByRole("link").length).toBeGreaterThan(0))
        const switched = withSwitch(urls)
        expect(switched).toHaveLength(1)
        expect(switched[0].pathname).toBe(REACTIONS)
        expect(block.textContent).not.toMatch(/approved|not reviewed|no kinetics|has kinetics|transition state/i)
        const hrefs = within(block).getAllByRole("link").map((link) => link.getAttribute("href"))
        expect(hrefs).toContain("/reaction-entries/rxe_ref")
        expect(hrefs).not.toContain("/reactions/rxn_ref")
        const scientificRows = document.querySelector(".browse-rows") as HTMLElement
        expect(scientificRows.querySelectorAll("li.browse-row")).toHaveLength(1)
        expect(scientificRows.textContent).not.toMatch(/rxe_ref/)
    })

    it("the transition-state kind shows no reference line even when the echo carries a count", async () => {
        server.use(
            http.get(TS, () => HttpResponse.json({
                request: { ...echo, reference_tier: referenceTierEcho(4, "entries") },
                review_summary: { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 },
                records: [], pagination: { offset: 0, limit: 20, returned: 0, total: 0 },
            })),
            ...vocabHandlers(),
        )
        open("/transition-states")
        await screen.findByRole("heading", { name: /transition state/i })
        await waitFor(() => expect(screen.queryByText(/Loading/)).not.toBeInTheDocument())
        expect(screen.queryByText(/reference entr/)).not.toBeInTheDocument()
        expect(screen.queryByRole("group", { name: "Reference entries" })).not.toBeInTheDocument()
    })

    it("pages the reported-only list on its own offset", async () => {
        const references = Array.from({ length: 25 }, (_, index) => speciesReference(`spc_r${index}`, `Ref${index}Smiles`, `spe_r${index}`))
        serveSpecies({ scientific: [speciesRow("spc_sci", "[CH3]", "spe_sci")], references, notShown: 25 })
        const urls = recordRequests(server)
        open("/species")
        const user = userEvent.setup()
        await user.click(within(await group()).getByRole("button", { name: "Show" }))
        const block = await screen.findByRole("region", { name: BLOCK })
        await within(block).findByText("Ref0Smiles")
        const before = urls.length
        await user.click(within(block).getByRole("button", { name: "Next" }))
        await within(block).findByText("Ref20Smiles")
        const next = urls.slice(before)
        expect(next).toHaveLength(1)
        expect(next[0].searchParams.get("reference_offset")).toBe("20")
        expect(next[0].searchParams.get("offset")).toBe("0")
    })

    it("changing a filter collapses the block and starts its next opening at the first page", async () => {
        const references = Array.from({ length: 25 }, (_, index) => speciesReference(`spc_r${index}`, `Ref${index}Smiles`, `spe_r${index}`))
        serveSpecies({ scientific: [speciesRow("spc_sci", "[CH3]", "spe_sci")], references, notShown: 25 })
        const urls = recordRequests(server)
        open("/species")
        const user = userEvent.setup()
        await user.click(within(await group()).getByRole("button", { name: "Show" }))
        const block = await screen.findByRole("region", { name: BLOCK })
        await within(block).findByText("Ref0Smiles")
        await user.click(within(block).getByRole("button", { name: "Next" }))
        await within(block).findByText("Ref20Smiles")
        await user.type(screen.getByLabelText("Formula"), "C")
        await waitFor(() => expect(screen.queryByRole("region", { name: BLOCK })).not.toBeInTheDocument())
        expect(within(await group()).getByRole("button", { name: "Show" })).toHaveAttribute("aria-expanded", "false")
        const before = urls.length
        await user.click(within(await group()).getByRole("button", { name: "Show" }))
        await screen.findByRole("region", { name: BLOCK })
        await waitFor(() => expect(withSwitch(urls.slice(before))).toHaveLength(1))
        expect(withSwitch(urls.slice(before))[0].searchParams.get("reference_offset")).toBe("0")
        expect(withSwitch(urls.slice(before))[0].searchParams.get("formula")).toBe("C")
    })
})
