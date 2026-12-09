import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import App from "../App"
import { recordRequests } from "../test/referenceTier"
import { withoutDataEcho, withoutDataSwitch } from "../test/withoutData"

const SPECIES = "/api/v1/scientific/species/browse"
const REACTIONS = "/api/v1/scientific/reactions/browse"

const server = setupServer(http.get("/api/v1/auth/me", () => new HttpResponse(null, { status: 401 })))
/** The jsdom here has no storage of its own; these record every write so a test can see none was made. */
const writes: string[] = []
function recordingStorage(): Storage {
    const items = new Map<string, string>()
    return {
        get length() { return items.size },
        clear: () => items.clear(),
        getItem: (key: string) => items.get(key) ?? null,
        key: (index: number) => [...items.keys()][index] ?? null,
        removeItem: (key: string) => { items.delete(key) },
        setItem: (key: string, value: string) => { writes.push(`${key}=${value}`); items.set(key, value) },
    }
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
beforeEach(() => {
    writes.length = 0
    vi.stubGlobal("localStorage", recordingStorage())
    vi.stubGlobal("sessionStorage", recordingStorage())
})
afterEach(() => {
    vi.unstubAllGlobals()
    server.events.removeAllListeners()
    server.resetHandlers()
    cleanup()
    window.history.replaceState({}, "", "/")
})
afterAll(() => server.close())

const bare = { has_thermo: false, has_statmech: false, has_transport: false, has_conformers: false, calculation_count: 0 }
const full = { has_thermo: true, has_statmech: false, has_transport: false, has_conformers: true, calculation_count: 4 }

function row(ref: string, smiles: string, entryRef: string, availability = full) {
    return {
        species_ref: ref, canonical_smiles: smiles, inchi_key: `${ref}-KEY`, formula: null, charge: 0, multiplicity: 1, stereo_kind: "achiral",
        entries: [{
            species_entry_ref: entryRef, species_entry_kind: "minimum", electronic_state_kind: "ground",
            review: { status: "not_reviewed" }, availability,
        }],
    }
}

type Served = { notShown: number | null; total?: number }

/** The listing as the route answers it: the bare species appear only under the switch. */
function serve({ notShown, total }: Served) {
    server.use(
        http.get(SPECIES, ({ request }) => {
            const url = new URL(request.url)
            const offset = Number(url.searchParams.get("offset") ?? 0)
            const switched = url.searchParams.get("include_without_data") === "true"
            const records = [row("spc_data", "[CH3]", "spe_data"), ...(switched ? [row("spc_bare", "NCC", "spe_bare", bare)] : [])]
            return HttpResponse.json({
                request: { profile: "exploratory", filter: {}, include: [], ...(notShown === null ? {} : { without_data: withoutDataEcho(notShown) }) },
                review_summary: { approved: 0, under_review: 0, not_reviewed: records.length, deprecated: 0, rejected: 0, total: records.length },
                records,
                pagination: { offset, limit: 20, returned: records.length, total: total ?? records.length },
            })
        }),
        http.get(REACTIONS, () => HttpResponse.json({
            request: { profile: "exploratory", filter: {}, include: [], without_data: withoutDataEcho(5) },
            review_summary: { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 },
            records: [], pagination: { offset: 0, limit: 20, returned: 0, total: 0 },
        })),
        ...["methods", "basis-sets", "software", "workflow-tools", "software-versions", "workflow-tool-versions", "reaction-families"].map((path) =>
            http.get(`/api/v1/scientific/meta/${path}`, () => HttpResponse.json({ results: [] }))),
    )
}

function open(path: string) {
    window.history.replaceState({}, "", path)
    render(<App />)
}

const line = () => screen.findByRole("group", { name: "Entries with no data" })

describe("browse entries with no data", () => {
    it("says how many entries are not shown, with a Show button, singular for one", async () => {
        serve({ notShown: 3 })
        open("/species")
        const group = await line()
        expect(within(group).getByText("3 entries with no data not shown")).toBeVisible()
        expect(within(group).getByRole("button", { name: "Show" })).toHaveAttribute("aria-expanded", "false")
        cleanup()
        serve({ notShown: 1 })
        open("/species")
        expect(await screen.findByText("1 entry with no data not shown")).toBeVisible()
    })

    it("shows no line when none are counted or the echo is absent", async () => {
        serve({ notShown: 0 })
        open("/species")
        await screen.findByText(/records? · showing/)
        expect(screen.queryByRole("group", { name: "Entries with no data" })).not.toBeInTheDocument()
        expect(screen.queryByText(/no data/)).not.toBeInTheDocument()
        cleanup()
        serve({ notShown: null })
        open("/species")
        await screen.findByText(/records? · showing/)
        expect(screen.queryByRole("group", { name: "Entries with no data" })).not.toBeInTheDocument()
    })

    it("Show sends the switch exactly once, from the first page, and lists the entries in the normal rows", async () => {
        serve({ notShown: 1 })
        const urls = recordRequests(server)
        open("/species")
        await screen.findByText(/records? · showing/)
        expect(withoutDataSwitch(urls)).toHaveLength(0)
        const user = userEvent.setup()
        await user.click(within(await line()).getByRole("button", { name: "Show" }))
        await screen.findByText("NCC")
        const switched = withoutDataSwitch(urls)
        expect(switched).toHaveLength(1)
        expect(switched[0].pathname).toBe(SPECIES)
        expect(switched[0].searchParams.get("offset")).toBe("0")
        expect(window.location.search).toContain("include_without_data=true")
        expect(writes.filter((write) => write.includes("without_data"))).toEqual([])
        const rows = document.querySelector(".browse-rows") as HTMLElement
        expect(within(rows).getByText("NCC")).toBeVisible()
        const group = await line()
        expect(within(group).getByText("1 entry with no data shown")).toBeVisible()
        expect(within(group).getByRole("button", { name: "Hide" })).toHaveAttribute("aria-expanded", "true")
    })

    it("Show from a later page asks for the first page, and replaces the history entry", async () => {
        serve({ notShown: 1, total: 45 })
        const urls = recordRequests(server)
        open("/species")
        const user = userEvent.setup()
        await screen.findByText(/records? · showing/)
        await user.click(screen.getByRole("button", { name: "Next" }))
        await waitFor(() => expect(urls.some((url) => url.searchParams.get("offset") === "20")).toBe(true))
        await screen.findByText(/records? · showing/)
        const before = window.history.length
        await user.click(within(await line()).getByRole("button", { name: "Show" }))
        await screen.findByText("NCC")
        const switched = withoutDataSwitch(urls)
        expect(switched).toHaveLength(1)
        expect(switched[0].searchParams.get("offset")).toBe("0")
        expect(window.history.length).toBe(before)
    })

    it("keeps keyboard focus on the toggle through Show and Hide, and announces the new line in place", async () => {
        serve({ notShown: 1 })
        open("/species")
        const user = userEvent.setup()
        const button = within(await line()).getByRole("button", { name: "Show" })
        const text = screen.getByText("1 entry with no data not shown")
        button.focus()
        await user.keyboard("{Enter}")
        await screen.findByText("NCC")
        expect(within(await line()).getByRole("button", { name: "Hide" })).toBe(button)
        expect(button).toHaveFocus()
        expect(screen.getByText("1 entry with no data shown")).toBe(text)
        expect(text).toHaveAttribute("aria-live", "polite")
        await user.keyboard(" ")
        await waitFor(() => expect(screen.queryByText("NCC")).not.toBeInTheDocument())
        await screen.findByText("[CH3]")
        expect(within(await line()).getByRole("button", { name: "Show" })).toBe(button)
        expect(button).toHaveFocus()
    })

    it("Hide drops the switch from the URL and the next request", async () => {
        serve({ notShown: 1 })
        const urls = recordRequests(server)
        open("/species?include_without_data=true")
        const user = userEvent.setup()
        await screen.findByText("NCC")
        await user.click(within(await line()).getByRole("button", { name: "Hide" }))
        await waitFor(() => expect(screen.queryByText("NCC")).not.toBeInTheDocument())
        await screen.findByText("[CH3]")
        expect(window.location.search).not.toContain("include_without_data")
        const last = urls.filter((url) => url.pathname === SPECIES).at(-1)!
        expect(last.searchParams.has("include_without_data")).toBe(false)
        expect(await line()).toHaveTextContent("1 entry with no data not shown")
    })

    it("a link carrying the switch sends it on the first request", async () => {
        serve({ notShown: 2 })
        const urls = recordRequests(server)
        open("/species?include_without_data=true")
        await screen.findByText("NCC")
        const first = urls.find((url) => url.pathname === SPECIES)!
        expect(first.searchParams.get("include_without_data")).toBe("true")
    })

    it("keeps the switch out of storage and off the other kinds of browse", async () => {
        serve({ notShown: 2 })
        const urls = recordRequests(server)
        open("/reactions?include_without_data=true")
        await screen.findByText(/No reaction entries/)
        expect(screen.queryByRole("group", { name: "Entries with no data" })).not.toBeInTheDocument()
        expect(withoutDataSwitch(urls.filter((url) => url.pathname === REACTIONS))).toHaveLength(0)
        expect(writes.filter((write) => write.includes("without_data"))).toEqual([])
    })
})
