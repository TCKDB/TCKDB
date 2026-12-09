import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { EntryStatmechSection } from "./EntryStatmechSection"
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
const ENDPOINT = `/api/v1/scientific/species-entries/${entryRef}/statmech`
const BLOCK = "Reported values (not TCKDB scientific record)"

const record = (ref: string, symmetry = 6, review = "not_reviewed") => ({
    statmech: {
        statmech_ref: ref, scientific_origin: "computed", statmech_treatment: "rrho", rigid_rotor_kind: "asymmetric_top",
        point_group: "D3h", external_symmetry: symmetry, is_linear: false, optical_isomers: 1,
        created_at: "2026-07-21T12:14:32.845900", review: { status: review, reviewed_at: null, reviewer_kind: null },
    },
    supersession: null,
    species: { species_ref: "spc_ch3", species_entry_ref: entryRef, species_entry_label: null, canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", charge: 0, multiplicity: 2 },
    transition_state: null, frequency_scale_factor: null,
    software_release: { software_release_ref: "srel_1", software: "Arkane", version: null },
    workflow_tool_release: null, literature: null,
    evidence_summary: { source_calculation_count: 0, has_opt_calculation: false, has_freq_calculation: false, has_sp_calculation: false, sp_from_optimization: false, has_rotor_scans: false, torsion_count: 0, has_frequency_scale_factor: false, has_conformer_context: false },
    available_sections: { has_source_calculations: false, has_torsions: false, has_electronic_levels: false, has_frequencies: false, has_conformers: false, has_review: false },
})

const referenceRecord = (ref: string, reportedAs = "experimental") => ({
    ...record(ref, 12, "approved"),
    trust: { trust_status: "hard_failed", evidence: { passed_count: 0, possible_count: 8, hard_fail_reason: "no_calculations" } },
    ...referenceFacts(reportedAs, "none"),
})

type Options = { notShown: number | null; references?: ReturnType<typeof referenceRecord>[]; scientific?: ReturnType<typeof record>[] }

function serve({ notShown, references = [], scientific = [record("sm_sci_one")] }: Options) {
    server.use(http.get(ENDPOINT, ({ request }) => {
        const url = new URL(request.url)
        const body: Record<string, unknown> = {
            review_summary: { approved: 0, under_review: 0, not_reviewed: 1, deprecated: 0, rejected: 0, total: 1 },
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

function page() {
    return render(
        <MemoryRouter>
            <EntryStatmechSection entryRef={entryRef} />
            <LocationProbe />
        </MemoryRouter>,
    )
}

const countGroup = () => screen.findByRole("group", { name: "Reference statmech records" })
const scientificSection = () => screen.findByRole("region", { name: "Statistical mechanics" })
const referenceBlock = () => screen.findByRole("region", { name: BLOCK })

describe("EntryStatmechSection reference tier", () => {
    it("shows the count line when N > 0", async () => {
        serve({ notShown: 4, references: [referenceRecord("sm_ref_a")] })
        page()
        const group = await countGroup()
        expect(within(group).getByText("4 reference records not shown")).toBeVisible()
        expect(within(group).getByRole("button", { name: "Show" })).toHaveAttribute("aria-expanded", "false")
    })

    it("places the reference block after the scientific records' own lazy sections", async () => {
        serve({ notShown: 1, references: [referenceRecord("sm_ref_a")] })
        page()
        const group = await countGroup()
        const lazy = await screen.findByText("No source calculations are recorded for any statmech record on this entry.")
        expect(lazy.compareDocumentPosition(group) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    })

    it("on an entry with only reference records, says so once instead of claiming there are no records", async () => {
        serve({ notShown: 3, scientific: [] })
        page()
        await countGroup()
        expect(screen.getByText("No TCKDB scientific statistical-mechanics records for this entry.")).toBeVisible()
        expect(screen.queryByText("No statistical-mechanics records.")).not.toBeInTheDocument()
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
        serve({ notShown: 2, references: [referenceRecord("sm_ref_a"), referenceRecord("sm_ref_b", "computed")] })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        expect(withSwitch(urls)).toHaveLength(0)
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findByRole("heading", { name: "Reported statmech value 1" })
        expect(withSwitch(urls)).toHaveLength(1)
        expect(withSwitch(urls)[0].searchParams.get("reference_offset")).toBe("0")
        const includes = withSwitch(urls)[0].searchParams.getAll("include")
        expect(includes).not.toContain("trust")
        expect(includes).not.toContain("assessments")
        expect(within(block).getAllByRole("article")).toHaveLength(2)
        expect(within(block).getByText("Reported as computed")).toBeVisible()
        const scientific = await scientificSection()
        expect(within(scientific).getAllByRole("article")).toHaveLength(1)
        expect(scientific).not.toContainElement(block)
        expect(screen.getByTestId("location-search")).toHaveTextContent("reference=statmech")
    })

    it("Hide collapses the block", async () => {
        serve({ notShown: 1, references: [referenceRecord("sm_ref_a")] })
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        await referenceBlock()
        await user.click(within(await countGroup()).getByRole("button", { name: "Hide" }))
        expect(screen.queryByRole("region", { name: BLOCK })).not.toBeInTheDocument()
    })

    it("a reference card has no review, trust or deposit-warnings control and never reads the walled detail route", async () => {
        serve({ notShown: 1, references: [referenceRecord("sm_ref_a")] })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findByRole("article")
        expect(block.textContent).not.toMatch(/approved|hard fail|not reviewed|trust|reproducib/i)
        expect(within(block).queryByRole("button", { name: /deposit warnings/i })).not.toBeInTheDocument()
        expect(urls.filter((url) => url.pathname.startsWith("/api/v1/scientific/statmech/"))).toHaveLength(0)
    })

    it("pages the reference block without moving the scientific list", async () => {
        const references = Array.from({ length: 55 }, (_, index) => referenceRecord(`sm_ref_${String(index).padStart(2, "0")}`))
        serve({ notShown: 55, references })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findAllByRole("article")
        const before = urls.length
        await user.click(within(within(block).getByRole("group", { name: "Reported values paging" })).getByRole("button", { name: "Next" }))
        await within(block).findByRole("heading", { name: "Reported statmech value 51" })
        const next = urls.slice(before)
        expect(next).toHaveLength(1)
        expect(next[0].searchParams.get("reference_offset")).toBe("50")
        expect(within(await scientificSection()).getAllByRole("article")).toHaveLength(1)
    })
})
