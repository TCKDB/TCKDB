import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { resetAllRequestCaches } from "../api/requestCache"
import { PageSectionsProvider } from "./PageSections"
import { SpeciesEntryRelationshipMap } from "./RelationshipMap"
import { EntryNetworks } from "./EntryNetworks"
import { usePageSections } from "../hooks/usePageSections"
import { DEPOSITOR_SENTINEL } from "../test/depositorSentinel"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterAll(() => server.close())
afterEach(() => {
    cleanup()
    server.resetHandlers()
    resetAllRequestCaches()
})

const NETWORKS_URL = "/api/v1/scientific/networks/search"

function networkRecord(ref: string, over: { surface_key?: string | null; status?: string; evidence?: Record<string, number> } = {}) {
    return {
        network: {
            network_ref: ref,
            name: `${DEPOSITOR_SENTINEL} name of ${ref}`,
            description: `${DEPOSITOR_SENTINEL} description of ${ref}`,
            surface_key: over.surface_key === undefined ? "H4N2.q0" : over.surface_key,
            review: { status: over.status ?? "not_reviewed" },
        },
        evidence_summary: {
            species_count: 10, reaction_count: 6, state_count: 7, channel_count: 21, solve_count: 1, kinetics_count: 42,
            ...over.evidence,
        },
    }
}

function reply(records: unknown[], total = records.length) {
    return () => HttpResponse.json({ records, pagination: { offset: 0, limit: 50, returned: records.length, total } })
}

function SectionsProbe() {
    const sections = usePageSections()
    return <p data-testid="sections">{sections.length === 0 ? "none" : sections.map((entry) => entry.id).join(",")}</p>
}

const section = () => (
    <MemoryRouter><PageSectionsProvider><EntryNetworks entryRef="spe_1" /></PageSectionsProvider></MemoryRouter>
)

describe("EntryNetworks", () => {
    it("lists each network with its ref, counts and review status, linking to the network page", async () => {
        server.use(http.get(NETWORKS_URL, reply([
            networkRecord("net_a", { evidence: { species_count: 11, reaction_count: 6, channel_count: 21, solve_count: 1 } }),
            networkRecord("net_b", { surface_key: "H3N2.q0", status: "approved", evidence: { species_count: 1, reaction_count: 1, channel_count: 1, solve_count: 2 } }),
        ])))
        render(section())
        const heading = await screen.findByRole("heading", { name: "Networks" })
        expect(heading).toHaveAttribute("id", "entry-networks")
        const items = within(screen.getByRole("list")).getAllByRole("listitem")
        expect(items).toHaveLength(2)

        const first = within(items[0])
        expect(first.getByRole("link", { name: /^Network H4N2$/ })).toHaveAttribute("href", "/networks/net_a")
        expect(first.getByText("net_a")).toBeInTheDocument()
        expect(items[0].textContent).toContain("11 species")
        expect(items[0].textContent).toContain("6 reactions")
        expect(items[0].textContent).toContain("21 channels")
        expect(items[0].textContent).toContain("1 solve")
        expect(items[0].textContent).not.toContain("1 solves")
        expect(first.getByText("not reviewed")).toBeInTheDocument()

        const second = within(items[1])
        expect(second.getByRole("link", { name: /^Network H3N2$/ })).toHaveAttribute("href", "/networks/net_b")
        expect(items[1].textContent).toContain("1 species")
        expect(items[1].textContent).toContain("1 reaction,")
        expect(items[1].textContent).toContain("2 solves")
        expect(second.getByText("approved")).toBeInTheDocument()
    })

    it("asks for the networks the entry appears in anywhere (species_entry_ref), not only as a well", async () => {
        let seen: URLSearchParams | null = null
        server.use(http.get(NETWORKS_URL, ({ request }) => {
            seen = new URL(request.url).searchParams
            return reply([networkRecord("net_a")])()
        }))
        render(section())
        await screen.findByRole("heading", { name: "Networks" })
        expect(seen!.get("species_entry_ref")).toBe("spe_1")
        expect(seen!.has("well_species_entry_ref")).toBe(false)
    })

    it("never prints the depositor's network name or description", async () => {
        server.use(http.get(NETWORKS_URL, reply([networkRecord("net_a"), networkRecord("net_b")])))
        render(section())
        await screen.findByRole("heading", { name: "Networks" })
        expect(document.body.innerHTML).not.toContain(DEPOSITOR_SENTINEL)
    })

    it("names a network without a surface key by its ref alone", async () => {
        server.use(http.get(NETWORKS_URL, reply([networkRecord("net_a", { surface_key: null }), networkRecord("net_b")])))
        render(section())
        await screen.findByRole("heading", { name: "Networks" })
        expect(screen.getByRole("link", { name: /^Network$/ })).toHaveAttribute("href", "/networks/net_a")
    })

    it("writes a charged network's charge as an ion is written", async () => {
        server.use(http.get(NETWORKS_URL, reply([
            networkRecord("net_a", { surface_key: "CHO2.q-1" }),
            networkRecord("net_b", { surface_key: "H3N2.q2" }),
            networkRecord("net_c", { surface_key: "H4N2.q1" }),
        ])))
        render(section())
        const minus = await screen.findByRole("link", { name: "Network CHO2\u2212" })
        expect(minus.querySelector("sup")?.textContent).toBe("\u2212")
        expect(screen.getByRole("link", { name: "Network H3N22+" }).querySelector("sup")?.textContent).toBe("2+")
        expect(screen.getByRole("link", { name: "Network H4N2+" }).querySelector("sup")?.textContent).toBe("+")
        expect(document.body.textContent).not.toMatch(/\.q|q-1/)
    })

    it("shows a surface key it cannot read exactly as served, with no guessed formatting", async () => {
        server.use(http.get(NETWORKS_URL, reply([networkRecord("net_a", { surface_key: "H2[2H]2N2.q0" })])))
        render(section())
        const link = await screen.findByRole("link", { name: "Network H2[2H]2N2.q0" })
        expect(link.querySelector("sub, sup")).toBeNull()
    })

    it("encodes a network ref in its link", async () => {
        server.use(http.get(NETWORKS_URL, reply([networkRecord("net a/b?c")])))
        render(section())
        const link = await screen.findByRole("link", { name: /^Network/ })
        expect(link.getAttribute("href")).toBe("/networks/net%20a%2Fb%3Fc")
    })

    it("says so when the list is shorter than the server's total", async () => {
        server.use(http.get(NETWORKS_URL, reply([networkRecord("net_a"), networkRecord("net_b")], 75)))
        render(section())
        await screen.findByRole("heading", { name: "Networks" })
        expect(screen.getByText(/2 of 75/)).toBeInTheDocument()
    })

    it("shows nothing, not even a heading, while the read is out", async () => {
        let asked = false
        server.use(http.get(NETWORKS_URL, () => { asked = true; return new Promise<Response>(() => {}) }))
        const { container } = render(section())
        await waitFor(() => expect(asked).toBe(true))
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)) })
        expect(container.querySelector("section")).toBeNull()
        expect(screen.queryByRole("heading", { name: "Networks" })).not.toBeInTheDocument()
        expect(screen.queryByText(/Loading the networks/)).not.toBeInTheDocument()
    })

    it("registers no contents-list entry until a network has been read", async () => {
        let release: () => void = () => {}
        const gate = new Promise<void>((resolve) => { release = resolve })
        server.use(http.get(NETWORKS_URL, async () => { await gate; return reply([networkRecord("net_a")])() }))
        render(<MemoryRouter><PageSectionsProvider><EntryNetworks entryRef="spe_1" /><SectionsProbe /></PageSectionsProvider></MemoryRouter>)
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)) })
        expect(screen.getByTestId("sections")).toHaveTextContent("none")
        release()
        await screen.findByRole("heading", { name: "Networks" })
        // The heading renders on the data commit; its contents-list entry registers from an effect after it.
        await waitFor(() => expect(screen.getByTestId("sections")).toHaveTextContent(/^entry-networks$/))
    })

    it("says the archive is busy, with the wait, when the read is rate-limited", async () => {
        server.use(http.get(NETWORKS_URL, () => new HttpResponse(null, { status: 429, headers: { "Retry-After": "1" } })))
        render(section())
        const alert = await screen.findByRole("alert", {}, { timeout: 4000 })
        expect(alert.textContent).toMatch(/too many requests/)
        expect(alert.textContent).toMatch(/Wait about 1 second and reload the page/)
        expect(screen.getByRole("heading", { name: "Networks" })).toBeInTheDocument()
        expect(screen.queryByRole("list")).not.toBeInTheDocument()
    })

    it("says the networks could not be loaded when the read fails", async () => {
        server.use(http.get(NETWORKS_URL, () => new HttpResponse(null, { status: 500 })))
        render(section())
        const alert = await screen.findByRole("alert")
        expect(alert.textContent).toMatch(/could not be loaded/)
        expect(screen.queryByRole("list")).not.toBeInTheDocument()
    })

    it("says the networks could not be read when the response is malformed", async () => {
        server.use(http.get(NETWORKS_URL, reply([{ network: { surface_key: "H4N2.q0" } }])))
        render(section())
        expect((await screen.findByRole("alert")).textContent).toMatch(/could not be loaded/)
    })

    it("renders nothing when the entry is in no network", async () => {
        let answered = false
        server.use(http.get(NETWORKS_URL, () => { answered = true; return reply([])() }))
        const { container } = render(section())
        await waitFor(() => expect(answered).toBe(true))
        // Let the answer reach the component; the section must still be absent afterwards.
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)) })
        expect(container.querySelector("section")).toBeNull()
        expect(screen.queryByRole("heading", { name: "Networks" })).not.toBeInTheDocument()
    })

    it("shares one request with the relationship map's networks read", async () => {
        const seen: URLSearchParams[] = []
        server.use(
            http.get(NETWORKS_URL, ({ request }) => {
                seen.push(new URL(request.url).searchParams)
                return reply([networkRecord("net_a"), networkRecord("net_b")])()
            }),
            http.get("/api/v1/scientific/species/search", () => HttpResponse.json({ records: [], pagination: { total: 0 } })),
            http.get("/api/v1/scientific/conformers/search", () => HttpResponse.json({ records: [], pagination: { total: 0 } })),
            http.get("/api/v1/scientific/species-calculations/search", () => HttpResponse.json({ records: [], pagination: { total: 0 } })),
            http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json({ records: [], pagination: { total: 0 } })),
        )
        render(
            <MemoryRouter><PageSectionsProvider>
                <SpeciesEntryRelationshipMap entryRef="spe_1" smiles="N" />
                <EntryNetworks entryRef="spe_1" />
            </PageSectionsProvider></MemoryRouter>,
        )
        await screen.findByRole("heading", { name: "Networks" })
        // The map's node for two networks points at this section.
        await waitFor(() => expect(screen.getAllByRole("link", { name: /^Networks/ }).length).toBeGreaterThan(0))
        for (const link of screen.getAllByRole("link", { name: /^Networks/ })) expect(link.getAttribute("href")).toMatch(/#entry-networks$/)
        expect(seen).toHaveLength(1)
        expect(Number(seen[0].get("limit") ?? "50")).toBeGreaterThan(1)
    })
})
