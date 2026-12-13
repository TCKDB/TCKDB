import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import App from "../App"
import { resetAllRequestCaches } from "../api/requestCache"
import { recordRequests } from "../test/referenceTier"

const ENTRY = "spe_bare"
const SPECIES = "spc_bare"
const NOTICE = "No data has been deposited for this molecule."
const server = setupServer(http.get("/api/v1/auth/me", () => new HttpResponse(null, { status: 401 })))

beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.events.removeAllListeners()
    server.resetHandlers()
    resetAllRequestCaches()
    cleanup()
    window.history.replaceState({}, "", "/")
})
afterAll(() => server.close())

const none = { has_thermo: false, has_statmech: false, has_transport: false, has_conformers: false, calculation_count: 0 }
const summary = { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }

type Options = {
    availability?: typeof none
    referenceNotShown?: number
    /** How many reaction entries name this entry. */
    reactions?: number
    /** The read of the numbers is held until released. */
    hold?: Promise<void>
}

function participant(ref: string, smiles: string, formula: string, index: number) {
    return { species_entry_ref: ref, species_entry_label: null, smiles, formula, stoichiometry: 1, participant_index: index, review: { status: "not_reviewed" } }
}

function reactionRecord(index: number) {
    return {
        reaction_ref: `rxn_${index}`, reaction_entry_ref: `rxe_${index}`, deposit_position: index, equation: "x", family: null,
        review: { status: "not_reviewed" },
        reactants: [participant(ENTRY, "NN", "H4N2", 1), participant("spe_oh", "[OH]", "HO", 2)],
        products: [participant("spe_x", "[NH2]", "H2N", 1), participant("spe_w", "O", "H2O", 2)],
        availability: { has_kinetics: false, has_transition_state: false, kinetics_count: 0 },
    }
}

function list(request: Request, records: unknown[], echo: object = {}) {
    const query = new URL(request.url).searchParams
    const offset = Number(query.get("offset") ?? 0)
    const limit = Number(query.get("limit") ?? 50)
    const page = records.slice(offset, offset + limit)
    return HttpResponse.json({
        species_entry_ref: ENTRY, review_summary: summary, records: page,
        pagination: { offset, limit, returned: page.length, total: records.length }, request: echo,
    })
}

function handlers(options: Options = {}) {
    const reactions = Array.from({ length: options.reactions ?? 0 }, (_, index) => reactionRecord(index + 1))
    const echo = options.referenceNotShown
        ? { reference_tier: { not_shown: options.referenceNotShown, include_with: "include_reference=true", counted: "records", mode: "offset" } }
        : {}
    const numbers = async (request: Request) => {
        if (options.hold) await options.hold
        return list(request, [], echo)
    }
    return [
        http.get("/api/v1/scientific/species/search", () => HttpResponse.json({ records: [{
            species_ref: SPECIES, canonical_smiles: "NN", inchi_key: "OAKJQQAXSVQMHS-UHFFFAOYSA-N", formula: "H4N2", charge: 0, multiplicity: 1,
            entries: [{
                species_entry_ref: ENTRY, species_entry_kind: "minimum", electronic_state_kind: "ground",
                review: { status: "not_reviewed" }, availability: options.availability ?? none,
            }],
        }] })),
        http.get("/api/v1/scientific/conformers/search", () => HttpResponse.json({ records: [] })),
        http.get(`/api/v1/scientific/species-entries/${ENTRY}/thermo`, ({ request }) => numbers(request)),
        http.get(`/api/v1/scientific/species-entries/${ENTRY}/statmech`, ({ request }) => numbers(request)),
        http.get(`/api/v1/scientific/species-entries/${ENTRY}/transport`, ({ request }) => numbers(request)),
        http.get("/api/v1/scientific/species-calculations/search", () => HttpResponse.json({ records: [], pagination: { offset: 0, limit: 1, returned: 0, total: 0 } })),
        http.get(`/api/v1/scientific/species-entries/${ENTRY}/conformer-usage`, () => HttpResponse.json({ species_entry_ref: ENTRY, groups: [], ensemble_thermo_refs: [] })),
        http.get("/api/v1/scientific/networks/search", () => HttpResponse.json({ records: [], pagination: { offset: 0, limit: 1, returned: 0, total: 0 } })),
        http.get("/api/v1/scientific/reactions/search", ({ request }) => {
            const query = new URL(request.url).searchParams
            const scoped = query.has("reactant_entry_refs")
            const limit = Number(query.get("limit") ?? 20)
            // The page's own molecule probe counts every reaction naming the molecule, by SMILES.
            const rows = scoped ? reactions : Array.from({ length: 9 }, (_, index) => reactionRecord(index + 1))
            return HttpResponse.json({
                review_summary: summary, records: rows.slice(0, limit),
                pagination: { offset: 0, limit, returned: Math.min(limit, rows.length), total: rows.length },
            })
        }),
    ]
}

async function open(options: Options = {}) {
    server.use(...handlers(options))
    window.history.replaceState({}, "", `/species-entries/${ENTRY}`)
    render(<App />)
    await screen.findByRole("heading", { level: 1 })
}

const scopedReads = (urls: URL[]) => urls.filter((url) => url.pathname.endsWith("/reactions/search") && url.searchParams.has("reactant_entry_refs"))

describe("a species entry with no data", () => {
    it("says once that nothing was deposited and links the reaction entries that name it", async () => {
        await open({ reactions: 1 })
        const notice = await screen.findByRole("region", { name: "No data deposited" })
        expect(within(notice).getByText(NOTICE)).toBeVisible()
        await waitFor(() => expect(notice).toHaveTextContent("It is named in 1 reaction entry."))
        const link = within(notice).getByRole("link")
        expect(link).toHaveAttribute("href", "/reaction-entries/rxe_1")
        expect(link).toHaveTextContent("NN + [OH] → [NH2] + O")
        expect(link).toHaveAccessibleName(/reacts to form.*· Version 1$/)
        expect(screen.getAllByText(NOTICE)).toHaveLength(1)
        expect(screen.queryByText(/No conformers are recorded/)).not.toBeInTheDocument()
        expect(screen.queryByText(/No thermochemistry, statistical mechanics or transport records/)).not.toBeInTheDocument()
        expect(screen.queryByText("Archive availability")).not.toBeInTheDocument()
    })

    it("plural and the count of entries beyond the ones listed", async () => {
        await open({ reactions: 7 })
        const notice = await screen.findByRole("region", { name: "No data deposited" })
        await waitFor(() => expect(notice).toHaveTextContent("It is named in 7 reaction entries."))
        expect(within(notice).getAllByRole("link").filter((link) => link.getAttribute("href")?.startsWith("/reaction-entries/"))).toHaveLength(5)
        expect(notice).toHaveTextContent("and 2 more")
    })

    it("is plain page content, not a live region, and tells equal equations apart by version", async () => {
        await open({ reactions: 3 })
        const notice = await screen.findByRole("region", { name: "No data deposited" })
        await waitFor(() => expect(notice).toHaveTextContent("It is named in 3 reaction entries."))
        expect(notice).not.toHaveAttribute("role")
        expect(notice.closest("[aria-live], [role=status], [role=alert]")).toBeNull()
        const names = within(notice).getAllByRole("link").map((link) => link.textContent)
        expect(new Set(names).size).toBe(3)
        expect(names.map((name) => name?.match(/Version \d+/)?.[0])).toEqual(["Version 1", "Version 2", "Version 3"])
    })

    it("names no reactions when none exist", async () => {
        await open({ reactions: 0 })
        const notice = await screen.findByRole("region", { name: "No data deposited" })
        expect(within(notice).getByText(NOTICE)).toBeVisible()
        expect(notice).not.toHaveTextContent("It is named in")
    })

    it("asks for the reactions of this entry only, once", async () => {
        const urls = recordRequests(server)
        await open({ reactions: 1 })
        await screen.findByRole("region", { name: "No data deposited" })
        await waitFor(() => expect(scopedReads(urls)).toHaveLength(1))
        const scoped = scopedReads(urls)
        expect(scoped).toHaveLength(1)
        expect(scoped[0].searchParams.getAll("reactant_entry_refs")).toEqual([ENTRY])
        expect(scoped[0].searchParams.get("orientation")).toBe("any")
    })

    it("says nothing about missing data for an entry that only has reported values", async () => {
        await open({ referenceNotShown: 2, reactions: 1 })
        expect(await screen.findByRole("group", { name: "Reference thermo records" })).toBeVisible()
        expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
        expect(screen.queryByRole("region", { name: "No data deposited" })).not.toBeInTheDocument()
    })

    it("is not shown for an entry with calculations and nothing else, and asks for no reactions", async () => {
        const urls = recordRequests(server)
        await open({ availability: { ...none, calculation_count: 3 }, reactions: 1 })
        await screen.findByRole("heading", { name: "Numbers for this entry" })
        await waitFor(() => expect(screen.getByText(/No thermochemistry, statistical mechanics or transport records/)).toBeVisible())
        expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
        expect(scopedReads(urls)).toHaveLength(0)
    })

    it("is withheld while the numbers are still loading", async () => {
        let release: () => void = () => {}
        const hold = new Promise<void>((resolve) => { release = resolve })
        await open({ hold, reactions: 1 })
        await screen.findByText("Loading the numbers for this entry…")
        expect(screen.queryByText(NOTICE)).not.toBeInTheDocument()
        release()
        expect(await screen.findByText(NOTICE)).toBeVisible()
    })
})
