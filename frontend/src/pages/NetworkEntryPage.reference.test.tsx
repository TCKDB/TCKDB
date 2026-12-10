import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import "../design-system.css"
import NetworkEntryPage from "./NetworkEntryPage"
import { LocationProbe } from "../test/LocationProbe"
import { recordRequests, referenceFacts, referencePagination, referenceTierEcho, referenceWindow, withSwitch } from "../test/referenceTier"

const NETWORK_REF = "net_test1"
const SOLVES = "/api/v1/scientific/network-solves/search"
const FITS = "/api/v1/scientific/network-kinetics/search"
const SOLVES_BLOCK = "Reported solves (not TCKDB scientific record)"
const FITS_BLOCK = "Reported fits (not TCKDB scientific record)"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.events.removeAllListeners()
    server.resetHandlers()
    cleanup()
})
afterAll(() => server.close())

const state = (hash: string, ref: string, smiles: string) => ({
    composition_hash: hash, kind: "well", label: null, participant_count: 1,
    composition: {
        participants: [{ species_entry_ref: ref, species_ref: `sp_${ref}`, canonical_smiles: smiles, stoichiometry: 1 }],
        participant_count_total: 1, participants_truncated: false, state_label: smiles,
    },
})

function detail(solvesNotShown: number | null) {
    return {
        review_summary: { approved: 0, under_review: 0, not_reviewed: 1, deprecated: 0, rejected: 0, total: 1 },
        ...(solvesNotShown === null ? {} : { request: { reference_tier: referenceTierEcho(solvesNotShown) } }),
        record: {
            network: { network_ref: NETWORK_REF, name: "hydrazine", description: null, solve_temperature_min_k: 300, solve_temperature_max_k: 2000, solve_pressure_min_bar: 0.01, solve_pressure_max_bar: 100, review: { status: "not_reviewed" } },
            software_release: null, workflow_tool_release: null, literature: null,
            evidence_summary: { species_count: 1, reaction_count: 0, state_count: 1, channel_count: 0, solve_count: 1, kinetics_count: 0, source_calculation_count: 0, has_chebyshev: false, has_plog: false, has_point_kinetics: false },
            states: [state("hash_well", "spe_well", "NN")],
            channels: [],
            solves: [{ network_solve_ref: "nsolve_sci_one", kind: "computed", me_method: "modified strong collision", interpolation_model: "chebyshev", tmin_k: 300, tmax_k: 2000, pmin_bar: 0.01, pmax_bar: 100, review: { status: "not_reviewed" } }],
        },
    }
}

/** A reference solve: approved on purpose, so a review pill that leaks into the table shows. */
const referenceSolve = (ref: string, reportedAs = "reported") => ({
    network_solve: {
        network_solve_ref: ref, kind: reportedAs, me_method: "modified strong collision", interpolation_model: "chebyshev",
        tmin_k: 400, tmax_k: 1500, pmin_bar: 0.1, pmax_bar: 10, created_at: "2026-07-21T12:14:32", review: { status: "approved" },
    },
    network: { network_ref: NETWORK_REF, name: "hydrazine" },
    evidence_summary: { bath_gas_count: 0, energy_transfer_count: 0, state_energy_count: 0, source_calculation_count: 0, kinetics_count: 2, has_chebyshev: true, has_plog: false, has_point_kinetics: false },
    available_sections: {},
    ...referenceFacts(reportedAs, "none"),
})

const referenceFit = (ref: string, solveRef: string) => ({
    network_kinetics: { network_kinetics_ref: ref, model_kind: "chebyshev", tmin_k: 400, tmax_k: 1500, pmin_bar: 0.1, pmax_bar: 10, chebyshev_shape: "6x4" },
    network: { network_ref: NETWORK_REF },
    network_solve: { network_solve_ref: solveRef, kind: "reported" },
    network_channel: { channel_kind: "isomerization", source_state_composition_hash: "hash_well", sink_state_composition_hash: "hash_well" },
    evidence_summary: {}, available_sections: {},
    ...referenceFacts("reported", "none"),
})

type Options = { solvesNotShown: number | null; fitsNotShown?: number; solves?: object[]; fits?: object[] }

function serve({ solvesNotShown, fitsNotShown = 0, solves = [], fits = [] }: Options) {
    server.use(
        http.get(`/api/v1/scientific/networks/${NETWORK_REF}`, () => HttpResponse.json(detail(solvesNotShown))),
        http.get("/api/v1/scientific/network-solves/nsolve_sci_one", () => HttpResponse.json({ record: { network_solve: { network_solve_ref: "nsolve_sci_one" }, state_energies: [], channel_barriers: [] } })),
        http.get("/api/v1/scientific/species-entries/:ref/thermo", () => HttpResponse.json({ species_entry_ref: "spe_well", review_summary: { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }, records: [], pagination: { offset: 0, limit: 50, returned: 0, total: 0 } })),
        http.post(`/api/v1/scientific/networks/${NETWORK_REF}/kinetics/evaluate`, () => HttpResponse.json({ network_ref: NETWORK_REF, fits: [] })),
        http.get(SOLVES, ({ request }) => listing(request, solvesNotShown ?? 0, solves)),
        http.get(FITS, ({ request }) => listing(request, fitsNotShown, fits)),
    )
}

function listing(request: Request, notShown: number, references: object[], notices: object | null = null) {
    const url = new URL(request.url)
    const body: Record<string, unknown> = {
        review_summary: { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 },
        records: [],
        pagination: { offset: 0, limit: 1, returned: 0, total: 0 },
        request: { reference_tier: referenceTierEcho(notShown) },
        ...(notices ? { license_notices: notices } : {}),
    }
    if (url.searchParams.get("include_reference") === "true") {
        const { offset, limit } = referenceWindow(url)
        const slice = references.slice(offset, offset + limit)
        body.reference_records = slice
        body.reference_pagination = referencePagination(offset, limit, slice.length, references.length)
    }
    return HttpResponse.json(body)
}

function page(path = `/networks/${NETWORK_REF}`) {
    return render(
        <MemoryRouter initialEntries={[path]}>
            <Routes>
                <Route path="/networks/:networkRef" element={<><NetworkEntryPage /><LocationProbe /></>} />
            </Routes>
        </MemoryRouter>,
    )
}

const solvesGroup = () => screen.findByRole("group", { name: "Reference network solves" })
const fitsGroup = () => screen.findByRole("group", { name: "Reference network fits" })
const idle = () => screen.findByRole("heading", { name: "Evidence on this network" })

describe("NetworkEntryPage reference solves and fits", () => {
    it("shows the solves count line from the composed read, with no extra solves request until Show", async () => {
        serve({ solvesNotShown: 2, solves: [referenceSolve("nsolve_ref_a")] })
        const urls = recordRequests(server)
        page()
        const group = await solvesGroup()
        expect(within(group).getByText("2 reference records not shown")).toBeVisible()
        expect(within(group).getByRole("button", { name: "Show" })).toHaveAttribute("aria-expanded", "false")
        expect(urls.filter((url) => url.pathname === SOLVES)).toHaveLength(0)
    })

    it("makes no fits count request and shows no reference line when solves not_shown is 0 or absent", async () => {
        serve({ solvesNotShown: 0 })
        const urls = recordRequests(server)
        const first = page()
        await idle()
        expect(screen.queryByText(/reference record/)).not.toBeInTheDocument()
        expect(urls.filter((url) => url.pathname === FITS)).toHaveLength(0)
        first.unmount()
        serve({ solvesNotShown: null })
        page()
        await idle()
        expect(screen.queryByText(/reference record/)).not.toBeInTheDocument()
        expect(urls.filter((url) => url.pathname === FITS)).toHaveLength(0)
    })

    it("counts the reference fits with one limit=1 request that does not ask for them", async () => {
        serve({ solvesNotShown: 1, fitsNotShown: 3, solves: [referenceSolve("nsolve_ref_a")], fits: [referenceFit("nk_ref_a", "nsolve_ref_a")] })
        const urls = recordRequests(server)
        page()
        expect(within(await fitsGroup()).getByText("3 reference records not shown")).toBeVisible()
        const counted = urls.filter((url) => url.pathname === FITS)
        expect(counted).toHaveLength(1)
        expect(counted[0].searchParams.get("network_ref")).toBe(NETWORK_REF)
        expect(counted[0].searchParams.get("limit")).toBe("1")
        expect(counted[0].searchParams.get("include_reference")).toBeNull()
    })

    it("hides the fits line when no fit is counted", async () => {
        serve({ solvesNotShown: 1, fitsNotShown: 0, solves: [referenceSolve("nsolve_ref_a")] })
        page()
        await solvesGroup()
        expect(screen.queryByRole("group", { name: "Reference network fits" })).not.toBeInTheDocument()
    })

    it("Show solves requests /network-solves/search?network_ref=...&include_reference=true once and lists them apart from the scientific solve", async () => {
        serve({ solvesNotShown: 2, solves: [referenceSolve("nsolve_ref_a", "reported"), referenceSolve("nsolve_ref_b", "computed")] })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await solvesGroup()).getByRole("button", { name: "Show" }))
        const block = await screen.findByRole("region", { name: SOLVES_BLOCK })
        const table = await within(block).findByRole("table", { name: "Reported network solves" })
        expect(within(table).getAllByRole("row")).toHaveLength(3)
        expect(within(table).getByText("Reported solve 1")).toBeVisible()
        expect(within(table).getByText("Reported solve 2")).toBeVisible()
        // The ref is not a row label; it sits in a copyable refs list under the table, named by the row it belongs to.
        expect(table.textContent).not.toContain("nsolve_ref_a")
        expect(within(block).getByText("nsolve_ref_a")).toBeInTheDocument()
        expect(within(block).getByText("Reported solve 1", { selector: ".ref-item-label" })).toBeInTheDocument()
        // The sideways scroll is a labelled, focusable region, so a keyboard reader can reach the clipped columns.
        const scroller = within(block).getByRole("region", { name: "Reported network solves" })
        expect(scroller).toHaveAttribute("tabindex", "0")
        const switched = withSwitch(urls)
        expect(switched).toHaveLength(1)
        expect(switched[0].pathname).toBe(SOLVES)
        expect(switched[0].searchParams.get("network_ref")).toBe(NETWORK_REF)
        expect(switched[0].searchParams.get("reference_offset")).toBe("0")
        expect(within(table).getByText("Reported as transcribed from a publication")).toBeVisible()
        expect(within(table).getByText("Reported as computed")).toBeVisible()
        expect(block.textContent).not.toMatch(/approved|not reviewed|under review/i)
        expect(within(block).getAllByText("Reference")).toHaveLength(2)
        // The scientific solve stays where it was and the reference ones are not among the identity facts.
        expect(screen.getAllByText(/nsolve_sci_one/).length).toBeGreaterThan(0)
        expect(block.textContent).not.toContain("nsolve_sci_one")
        const identity = screen.getByRole("heading", { name: "Pressure-dependent network" }).closest("header") as HTMLElement
        expect(identity.textContent).not.toContain("nsolve_ref_a")
        expect(screen.getByTestId("location-search")).toHaveTextContent("reference=solves")
    })

    it("Show fits requests /network-kinetics/search with include_reference=true and lists the fits with the solve each belongs to", async () => {
        serve({ solvesNotShown: 1, fitsNotShown: 2, solves: [referenceSolve("nsolve_ref_a")], fits: [referenceFit("nk_ref_a", "nsolve_ref_a"), referenceFit("nk_ref_b", "nsolve_ref_a")] })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await fitsGroup()).getByRole("button", { name: "Show" }))
        const table = await screen.findByRole("table", { name: "Reported network fits" })
        expect(within(table).getAllByRole("row")).toHaveLength(3)
        expect(table).toHaveTextContent("Reported fit 1")
        expect(table).toHaveTextContent("Reported fit 2")
        expect(table).toHaveTextContent("Chebyshev")
        expect(table.textContent).not.toContain("nsolve_ref_a")
        const block = screen.getByRole("region", { name: FITS_BLOCK })
        expect(within(block).getAllByText("nsolve_ref_a")).toHaveLength(2)
        expect(within(block).getByText("Solve of reported fit 2", { selector: ".ref-item-label" })).toBeInTheDocument()
        expect(within(block).getByRole("region", { name: "Reported network fits" })).toHaveAttribute("tabindex", "0")
        const switched = withSwitch(urls).filter((url) => url.pathname === FITS)
        expect(switched).toHaveLength(1)
        expect(switched[0].searchParams.get("network_ref")).toBe(NETWORK_REF)
        expect(screen.getByTestId("location-search")).toHaveTextContent("reference=fits")
        await user.click(within(await solvesGroup()).getByRole("button", { name: "Show" }))
        expect(screen.getByTestId("location-search").textContent).toMatch(/reference=fits/)
        expect(screen.getByTestId("location-search").textContent).toMatch(/reference=solves/)
    })

    it("opens already expanded from the URL, and Hide removes only its own flag", async () => {
        serve({ solvesNotShown: 1, fitsNotShown: 1, solves: [referenceSolve("nsolve_ref_a")], fits: [referenceFit("nk_ref_a", "nsolve_ref_a")] })
        page(`/networks/${NETWORK_REF}?reference=solves&reference=fits`)
        await screen.findByRole("table", { name: "Reported network solves" })
        await screen.findByRole("table", { name: "Reported network fits" })
        const user = userEvent.setup()
        await user.click(within(await solvesGroup()).getByRole("button", { name: "Hide" }))
        expect(screen.queryByRole("table", { name: "Reported network solves" })).not.toBeInTheDocument()
        expect(screen.getByRole("table", { name: "Reported network fits" })).toBeVisible()
        expect(screen.getByTestId("location-search").textContent).toBe("?reference=fits")
    })
})

describe("NetworkEntryPage licences", () => {
    const KEY = "orca-eula-2025-06"
    const NOTICE = "This record contains data from the ORCA quantum chemistry program.\n\nCommercial use needs a separate licence."
    const BY = { identifier: "CC-BY-4.0", notice_key: null, derived_from_programs: [] }
    const NC = { identifier: "CC-BY-NC-4.0", notice_key: KEY, derived_from_programs: ["ORCA"] }

    function serveSolveLicence(license: object | null, notices: object | null) {
        server.use(http.get("/api/v1/scientific/network-solves/nsolve_sci_one", () => HttpResponse.json({
            record: { network_solve: { network_solve_ref: "nsolve_sci_one", license }, state_energies: [], channel_barriers: [] },
            license_notices: notices,
        })))
    }

    it("states the solve's licence in the identity facts and shows the ORCA notice once", async () => {
        serve({ solvesNotShown: 0 })
        serveSolveLicence(NC, { [KEY]: NOTICE })
        page()
        const identity = (await screen.findByRole("heading", { name: "Pressure-dependent network" })).closest("header") as HTMLElement
        const term = await within(identity).findByText("Licence (solve)")
        const fact = term.nextElementSibling as HTMLElement
        expect(within(fact).getByRole("link", { name: "CC BY-NC 4.0 (non-commercial)" })).toBeInTheDocument()
        expect(within(fact).getByRole("link", { name: "Contains ORCA data" })).toBeInTheDocument()
        expect(await screen.findAllByText(/ORCA quantum chemistry program/)).toHaveLength(1)
        expect(screen.getByText("ORCA notice", { selector: "summary" }).closest("details")).not.toHaveAttribute("open")
    })

    it("reads not stated when the solve carries no licence block", async () => {
        serve({ solvesNotShown: 0 })
        serveSolveLicence(null, null)
        page()
        const term = await screen.findByText("Licence (solve)")
        expect(term.nextElementSibling).toHaveTextContent("not stated")
        expect(screen.queryByText("ORCA notice")).toBeNull()
    })

    it("labels each reported solve and fit by its own licence, with one notice for the page", async () => {
        serve({
            solvesNotShown: 2, fitsNotShown: 1,
            solves: [
                { ...referenceSolve("nsolve_ref_a"), network_solve: { ...referenceSolve("nsolve_ref_a").network_solve, license: BY } },
                { ...referenceSolve("nsolve_ref_b"), network_solve: { ...referenceSolve("nsolve_ref_b").network_solve, license: NC } },
            ],
            fits: [{ ...referenceFit("nk_ref_a", "nsolve_ref_a"), network_kinetics: { ...referenceFit("nk_ref_a", "nsolve_ref_a").network_kinetics, license: NC } }],
        })
        serveSolveLicence(BY, null)
        server.use(
            http.get(SOLVES, ({ request }) => listing(request, 2, [
                { ...referenceSolve("nsolve_ref_a"), network_solve: { ...referenceSolve("nsolve_ref_a").network_solve, license: BY } },
                { ...referenceSolve("nsolve_ref_b"), network_solve: { ...referenceSolve("nsolve_ref_b").network_solve, license: NC } },
            ], { [KEY]: NOTICE })),
            http.get(FITS, ({ request }) => listing(request, 1, [
                { ...referenceFit("nk_ref_a", "nsolve_ref_a"), network_kinetics: { ...referenceFit("nk_ref_a", "nsolve_ref_a").network_kinetics, license: NC } },
            ], { [KEY]: NOTICE })),
        )
        page(`/networks/${NETWORK_REF}?reference=solves&reference=fits`)
        const solves = await screen.findByRole("table", { name: "Reported network solves" })
        expect(within(solves).getByRole("columnheader", { name: "Licence" })).toBeInTheDocument()
        expect(within(solves).getAllByRole("link", { name: "CC BY 4.0" })).toHaveLength(1)
        expect(within(solves).getAllByRole("link", { name: "CC BY-NC 4.0 (non-commercial)" })).toHaveLength(1)
        const fits = await screen.findByRole("table", { name: "Reported network fits" })
        expect(within(fits).getByRole("columnheader", { name: "Licence" })).toBeInTheDocument()
        expect(within(fits).getAllByRole("link", { name: "CC BY-NC 4.0 (non-commercial)" })).toHaveLength(1)
        // Only the two opened listings carry the notice, and both carry it: the page still shows it once.
        expect(await screen.findAllByText(/ORCA quantum chemistry program/)).toHaveLength(1)
    })
})
