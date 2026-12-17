import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import "../design-system.css"
import ReactionEntryPage from "./ReactionEntryPage"
import { LocationProbe } from "../test/LocationProbe"
import { recordRequests, referenceFacts, referencePagination, referenceTierEcho, referenceWindow, withSwitch } from "../test/referenceTier"

const ENTRY_REF = "rxe_test1"
const FULL = `/api/v1/scientific/reaction-entries/${ENTRY_REF}/full`
const KINETICS = `/api/v1/scientific/reaction-entries/${ENTRY_REF}/kinetics`
const BLOCK = "Reported values (not TCKDB scientific record)"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.events.removeAllListeners()
    server.resetHandlers()
    cleanup()
})
afterAll(() => server.close())

const kinetics = (ref: string, A = 3025.44) => ({
    kinetics_ref: ref, scientific_origin: "computed", model_kind: "modified_arrhenius",
    review: { status: "not_reviewed" },
    parameters: { A, A_units: "cm3_mol_s", n: 3.11242, Ea_kj_mol: 39.9711 },
    uncertainty: {}, tunneling_model: "eckart", is_third_body: false,
    temperature_coverage: { record_min_k: 300, record_max_k: 3000 },
    evidence_completeness: { score: 1, max: 9, checklist: {} },
    provenance: {
        transition_state_entry_ref: null, ts_opt_calculation_ref: null, ts_freq_calculation_ref: null, ts_sp_calculation_ref: null,
        primary_level_of_theory: null, primary_software: null, software_release: null, workflow_tool_release: null, network_kinetics_ref: null,
    },
})

/** A reference item: approved and hard-failed on purpose, so a badge that leaks into the card shows. */
const referenceKinetics = (ref: string, reportedAs = "experimental") => ({
    ...kinetics(ref, 98765.4),
    review: { status: "approved" },
    trust: { trust_status: "hard_failed", evidence: { passed_count: 0, possible_count: 8, hard_fail_reason: "no_calculations" } },
    ...referenceFacts(reportedAs, "none"),
})

function full(records: object[]) {
    return {
        reaction_entry: { reaction_entry_ref: ENTRY_REF, deposit_position: 1, reaction_ref: "rxn_test1", equation: "O + [CH3] = C + [OH]", family: "H_Abstraction", review: { status: "not_reviewed" }, atom_maps: [] },
        review_summary: { total: 1, not_reviewed: 1, approved: 0, under_review: 0, deprecated: 0, rejected: 0 },
        species: {
            reactants: [
                { species_entry_ref: "spe_water", smiles: "O", formula: "H2O", stoichiometry: 1, participant_index: 0, review: { status: "not_reviewed" } },
                { species_entry_ref: "spe_ch3", smiles: "[CH3]", formula: "CH3", stoichiometry: 1, participant_index: 1, review: { status: "not_reviewed" } },
            ],
            products: [
                { species_entry_ref: "spe_ch4", smiles: "C", formula: "CH4", stoichiometry: 1, participant_index: 0, review: { status: "not_reviewed" } },
                { species_entry_ref: "spe_oh", smiles: "[OH]", formula: "HO", stoichiometry: 1, participant_index: 1, review: { status: "not_reviewed" } },
            ],
        },
        kinetics: records, transition_states: [], calculations: [], networks: [],
    }
}

type Options = { scientific?: object[]; notShown: number | null; references?: object[] }

function serve({ scientific = [kinetics("kin_sci_one")], notShown, references = [] }: Options) {
    server.use(
        http.get(FULL, () => HttpResponse.json(full(scientific))),
        http.get(`/api/v1/scientific/reaction-entries/${ENTRY_REF}/energy-profile`, () => HttpResponse.json({ request: {}, reaction_entry_ref: ENTRY_REF, profiles: [], unavailable: [], cited_by_kinetics: [] })),
        http.get("/api/v1/scientific/transition-state-entries/:ref", () => HttpResponse.json({ detail: "not found" }, { status: 404 })),
        http.get(KINETICS, ({ request }) => {
            const url = new URL(request.url)
            const body: Record<string, unknown> = {
                records: scientific,
                pagination: { offset: 0, limit: 200, returned: scientific.length, total: scientific.length },
                ...(notShown === null ? {} : { request: { reference_tier: referenceTierEcho(notShown) } }),
            }
            if (url.searchParams.get("include_reference") === "true") {
                const { offset, limit } = referenceWindow(url)
                const slice = references.slice(offset, offset + limit)
                body.reference_records = slice
                body.reference_pagination = referencePagination(offset, limit, slice.length, references.length)
            }
            return HttpResponse.json(body)
        }),
    )
}

function page(path = `/reaction-entries/${ENTRY_REF}`) {
    return render(
        <MemoryRouter initialEntries={[path]}>
            <Routes>
                <Route path="/reaction-entries/:entryRef" element={<><ReactionEntryPage /><LocationProbe /></>} />
            </Routes>
        </MemoryRouter>,
    )
}

const countGroup = () => screen.findByRole("group", { name: "Reference kinetics records" })
const numbersSection = () => screen.findByRole("region", { name: "Numbers for this entry" })
const referenceBlock = () => screen.findByRole("region", { name: BLOCK })

describe("ReactionEntryPage reference kinetics", () => {
    it("reads the count from the kinetics list request the page already makes, with no extra eager request", async () => {
        serve({ notShown: 3, references: [referenceKinetics("kin_ref_a")] })
        const urls = recordRequests(server)
        page()
        const group = await countGroup()
        expect(within(group).getByText("3 reference records not shown")).toBeVisible()
        expect(within(group).getByRole("button", { name: "Show" })).toHaveAttribute("aria-expanded", "false")
        expect(withSwitch(urls)).toHaveLength(0)
        expect(urls.filter((url) => url.pathname === KINETICS)).toHaveLength(1)
    })

    it("renders no count line when not_shown is 0 or the echo is absent", async () => {
        serve({ notShown: 0 })
        const first = page()
        await numbersSection()
        expect(screen.queryByText(/reference record/)).not.toBeInTheDocument()
        first.unmount()
        serve({ notShown: null })
        page()
        await numbersSection()
        expect(screen.queryByText(/reference record/)).not.toBeInTheDocument()
    })

    it("a reference-only entry keeps the empty-kinetics sentence and still offers the count line", async () => {
        serve({ scientific: [], notShown: 2, references: [referenceKinetics("kin_ref_a"), referenceKinetics("kin_ref_b")] })
        page()
        const section = await numbersSection()
        expect(within(section).getByText("No rate coefficient has been deposited for this reaction entry.")).toBeVisible()
        expect(within(await countGroup()).getByText("2 reference records not shown")).toBeVisible()
    })

    it("Show requests /reaction-entries/{ref}/kinetics with include_reference=true exactly once", async () => {
        serve({ notShown: 2, references: [referenceKinetics("kin_ref_a", "experimental"), referenceKinetics("kin_ref_b", "estimated")] })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findByRole("heading", { name: "Reported kinetics value 1" })
        const switched = withSwitch(urls)
        expect(switched).toHaveLength(1)
        expect(switched[0].pathname).toBe(KINETICS)
        expect(switched[0].searchParams.get("reference_offset")).toBe("0")
        expect(switched[0].searchParams.get("reference_limit")).not.toBeNull()
        expect(switched[0].searchParams.getAll("include")).toEqual([])
        expect(within(block).getAllByRole("article")).toHaveLength(2)
        expect(within(block).getByText("Reported as experimental")).toBeVisible()
        expect(within(block).getByText("Reported as estimated")).toBeVisible()
        expect(screen.getByTestId("location-search")).toHaveTextContent("reference=kinetics")
        await user.click(within(await countGroup()).getByRole("button", { name: "Hide" }))
        expect(screen.queryByRole("region", { name: BLOCK })).not.toBeInTheDocument()
        expect(withSwitch(urls)).toHaveLength(1)
    })

    it("marks a barrierless reference record in its heading and not an ordinary one", async () => {
        const barrierless = { ...referenceKinetics("kin_ref_a"), barrierless: { method: "phase_space_theory", potential_basis: "inherited", path_points: [], files: [] } }
        serve({ notShown: 2, references: [barrierless, referenceKinetics("kin_ref_b")] })
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        const first = await within(block).findByRole("heading", { name: /Reported kinetics value 1/ })
        expect(first).toHaveTextContent("Barrierless")
        expect(within(block).getByRole("heading", { name: "Reported kinetics value 2" })).not.toHaveTextContent("Barrierless")
        expect(within(block).getByText(/Barrierless: phase space theory/)).toBeVisible()
    })

    it("never lists a reference record among the record cards, the Arrhenius chart or the Compare link", async () => {
        serve({ notShown: 2, references: [referenceKinetics("kin_ref_a"), referenceKinetics("kin_ref_b")] })
        const { container } = page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findAllByRole("article")
        const list = container.querySelector(".kinetics-record-list") as HTMLElement
        expect(list.querySelectorAll(":scope > .card")).toHaveLength(1)
        expect(list.textContent).not.toContain("kin_ref_a")
        const section = await numbersSection()
        const outsideBlock = (section.textContent ?? "").replace(block.textContent ?? "", "")
        expect(outsideBlock).not.toContain("kin_ref_a")
        expect(outsideBlock).not.toContain("kin_ref_b")
        expect(outsideBlock).not.toContain("98765")
        expect(block.textContent).not.toContain("kin_sci_one")
        // One scientific record is not enough to compare, and two reference records must not make it enough.
        expect(screen.queryByRole("link", { name: "Compare these values" })).not.toBeInTheDocument()
        expect(block.textContent).not.toMatch(/approved|hard fail|not reviewed|trust|reproducib/i)
    })

    it("makes no claim about a reference record's single-point calculation", async () => {
        const base = referenceKinetics("kin_ref_a")
        const record = { ...base, provenance: { ...base.provenance, ts_sp_calculation_ref: "calc_sp_elsewhere" } }
        serve({ notShown: 1, references: [record] })
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findByRole("heading", { name: "Reported kinetics value 1" })
        expect(block.textContent).not.toContain("transition-state graph itself lists")
    })

    it("says '2 reference records' while the block is open, and 'not shown' only while it is closed", async () => {
        serve({ notShown: 2, references: [referenceKinetics("kin_ref_a"), referenceKinetics("kin_ref_b")] })
        page()
        const user = userEvent.setup()
        const group = await countGroup()
        await user.click(within(group).getByRole("button", { name: "Show" }))
        await referenceBlock()
        expect(within(group).getByText("2 reference records")).toBeVisible()
        expect(within(group).queryByText(/not shown/)).not.toBeInTheDocument()
        await user.click(within(group).getByRole("button", { name: "Hide" }))
        expect(within(group).getByText("2 reference records not shown")).toBeVisible()
    })

    it("pages the reference block on its own parameters", async () => {
        const references = Array.from({ length: 55 }, (_, index) => referenceKinetics(`kin_ref_${String(index).padStart(2, "0")}`))
        serve({ notShown: 55, references })
        const urls = recordRequests(server)
        page()
        const user = userEvent.setup()
        await user.click(within(await countGroup()).getByRole("button", { name: "Show" }))
        const block = await referenceBlock()
        await within(block).findAllByRole("article")
        const before = urls.length
        await user.click(within(within(block).getByRole("group", { name: "Reported values paging" })).getByRole("button", { name: "Next" }))
        await within(block).findByRole("heading", { name: "Reported kinetics value 51" })
        const next = urls.slice(before)
        expect(next).toHaveLength(1)
        expect(next[0].searchParams.get("reference_offset")).toBe("50")
    })
})
