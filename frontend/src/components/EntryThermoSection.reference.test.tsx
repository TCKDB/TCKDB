import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { EntryThermoSection } from "./EntryThermoSection"
import { LocationProbe } from "../test/LocationProbe"
import { recordRequests, referenceFacts, referencePagination, referenceTierEcho, referenceWindow, withSwitch } from "../test/referenceTier"
import "../design-system.css"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.events.removeAllListeners()
    server.resetHandlers()
    cleanup()
})
afterAll(() => server.close())

const entryRef = "spe_test_ch3"
const ENDPOINT = `/api/v1/scientific/species-entries/${entryRef}/thermo`
const BLOCK = "Reported values (not TCKDB scientific record)"

const record = (ref: string, extra: Record<string, unknown> = {}) => ({
    thermo_ref: ref, scientific_origin: "computed", model_kind: "scalar",
    review: { status: "not_reviewed", reviewed_at: null, reviewer_kind: null },
    h298_kj_mol: 111.1, s298_j_mol_k: 222.2, ...extra,
})

/** A reference item: approved and hard-failed on purpose, so a badge that leaks into a reference card shows. */
const referenceRecord = (ref: string, reportedAs = "experimental", basis = "none") => ({
    ...record(ref, {
        scientific_origin: reportedAs === "reported" ? "estimated" : reportedAs,
        review: { status: "approved", reviewed_at: null, reviewer_kind: "human" },
        trust: { trust_status: "hard_failed", evidence: { passed_count: 0, possible_count: 8, hard_fail_reason: "no_calculations" } },
        h298_kj_mol: 99.9,
    }),
    ...referenceFacts(reportedAs, basis),
})

type Options = { notShown: number | null; references?: ReturnType<typeof referenceRecord>[]; scientific?: ReturnType<typeof record>[] }

function serve({ notShown, references = [], scientific = [record("thm_sci_one")] }: Options) {
    server.use(http.get(ENDPOINT, ({ request }) => {
        const url = new URL(request.url)
        const body: Record<string, unknown> = {
            species_entry_ref: entryRef,
            review_summary: { approved: 0, under_review: 0, not_reviewed: scientific.length, deprecated: 0, rejected: 0, total: scientific.length },
            records: scientific,
            pagination: { offset: 0, limit: 50, returned: scientific.length, total: scientific.length },
            ...(notShown === null ? {} : { request: { reference_tier: referenceTierEcho(notShown) } }),
        }
        if (url.searchParams.get("include_reference") === "true") {
            const { offset, limit } = referenceWindow(url)
            const slice = references.slice(offset, offset + limit)
            body.reference_records = slice
            body.reference_pagination = referencePagination(offset, limit, slice.length, references.length)
        }
        return HttpResponse.json(body)
    }))
}

function page(path = "/") {
    return render(
        <MemoryRouter initialEntries={[path]}>
            <EntryThermoSection entryRef={entryRef} />
            <LocationProbe />
        </MemoryRouter>,
    )
}

const countGroup = () => screen.findByRole("group", { name: "Reference thermo records" })
const scientificSection = () => screen.findByRole("region", { name: "Thermochemistry" })
const referenceBlock = () => screen.findByRole("region", { name: BLOCK })

describe("EntryThermoSection reference tier", () => {
    it("shows the count line when N > 0", async () => {
        serve({ notShown: 3, references: [referenceRecord("thm_ref_a")] })
        page()
        const group = await countGroup()
        expect(within(group).getByText("3 reference records not shown")).toBeVisible()
        expect(within(group).getByRole("button", { name: "Show" })).toHaveAttribute("aria-expanded", "false")
    })

    it("does not claim nothing was deposited when only reference records exist", async () => {
        serve({ notShown: 2, references: [referenceRecord("thm_ref_a")], scientific: [] })
        page()
        await countGroup()
        expect(screen.getByText("No TCKDB scientific thermochemistry records for this entry.")).toBeVisible()
        expect(screen.queryByText(/records are deposited/)).not.toBeInTheDocument()
    })

    it("keeps the plain empty sentence when nothing was left out", async () => {
        serve({ notShown: 0, scientific: [] })
        page()
        expect(await screen.findByText("No thermochemistry records are deposited for this entry.")).toBeVisible()
    })

    it("announces loading and loaded through one status element that is always on the page", async () => {
        serve({ notShown: 2, references: [referenceRecord("thm_ref_a")] })
        page()
        const group = await countGroup()
        const status = within(group).getByRole("status")
        expect(status).toHaveTextContent("")
        const user = userEvent.setup()
        await user.click(within(group).getByRole("button", { name: "Show" }))
        await referenceBlock()
        await waitFor(() => expect(status).toHaveTextContent("Reported values loaded."))
        await user.click(within(group).getByRole("button", { name: "Hide" }))
        expect(status).toHaveTextContent("")
    })

    it("says '2 reference records' while the block is open", async () => {
        serve({ notShown: 2, references: [referenceRecord("thm_ref_a")] })
        page()
        const group = await countGroup()
        const user = userEvent.setup()
        await user.click(within(group).getByRole("button", { name: "Show" }))
        await referenceBlock()
        expect(within(group).getByText("2 reference records")).toBeVisible()
        expect(within(group).queryByText(/not shown/)).not.toBeInTheDocument()
    })

    it("says 'record' for one", async () => {
        serve({ notShown: 1, references: [referenceRecord("thm_ref_a")] })
        page()
        expect(await screen.findByText("1 reference record not shown")).toBeVisible()
    })

    it("renders no count line when not_shown is 0", async () => {
        serve({ notShown: 0 })
        page()
        await scientificSection()
        expect(screen.queryByRole("group", { name: "Reference thermo records" })).not.toBeInTheDocument()
        expect(screen.queryByText(/reference record/)).not.toBeInTheDocument()
    })

    it("renders no count line when the response has no reference_tier", async () => {
        serve({ notShown: null })
        page()
        await scientificSection()
        expect(screen.queryByRole("group", { name: "Reference thermo records" })).not.toBeInTheDocument()
        expect(screen.queryByText(/reference record/)).not.toBeInTheDocument()
    })

    it("sends no include_reference until Show is pressed", async () => {
        serve({ notShown: 2, references: [referenceRecord("thm_ref_a"), referenceRecord("thm_ref_b")] })
        const urls = recordRequests(server)
        page()
        await countGroup()
        expect(urls.length).toBeGreaterThan(0)
        expect(withSwitch(urls)).toHaveLength(0)
        expect(screen.queryByRole("region", { name: BLOCK })).not.toBeInTheDocument()
    })

    it("Show sends exactly one request with include_reference=true and lists the reference records in the block", async () => {
        serve({ notShown: 2, references: [referenceRecord("thm_ref_a", "experimental", "none"), referenceRecord("thm_ref_b", "estimated", "partial_calculations")] })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findByRole("heading", { name: "Reported thermo value 1" })
        const switched = withSwitch(urls)
        expect(switched).toHaveLength(1)
        expect(switched[0].pathname).toBe(ENDPOINT)
        expect(switched[0].searchParams.get("reference_offset")).toBe("0")
        expect(switched[0].searchParams.get("reference_limit")).not.toBeNull()
        const includes = switched[0].searchParams.getAll("include")
        expect(includes).not.toContain("trust")
        expect(includes).not.toContain("assessments")
        expect(within(block).getAllByRole("article")).toHaveLength(2)
        expect(within(block).getByText("Reported as experimental")).toBeVisible()
        expect(within(block).getByText("Reported as estimated")).toBeVisible()
        expect(within(block).getByText("no calculations cited")).toBeVisible()
        expect(within(block).getByText("some calculations cited")).toBeVisible()
        expect(within(block).getAllByText("Reference")).toHaveLength(2)
        expect(within(block).getByText(/deposited without a complete set of calculations/)).toBeVisible()
        expect(within(await countGroup()).getByRole("button", { name: "Hide" })).toHaveAttribute("aria-expanded", "true")
    })

    it("never lists a reference record among the scientific records", async () => {
        serve({ notShown: 2, references: [referenceRecord("thm_ref_a"), referenceRecord("thm_ref_b")] })
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findAllByRole("article")
        const scientific = await scientificSection()
        expect(within(scientific).getAllByRole("article")).toHaveLength(1)
        expect(scientific.textContent).not.toContain("thm_ref_a")
        expect(scientific.textContent).not.toContain("99.9")
        expect(scientific).not.toContainElement(block)
        expect(within(scientific).getByRole("heading", { name: /thermo record/i })).toBeVisible()
        expect(within(scientific).queryByRole("heading", { name: /Reported thermo value/ })).not.toBeInTheDocument()
        expect(block.textContent).not.toContain("thm_sci_one")
        // The reference block follows the scientific section in the document.
        expect(scientific.compareDocumentPosition(block) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    })

    it("Hide collapses the block without a request, and Show again reuses the loaded page", async () => {
        serve({ notShown: 1, references: [referenceRecord("thm_ref_a")] })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        await referenceBlock()
        expect(withSwitch(urls)).toHaveLength(1)
        const total = urls.length
        await user.click(within(await countGroup()).getByRole("button", { name: "Hide" }))
        expect(screen.queryByRole("region", { name: BLOCK })).not.toBeInTheDocument()
        expect(within(await countGroup()).getByRole("button", { name: "Show" })).toHaveAttribute("aria-expanded", "false")
        expect(urls).toHaveLength(total)
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        await referenceBlock()
        expect(urls).toHaveLength(total)
    })

    it("keeps the toggle in the URL, and opens already expanded from it", async () => {
        serve({ notShown: 1, references: [referenceRecord("thm_ref_a")] })
        const first = page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        await referenceBlock()
        expect(screen.getByTestId("location-search")).toHaveTextContent("reference=thermo")
        first.unmount()
        page("/?reference=thermo&conformer=cg_one")
        await referenceBlock()
        expect(within(await countGroup()).getByRole("button", { name: "Hide" })).toBeVisible()
        await user.click(within(await countGroup()).getByRole("button", { name: "Hide" }))
        expect(screen.getByTestId("location-search")).toHaveTextContent("conformer=cg_one")
        expect(screen.getByTestId("location-search")).not.toHaveTextContent("reference=thermo")
    })

    it("shows no review status, hard-fail or trust badge on a reference card", async () => {
        serve({ notShown: 1, references: [referenceRecord("thm_ref_a")] })
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findByRole("article")
        expect(block.textContent).not.toMatch(/approved/i)
        expect(block.textContent).not.toMatch(/hard fail/i)
        expect(block.textContent).not.toMatch(/not reviewed|under review/i)
        expect(block.textContent).not.toMatch(/trust|reproducib/i)
    })

    it("pages the reference block on its own parameters and leaves the scientific list alone", async () => {
        const references = Array.from({ length: 60 }, (_, index) => referenceRecord(`thm_ref_${String(index).padStart(2, "0")}`))
        serve({ notShown: 60, references })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findAllByRole("article")
        expect(within(block).getAllByRole("article")).toHaveLength(50)
        const pager = within(block).getByRole("group", { name: "Reported values paging" })
        expect(pager).toHaveTextContent("Showing 1–50 of 60")
        const scientificBefore = (await scientificSection()).innerHTML
        const before = urls.length
        await user.click(within(pager).getByRole("button", { name: "Next" }))
        await waitFor(() => expect(within(block).getAllByRole("article")).toHaveLength(10))
        const next = urls.slice(before)
        expect(next).toHaveLength(1)
        expect(next[0].searchParams.get("reference_offset")).toBe("50")
        expect(next[0].searchParams.get("include_reference")).toBe("true")
        // The scientific records are not asked for again beyond the one row the response requires.
        expect(next[0].searchParams.get("offset")).toBe("0")
        expect(next[0].searchParams.get("limit")).toBe("1")
        expect((await scientificSection()).innerHTML).toBe(scientificBefore)
    })
})
