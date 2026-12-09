import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { EntryTransportSection } from "./EntryTransportSection"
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
const ENDPOINT = `/api/v1/scientific/species-entries/${entryRef}/transport`
const BLOCK = "Reported values (not TCKDB scientific record)"

const record = (ref: string, sigma = 3.8, review = "not_reviewed") => ({
    transport: {
        transport_ref: ref, scientific_origin: "computed", sigma_angstrom: sigma, epsilon_over_k_k: 250.1,
        dipole_debye: null, polarizability_angstrom3: null, rotational_relaxation: null, note: null,
        created_at: "2026-07-21T12:14:32.845900", review: { status: review, reviewed_at: null, reviewer_kind: null },
    },
    supersession: null,
    species: { species_ref: "spc_ch3", species_entry_ref: entryRef, species_entry_label: null, canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", charge: 0, multiplicity: 2 },
    software_release: null, workflow_tool_release: null, literature: null,
    evidence_summary: { source_calculation_count: 0, has_source_calculations: false, has_lj_parameters: true, has_dipole_moment: false, has_polarizability: false, has_rotational_relaxation: false, has_literature_source: false },
    available_sections: { has_source_calculations: false, has_review: false },
})

const referenceRecord = (ref: string, reportedAs = "experimental") => ({
    ...record(ref, 4.4, "approved"),
    trust: { trust_status: "hard_failed", evidence: { passed_count: 0, possible_count: 8, hard_fail_reason: "no_calculations" } },
    ...referenceFacts(reportedAs, "none"),
})

type Options = { notShown: number | null; references?: ReturnType<typeof referenceRecord>[] }

function serve({ notShown, references = [] }: Options) {
    const scientific = [record("trn_sci_one")]
    server.use(http.get(ENDPOINT, ({ request }) => {
        const url = new URL(request.url)
        const body: Record<string, unknown> = {
            review_summary: { approved: 0, under_review: 0, not_reviewed: 1, deprecated: 0, rejected: 0, total: 1 },
            records: scientific,
            pagination: { offset: 0, limit: 50, returned: 1, total: 1 },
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

function page() {
    return render(
        <MemoryRouter>
            <EntryTransportSection entryRef={entryRef} />
            <LocationProbe />
        </MemoryRouter>,
    )
}

const countGroup = () => screen.findByRole("group", { name: "Reference transport records" })
const scientificSection = () => screen.findByRole("region", { name: "Transport" })
const referenceBlock = () => screen.findByRole("region", { name: BLOCK })

describe("EntryTransportSection reference tier", () => {
    it("shows the count line when N > 0", async () => {
        serve({ notShown: 2, references: [referenceRecord("trn_ref_a")] })
        page()
        const group = await countGroup()
        expect(within(group).getByText("2 reference records not shown")).toBeVisible()
        expect(within(group).getByRole("button", { name: "Show" })).toHaveAttribute("aria-expanded", "false")
    })

    it("renders no count line when not_shown is 0 or the echo is absent", async () => {
        serve({ notShown: 0 })
        const first = page()
        await scientificSection()
        expect(screen.queryByText(/reference record/)).not.toBeInTheDocument()
        first.unmount()
        serve({ notShown: null })
        page()
        await scientificSection()
        expect(screen.queryByText(/reference record/)).not.toBeInTheDocument()
    })

    it("Show sends exactly one request with include_reference=true and lists the records in the block only", async () => {
        serve({ notShown: 2, references: [referenceRecord("trn_ref_a"), referenceRecord("trn_ref_b", "estimated")] })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        expect(withSwitch(urls)).toHaveLength(0)
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findByRole("heading", { name: "Reported transport value 1" })
        expect(withSwitch(urls)).toHaveLength(1)
        expect(withSwitch(urls)[0].searchParams.get("reference_offset")).toBe("0")
        expect(within(block).getAllByRole("article")).toHaveLength(2)
        expect(within(block).getByText("Reported as estimated")).toBeVisible()
        const scientific = await scientificSection()
        expect(within(scientific).getAllByRole("article")).toHaveLength(1)
        expect(scientific.textContent).not.toContain("4.40000")
        expect(scientific).not.toContainElement(block)
        expect(screen.getByTestId("location-search")).toHaveTextContent("reference=transport")
    })

    it("Hide collapses the block", async () => {
        serve({ notShown: 1, references: [referenceRecord("trn_ref_a")] })
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        await referenceBlock()
        await user.click(within(await countGroup()).getByRole("button", { name: "Hide" }))
        expect(screen.queryByRole("region", { name: BLOCK })).not.toBeInTheDocument()
        expect(within(await countGroup()).getByRole("button", { name: "Show" })).toHaveAttribute("aria-expanded", "false")
    })

    it("a reference card has no review, trust or deposit-warnings control and never reads the walled detail route", async () => {
        serve({ notShown: 1, references: [referenceRecord("trn_ref_a")] })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findByRole("article")
        expect(block.textContent).not.toMatch(/approved|hard fail|not reviewed|trust|reproducib/i)
        expect(within(block).queryByRole("button", { name: /deposit warnings/i })).not.toBeInTheDocument()
        expect(urls.filter((url) => url.pathname.startsWith("/api/v1/scientific/transport/"))).toHaveLength(0)
    })

    it("pages the reference block without moving the scientific list", async () => {
        const references = Array.from({ length: 55 }, (_, index) => referenceRecord(`trn_ref_${String(index).padStart(2, "0")}`))
        serve({ notShown: 55, references })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findAllByRole("article")
        const before = urls.length
        await user.click(within(within(block).getByRole("group", { name: "Reported values paging" })).getByRole("button", { name: "Next" }))
        await within(block).findByRole("heading", { name: "Reported transport value 51" })
        const next = urls.slice(before)
        expect(next).toHaveLength(1)
        expect(next[0].searchParams.get("reference_offset")).toBe("50")
        expect(within(await scientificSection()).getAllByRole("article")).toHaveLength(1)
    })
})
