import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import App from "../App"
import { resetAllRequestCaches } from "../api/requestCache"
import { arrheniusTermK } from "../domain/kineticsTable"
import { evaluated } from "../domain/quantityFormat"
import { seriesColor } from "../domain/thermoCpChartLayout"
import { expectNoAxeViolations } from "../test/axe"
import { rankingWords, textOf } from "../test/rankingWords"
import { expectDepositorTextOnlyInNotes, expectNoDepositorText, expectPlanted, plantSentinels } from "../test/depositorSentinel"
import { titleHasKind } from "../test/routeTitleKinds"

const reactionRef = "rxn_abcdefghijklmnopqrstuvwxyz"
const lotA = { method: "wb97xd", basis: "def2tzvp", display: "wb97xd/def2tzvp", level_of_theory_ref: "lot_a" }
const lotB = { method: "ccsdt", basis: "ccpvtz", display: "ccsdt/ccpvtz", level_of_theory_ref: "lot_b" }
const gaussian = { software_release_ref: "srel_g", software: "Gaussian", version: "16" }
const orca = { software_release_ref: "srel_o", software: "Orca", version: "6.0" }
const summary = { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }
const sortEcho = { sort: { keys: [{ key: "review_rank", direction: "asc", meaning: "review status" }, { key: "created_at", direction: "desc", meaning: "newest deposited" }] } }
const server = setupServer(http.get("/api/v1/auth/me", () => new HttpResponse(null, { status: 401 })))

type Spec = { ref: string; level: (typeof lotA & Record<string, unknown>) | null; software: typeof gaussian | null; A: number; n: number; Ea: number; range: [number, number]; tunnelling: string; review?: string; units?: string; spRef?: string }

function kinetics(spec: Spec) {
    return {
        kinetics_ref: spec.ref, scientific_origin: "computed", model_kind: "modified_arrhenius", direction: "forward", reversible: null, review: { status: spec.review ?? "not_reviewed" },
        rate_orientation: { consumes: [{ species_entry_ref: "spe_a", stoichiometry: 1 }, { species_entry_ref: "spe_b", stoichiometry: 1 }], produces: [{ species_entry_ref: "spe_c", stoichiometry: 1 }, { species_entry_ref: "spe_d", stoichiometry: 1 }], basis: "entry_as_written", reaction_entry_ref: "rxe_one" },
        parameters: { A: spec.A, A_units: spec.units ?? "cm3_mol_s", n: spec.n, Ea_kj_mol: spec.Ea },
        tunneling_model: spec.tunnelling, is_third_body: false, uncertainty: {},
        temperature_coverage: { record_min_k: spec.range[0], record_max_k: spec.range[1] },
        evidence_completeness: { score: 3, max: 9, checklist: {} },
        levels: { geometry: spec.level, frequency: spec.level, energy: spec.level, energy_source: "sp" },
        provenance: { primary_software: spec.software, ts_sp_calculation_ref: spec.spRef ?? null, literature: { title: "typed by the depositor" } },
        note: "typed by the depositor",
    }
}

const named = { ...lotA, method_name: "ωB97X-D", basis_name: "def2-TZVP" }

const K1: Spec = { ref: "kin_one", level: lotA, software: gaussian, A: 1e10, n: 1.5, Ea: 40, range: [300, 2000], tunnelling: "wigner", review: "approved" }
const K2: Spec = { ref: "kin_two", level: lotA, software: gaussian, A: 2e10, n: 1.4, Ea: 42.5, range: [300, 1000], tunnelling: "eckart" }
const K3: Spec = { ref: "kin_three", level: lotB, software: orca, A: 3e9, n: 0, Ea: 35, range: [500, 3000], tunnelling: "eckart" }
const K4: Spec = { ref: "kin_four", level: null, software: null, A: 5e9, n: 0.5, Ea: 20, range: [300, 3000], tunnelling: "none" }

const ENTRY_OF: Record<string, string> = { kin_one: "rxe_one", kin_two: "rxe_one", kin_three: "rxe_two", kin_four: "rxe_two" }

const POSITION_OF: Record<string, number> = { rxe_one: 1, rxe_two: 2 }

const participant = (ref: string, smiles: string, formula: string, index: number) => ({ species_entry_ref: ref, species_ref: ref.replace("spe_", "spc_"), smiles, formula, stoichiometry: 1, participant_index: index })
const rateSide = (...refs: string[]) => refs.map((ref) => ({ species_entry_ref: ref, stoichiometry: 1 }))
/** The rate of the opposite direction: it consumes what `kinetics` produces. */
const opposite = (spec: Spec) => ({ ...kinetics(spec), rate_orientation: { consumes: rateSide("spe_c", "spe_d"), produces: rateSide("spe_a", "spe_b"), basis: "entry_reversed", reaction_entry_ref: "rxe_one" }, direction: "reverse" })
const directionless = (spec: Spec) => ({ ...kinetics(spec), rate_orientation: { consumes: null, produces: null, basis: "not_recorded", reaction_entry_ref: "rxe_one" }, direction: null })
const overview = () => ({
    review_summary: summary,
    records: [{
        reaction_ref: reactionRef, reaction_entry_ref: "rxe_one", deposit_position: 1, equation: "CH4 + OH = CH3 + H2O", family: null, review: { status: "not_reviewed" },
        reactants: [participant("spe_a", "C", "CH4", 0), participant("spe_b", "[OH]", "HO", 1)],
        products: [participant("spe_c", "[CH3]", "CH3", 0), participant("spe_d", "O", "H2O", 1)],
        availability: { has_kinetics: true, has_transition_state: true, kinetics_count: 4 },
    }],
    pagination: { offset: 0, limit: 50, returned: 1, total: 1 },
})

function profile(level: typeof lotA, program: string, tse: string, version = program === "Gaussian" ? "16" : "6.0") {
    const point = (calc: string, hartree: number) => ({ calculation_ref: calc, energy_type: "single_point", electronic_energy_hartree: hartree, software: { program, version }, review_status: "not_reviewed", convergence_unrecorded: false })
    return {
        transition_state_entry_ref: tse, transition_state_entry_review_status: "not_reviewed", level_of_theory: level, program, energy_types: ["single_point"], versions: [version],
        energy_kind: "electronic", definition: "Each molecule's energy at this level from this program.",
        reactants: [{ species_entry_ref: "spe_a", count: 1, ...point("calc_ra", -40.1) }],
        transition_state: { transition_state_entry_ref: tse, ...point("calc_ts", -40.0) },
        products: [{ species_entry_ref: "spe_c", count: 1, ...point("calc_pc", -40.2) }],
        energy_hartree: { reactants: -40.1, transition_state: -40.0, products: -40.2 },
        relative_kj_mol: { reactants: 0, transition_state: 262.5, products: -262.5 },
    }
}

const profileRead = (ref: string, profiles: object[]) => ({ request: { hidden_by_default: null, hidden_by_default_by_scope: {} }, reaction_entry_ref: ref, profiles, unavailable: [], cited_by_kinetics: [] })

type Options = { records?: object[]; overviewPayload?: object; profiles?: Record<string, object[]>; entryOf?: Record<string, string>; positionOf?: Record<string, number>; onProfile?: (ref: string) => void; notices?: Record<string, string> }

function handlers(options: Options = {}) {
    const records = options.records ?? [K1, K2, K3, K4].map(kinetics)
    const rows = records.map((record) => {
        const entry = (options.entryOf ?? ENTRY_OF)[(record as { kinetics_ref: string }).kinetics_ref]
        return { reaction: { reaction_ref: reactionRef, reaction_entry_ref: entry, deposit_position: (options.positionOf ?? POSITION_OF)[entry] ?? 1 }, kinetics: record }
    })
    const profiles = options.profiles ?? { rxe_one: [profile(lotA, "Gaussian", "tse_one"), profile(lotB, "Orca", "tse_one"), profile(lotB, "Gaussian", "tse_one"), profile(lotA, "Orca", "tse_one"), profile(lotA, "Gaussian", "tse_one", "09")], rxe_two: [profile(lotB, "Orca", "tse_two")] }
    return [
        http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json(options.overviewPayload ?? overview())),
        http.get("/api/v1/scientific/kinetics/search", ({ request }) => {
            const url = new URL(request.url)
            expect(url.searchParams.get("reaction_ref")).toBe(reactionRef)
            const offset = Number(url.searchParams.get("offset") ?? 0)
            const limit = Number(url.searchParams.get("limit") ?? 50)
            const slice = rows.slice(offset, offset + limit)
            return HttpResponse.json({ review_summary: summary, records: slice, pagination: { offset, limit, returned: slice.length, total: rows.length }, request: sortEcho, ...(options.notices ? { license_notices: options.notices } : {}) })
        }),
        http.get("/api/v1/scientific/reaction-entries/:ref/energy-profile", ({ params }) => { options.onProfile?.(String(params.ref)); return HttpResponse.json(profileRead(String(params.ref), profiles[String(params.ref)] ?? [])) }),
    ]
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup(); resetAllRequestCaches(); window.history.replaceState({}, "", "/") })
afterAll(() => server.close())

async function open(options: Options = {}, path = `/reactions/${reactionRef}/compare`) {
    server.use(...handlers(options))
    window.history.replaceState({}, "", path)
    render(<App />)
}

const table = () => screen.findByRole("region", { name: "Rate records compared" })
/** The record cells of a row, without its quantity cell. */
const rowCells = (grid: HTMLElement, label: RegExp) => within(within(grid).getByRole("row", { name: label })).getAllByRole("cell")
const records = (...specs: Spec[]) => specs.map(kinetics)
const picker = () => screen.findAllByRole("checkbox", { name: /^Select Record/ })
const search = () => window.location.search
const BANNED = /\b(best|lowest|highest|newest|preferred|recommended)\b/i

describe("reaction compare page", () => {
    it("titles the tab, heads the page and states what it does not do", async () => {
        await open()
        await table()
        expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1)
        expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/Compare rate coefficients for/)
        await waitFor(() => expect(document.title).toBe("C + [OH] → [CH3] + O · Compare · TCKDB"))
        expect(titleHasKind(document.title, "/reactions/:ref/compare")).toBe(true)
        expect(screen.getByText(/Side by side, not ranked/)).toBeInTheDocument()
        expect(screen.getByText(/Nothing is filled in from another record/)).toBeInTheDocument()
        expect(within(screen.getByRole("navigation", { name: "Breadcrumb" })).getByRole("link", { name: "Reactions" })).toBeInTheDocument()
    })

    it("offers a checkbox on every rate record, at most twelve", async () => {
        await open()
        await table()
        expect(await picker()).toHaveLength(4)
        const many = Array.from({ length: 14 }, (_unused, index) => ({ ...K1, ref: `kin_m${index}`, A: 1e10 + index }))
        cleanup(); resetAllRequestCaches(); server.resetHandlers()
        await open({ records: records(...many), entryOf: Object.fromEntries(many.map((spec) => [spec.ref, "rxe_one"])) })
        const boxes = await picker()
        expect(boxes).toHaveLength(14)
        const user = userEvent.setup()
        for (const box of boxes.slice(0, 12)) if (!(box as HTMLInputElement).checked) await user.click(box)
        await waitFor(() => expect(boxes.filter((box) => (box as HTMLInputElement).checked)).toHaveLength(12))
        expect(boxes.slice(12).every((box) => (box as HTMLInputElement).disabled)).toBe(true)
    })

    it("letters the selected records in the strip, the table headers and the chart legend, in the order picked", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_three,kin_one`)
        const grid = await table()
        const strip = screen.getByRole("list", { name: "Records being compared" })
        expect(within(strip).getAllByRole("listitem").map((item) => item.textContent?.slice(0, 1))).toEqual(["A", "B"])
        const heads = within(grid).getAllByRole("columnheader").slice(1)
        expect(heads[0].textContent).toMatch(/^A/)
        expect(heads[1].textContent).toMatch(/^B/)
        expect(search()).toContain("ids=kin_three,kin_one")
        expect(search()).not.toContain("kind")
    })

    it("compares nothing against a reference until the reader picks one, and shows no ratio", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two`)
        const grid = await table()
        expect(screen.getByRole("radio", { name: "(none)" })).toBeChecked()
        expect(grid.textContent).not.toMatch(/Ratio to|Difference from/)
        expect(document.querySelector("[data-testid=difference-B]")).toBeNull()
        expect(search()).not.toContain("ref=")
    })

    it("forms a ratio for A and k and a difference for n and Ea against the chosen reference", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two`)
        const grid = await table()
        await userEvent.setup().click(screen.getByRole("radio", { name: "A" }))
        await waitFor(() => expect(search()).toContain("ref=kin_one"))
        const cell = (label: RegExp) => rowCells(grid, label)[1]
        expect(cell(/Pre-exponential/).textContent).toMatch(/Ratio to A:\s*×\s*2/)
        expect(cell(/Temperature exponent/).textContent).toMatch(/Difference from A:\s*−0\.1/)
        expect(cell(/Activation energy/).textContent).toMatch(/Difference from A:\s*\+2\.50/)
        const k500 = arrheniusTermK(2e10, 1.4, 42.5, 500) / arrheniusTermK(1e10, 1.5, 40, 500)
        expect(cell(/k at 500 K/).textContent).toMatch(new RegExp(`Ratio to A:\\s*×\\s*${Number(k500.toPrecision(3)).toString().replace(".", "\\.")}`))
        // The reference's own cells state no comparison.
        expect(rowCells(grid, /Pre-exponential/)[0].textContent).not.toMatch(/Ratio to/)
        // Settings are not compared.
        expect(cell(/Tunnelling model/).textContent).not.toMatch(/Ratio|Difference/)
    })

    it("converts a unit of A of the same order before forming the ratio", async () => {
        await open({ records: records(K1, { ...K1, ref: "kin_m3", units: "m3_mol_s" }), entryOf: { ...ENTRY_OF, kin_m3: "rxe_one" } }, `/reactions/${reactionRef}/compare?ids=kin_one,kin_m3&ref=kin_one`)
        const grid = await table()
        expect(rowCells(grid, /Pre-exponential/)[1].textContent).toMatch(/Ratio to A:\s*×\s*1\.00\s*×\s*10\s*6|Ratio to A:\s*×\s*1\.00 × 106/)
    })

    it("gives a record of the opposite direction no ratio, one stated reason, and no per-row text", async () => {
        await open({ records: [kinetics(K1), opposite(K2)] }, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two&ref=kin_one`)
        const grid = await table()
        const reasons = screen.getAllByText(/no ratios or differences are formed for B/)
        expect(reasons).toHaveLength(1)
        expect(reasons[0].textContent).toMatch(/rates of opposite directions/)
        expect(grid.textContent).not.toMatch(/Ratio to|Difference from|No difference/)
        expect(rowCells(grid, /Activation energy/)[1].textContent).not.toMatch(/[+−]\d/)
    })

    it("names a direction that is not stated, once, and forms no ratio for it", async () => {
        await open({ records: [kinetics(K1), directionless(K2)] }, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two&ref=kin_one`)
        const grid = await table()
        expect(screen.getAllByText(/no ratios or differences are formed for B/)).toHaveLength(1)
        expect(screen.getByText(/no ratios or differences are formed for B/).textContent).toMatch(/the direction must be stated in both records/)
        expect(grid.textContent).not.toMatch(/Ratio to|Difference from/)
    })

    it("names a pressure-dependent record in the chart legend and does not draw it", async () => {
        const plog = { ...kinetics(K2), model_kind: "plog", parameters: {}, plog_entries: [{ pressure_bar: 1, A: 1, n: 0, Ea_kj_mol: 0 }] }
        await open({ records: [kinetics(K1), plog] }, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two`)
        const grid = await table()
        const chart = await screen.findByRole("region", { name: /Rate coefficient curves/i })
        // Named in the legend row, beside the drawn record's chip, in one wording.
        expect(within(chart).getByLabelText("Kinetics record series").textContent).toMatch(/B\s*not drawn: needs a pressure; this page sets none/)
        expect(chart.textContent?.match(/not drawn/g)).toHaveLength(1)
        expect(chart.querySelector("[data-testid=arrhenius-line-kin_two]")).toBeNull()
        expect(chart.querySelector("[data-testid=arrhenius-line-kin_one]")).not.toBeNull()
        // Its parameter cells say they are per pressure; the table adds no unit sentence for it.
        expect(screen.queryByText(/are formed for B/)).not.toBeInTheDocument()
        expect(grid.textContent).toContain("Per pressure, see the record")
    })

    it("says once why a pressure-dependent reference forms nothing, in the table and under the chart, and draws no ratio panel", async () => {
        const plog = { ...kinetics(K2), model_kind: "plog", parameters: {}, plog_entries: [{ pressure_bar: 1, A: 1, n: 0, Ea_kj_mol: 0 }] }
        await open({ records: [kinetics(K1), plog] }, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two&ref=kin_two`)
        const grid = await table()
        const sentence = "B, the reference, is not drawn (needs a pressure; this page sets none), so no ratios or differences are formed against it."
        expect(screen.getByTestId("reference-not-formed")).toHaveTextContent(sentence)
        expect(screen.getByTestId("arrhenius-reference-not-drawn")).toHaveTextContent(sentence)
        expect(grid.textContent).not.toMatch(/Ratio to|Difference from/)
        expect(screen.queryByRole("heading", { name: /k ratio/ })).not.toBeInTheDocument()
        // With the drawn record as the reference the sentence is gone.
        await userEvent.setup().click(screen.getByRole("radio", { name: "A" }))
        await waitFor(() => expect(screen.queryByTestId("reference-not-formed")).not.toBeInTheDocument())
        expect(screen.queryByTestId("arrhenius-reference-not-drawn")).not.toBeInTheDocument()
    })

    it("shows the letter a picked record gets in the picker, and in the name of its checkbox", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_three,kin_one`)
        await table()
        const boxes = await picker()
        const named = boxes.map((box) => box.getAttribute("aria-label"))
        expect(named.filter((name) => /compared as/.test(name ?? ""))).toHaveLength(2)
        expect(named.find((name) => /compared as A/.test(name ?? ""))).toMatch(/^Select Record 3 /)
        expect(named.find((name) => /compared as B/.test(name ?? ""))).toMatch(/^Select Record 1 /)
        const picked = within(boxes[0].closest("table") as HTMLElement)
        expect(picked.getAllByText("A").length).toBeGreaterThan(0)
        // Taking a record out of the comparison takes the letter from its row.
        await userEvent.setup().click(boxes.find((box) => /compared as A/.test(box.getAttribute("aria-label") ?? "")) as HTMLElement)
        await waitFor(() => expect(screen.getAllByRole("checkbox", { name: /compared as/ })).toHaveLength(1))
    })

    it("leaves out the settings no selected record states, and keeps the numbers", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two`)
        const grid = await table()
        for (const label of [/Pressure context/, /^Pressure/, /Reaction-path degeneracy/, /Degeneracy and the reported k/, /Reversible/]) {
            expect(within(grid).queryByRole("row", { name: label }), String(label)).toBeNull()
        }
        expect(within(grid).getByRole("row", { name: /Temperature exponent n/ })).toBeInTheDocument()
        expect(within(grid).getByRole("row", { name: /Activation energy Ea/ })).toBeInTheDocument()
    })

    it("draws exactly the selected records, in the letters' colours", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two,kin_three`)
        await table()
        const chart = await screen.findByRole("region", { name: /Rate coefficient curves/i })
        await waitFor(() => expect(chart.querySelectorAll("[data-testid^=arrhenius-line-]")).toHaveLength(3))
        const lines = Array.from(chart.querySelectorAll("[data-testid^=arrhenius-line-]"))
        expect(lines.map((line) => line.getAttribute("data-testid"))).toEqual(["arrhenius-line-kin_one", "arrhenius-line-kin_two", "arrhenius-line-kin_three"])
        expect(lines.map((line) => line.getAttribute("stroke"))).toEqual([0, 1, 2].map((index) => seriesColor(index)))
        expect(chart.querySelector("[data-testid=arrhenius-line-kin_four]")).toBeNull()
    })

    it("draws a ratio panel only with a reference, as the log of k over the reference's k", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two`)
        await table()
        const chart = await screen.findByRole("region", { name: /Rate coefficient curves/i })
        expect(chart.querySelector("[data-testid=difference-B]")).toBeNull()
        await userEvent.setup().click(screen.getByRole("radio", { name: "A" }))
        await waitFor(() => expect(chart.querySelector("[data-testid=difference-B]")).not.toBeNull())
        const points = (chart.querySelector("[data-testid=difference-B] polyline")?.getAttribute("data-points") ?? "").split(" ").map((pair) => pair.split(":").map(Number))
        expect(points.length).toBeGreaterThan(10)
        const [x, y] = points[0]
        // The overlap of the two ranges is 300 to 1000 K, and the panel's x is the temperature.
        expect(x).toBe(300)
        const t = x
        expect(y).toBeCloseTo(Math.log10(arrheniusTermK(2e10, 1.4, 42.5, t) / arrheniusTermK(1e10, 1.5, 40, t)), 6)
    })

    it("shows the k rows exactly where the chart draws its marks", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two`)
        const grid = await table()
        const chart = await screen.findByRole("region", { name: /Rate coefficient curves/i })
        for (const [index, ref] of ["kin_one", "kin_two"].entries()) {
            for (const kelvin of [300, 500, 1000]) {
                const mark = chart.querySelector(`[data-testid="arrhenius-mark-${ref}-${kelvin}"]`)
                expect(mark, `${ref} at ${kelvin}`).not.toBeNull()
                const spec = ref === "kin_one" ? K1 : K2
                expect(Number(mark?.getAttribute("data-k"))).toBeCloseTo(arrheniusTermK(spec.A, spec.n, spec.Ea, kelvin), 12)
                // The cell prints the very number the mark was drawn at, to the figures the table shows.
                const printed = evaluated(Number(mark?.getAttribute("data-k")))
                const cell = rowCells(grid, new RegExp(`k at ${kelvin}\\sK`))[index].textContent ?? ""
                expect(cell, `${ref} at ${kelvin}`).toContain(printed?.value ?? "no value")
                if (printed?.exponent) expect(cell).toContain(printed.exponent)
            }
        }
    })

    it("catalogue-spells the level in the strip, the table header and what differs, with the deposited spelling beside it", async () => {
        await open({ records: [{ ...K1, level: named }, K3].map(kinetics) }, `/reactions/${reactionRef}/compare?ids=kin_one,kin_three`)
        const grid = await table()
        const strip = screen.getByRole("list", { name: "Records being compared" })
        expect(within(strip).getAllByRole("listitem")[0]).toHaveTextContent("ωB97X-D/def2-TZVP")
        expect(within(grid).getAllByRole("columnheader")[1]).toHaveTextContent("ωB97X-D/def2-TZVP")
        const differs = await screen.findByRole("region", { name: "What differs between the selected records" })
        expect(differs).toHaveTextContent("Energy level")
        expect(differs).toHaveTextContent("ωB97X-D/def2-TZVP")
        expect(differs).toHaveTextContent("deposited as wb97xd/def2tzvp")
        // A level the catalogue has no names for keeps the spelling it was deposited under.
        expect(differs).toHaveTextContent("ccsdt/ccpvtz")
        expect(differs).toHaveTextContent("Gaussian 16")
        expect(differs).toHaveTextContent("Orca 6.0")
    })

    it("heads each energy profile with the catalogue's spelling of its level, in the page's own list of sections, and says what it was deposited as", async () => {
        await open({ records: [{ ...K1, level: named }, { ...K2, level: named }, K3].map(kinetics) }, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two,kin_three`)
        await table()
        await waitFor(() => expect(document.querySelectorAll("svg.energy-profile-svg").length).toBe(2))
        const sections = screen.getAllByRole("heading", { level: 3 }).filter((heading) => heading.id.startsWith("compare-profile-"))
        expect(sections.map((heading) => heading.textContent)).toEqual(["ωB97X-D/def2-TZVP · Gaussian 16", "ccsdt/ccpvtz · Orca 6.0"])
        expect(document.body.textContent).not.toContain("wb97xd/def2tzvp · Gaussian 16")
        expect(screen.getByText(/Deposited as/)).toHaveTextContent("Deposited as wb97xd/def2tzvp.")
        // The page's own list of sections (the contents) names the same spelling.
        await waitFor(() => expect(screen.getAllByText("ωB97X-D/def2-TZVP · Gaussian 16").length).toBeGreaterThan(1))
    })

    it("lists what differs between records and leaves matching rows out until opened", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two`)
        await table()
        const differs = await screen.findByRole("region", { name: "What differs between the selected records" })
        expect(differs).toHaveTextContent("Tunnelling model")
        expect(differs).toHaveTextContent("Fitted temperature range")
        expect(differs.textContent).not.toMatch(/No difference/)
    })

    it("keeps the energy profiles, one axis per level and program, for the selected records only", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two,kin_three`)
        await table()
        await waitFor(() => expect(document.querySelectorAll("svg.energy-profile-svg").length).toBe(2))
        const sections = screen.getAllByRole("heading", { level: 3 }).filter((heading) => heading.id.startsWith("compare-profile-"))
        expect(sections.map((heading) => heading.textContent)).toEqual(["wb97xd/def2tzvp · Gaussian 16", "ccsdt/ccpvtz · Orca 6.0"])
        expect(screen.getByText("One axis per level and program. Different levels or programs are never drawn together.")).toBeInTheDocument()
        expect(screen.queryByText(/do not state both an energy level/)).not.toBeInTheDocument()
    })

    it("round-trips ids, reference and the phone's second record through the link without a kind", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two&ref=kin_two`)
        await table()
        expect(screen.getByRole("radio", { name: "B" })).toBeChecked()
        await userEvent.setup().click(screen.getByRole("radio", { name: "(none)" }))
        await waitFor(() => expect(search()).not.toContain("ref="))
        expect(search()).toContain("ids=kin_one,kin_two")
        expect(search()).not.toMatch(/kind|ids\.|ref\./)
    })

    it("says what the link carried that no record has", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two,kin_gone`)
        await table()
        expect(await screen.findByText(/1 record from the link is not among this reaction's rate records/)).toBeInTheDocument()
        expect(search()).not.toContain("kin_gone")
    })

    it("uses no ranking word anywhere on the page, with a reference chosen and every fold open", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two,kin_three&ref=kin_one`)
        await table()
        await waitFor(() => expect(document.querySelectorAll("svg.energy-profile-svg").length).toBe(2))
        for (const details of document.querySelectorAll("details")) details.setAttribute("open", "")
        expect(rankingWords(textOf(document.body))).toEqual([])
        // The picker's order note describes the archive's order ("newest deposited first") and is not a label on a record.
        const compared = document.querySelector(".page-shell-content")?.cloneNode(true) as HTMLElement
        compared.querySelectorAll(".order-note, [id=compare-pick]").forEach((node) => node.remove())
        expect(textOf(compared)).not.toMatch(BANNED)
        expect(document.body.innerHTML).not.toMatch(/class="[^"]*\b(best|lowest|highest|newest|preferred)\b/)
    })

    it("has no accessibility violations with a reference chosen", async () => {
        await open({}, `/reactions/${reactionRef}/compare?ids=kin_one,kin_two&ref=kin_one`)
        const grid = await table()
        await waitFor(() => expect(document.querySelectorAll("svg.energy-profile-svg").length).toBeGreaterThan(0))
        expect(grid).toBeInTheDocument()
        await expectNoAxeViolations(document.querySelector(".page-shell-content") as HTMLElement)
    })

    it("shows no depositor-typed text", async () => {
        const planted = plantSentinels(records(K1, K2, K3, K4), ["note", "title"])
        expectPlanted(planted)
        await open({ records: planted.value })
        await table()
        await waitFor(() => expect(document.querySelectorAll("svg.energy-profile-svg").length).toBeGreaterThan(0))
        expectNoDepositorText()
        expectDepositorTextOnlyInNotes()
    })

    it("says so when the reaction has no rate records, and when only one", async () => {
        await open({ records: [] })
        expect(await screen.findByText("No rate records are deposited for this reaction.")).toBeInTheDocument()
        cleanup(); resetAllRequestCaches(); server.resetHandlers()
        await open({ records: records(K1) })
        expect(await screen.findByText(/Only one rate record is deposited/)).toBeInTheDocument()
    })

    it("reads at most six reaction entries' profiles and says so", async () => {
        const specs = Array.from({ length: 7 }, (_unused, index) => ({ ...K1, ref: `kin_n${index}` }))
        const entryOf = Object.fromEntries(specs.map((spec, index) => [spec.ref, `rxe_n${index}`]))
        const read: string[] = []
        await open({ records: records(...specs), entryOf, profiles: {}, onProfile: (ref) => read.push(ref) }, `/reactions/${reactionRef}/compare?ids=${specs.map((spec) => spec.ref).join(",")}`)
        await table()
        expect(await screen.findByText(/Profiles were read for the first 6 of 7 reaction entries/)).toBeInTheDocument()
        await waitFor(() => expect(read).toHaveLength(6))
        expect(new Set(read).size).toBe(6)
    })

    it("offers no compare link from the reaction page below two records", async () => {
        const one = overview()
        one.records[0].availability.kinetics_count = 1
        await open({ overviewPayload: one }, `/reactions/${reactionRef}`)
        await screen.findByRole("heading", { level: 1 })
        await screen.findByRole("heading", { name: "Reaction entries" })
        expect(screen.queryByRole("link", { name: "Compare these values" })).not.toBeInTheDocument()
    })

    it("offers the compare link from the reaction page when two records exist", async () => {
        await open({}, `/reactions/${reactionRef}`)
        expect(await screen.findByRole("link", { name: "Compare these values" })).toHaveAttribute("href", `/reactions/${reactionRef}/compare`)
    })
})

describe("reaction compare page and the reference tier", () => {
    it("never asks for reference records on any request, and makes requests", async () => {
        const urls: URL[] = []
        server.events.on("request:start", ({ request }) => { urls.push(new URL(request.url)) })
        try {
            await open()
            await table()
        } finally {
            server.events.removeAllListeners()
        }
        const scientific = urls.filter((url) => url.pathname.startsWith("/api/v1/scientific/"))
        expect(scientific.length).toBeGreaterThan(0)
        for (const url of urls) {
            expect(url.search).not.toMatch(/include_reference|reference_(offset|limit|cursor)/)
        }
    })
})

describe("reaction compare page licences", () => {
    const KEY = "orca-eula-2025-06"
    const NC = { identifier: "CC-BY-NC-4.0", notice_key: KEY, derived_from_programs: ["ORCA"] }
    const BY = { identifier: "CC-BY-4.0", notice_key: null, derived_from_programs: [] }

    it("heads each column with its own licence and shows the ORCA notice once", async () => {
        const withLicense = [K1, K2, K3].map((spec, index) => ({ ...kinetics(spec), license: index === 2 ? NC : BY }))
        await open({ records: withLicense, notices: { [KEY]: "This record contains data from the ORCA quantum chemistry program.\n\nCommercial use needs a separate licence." } })
        await table()
        const strip = screen.getByRole("list", { name: "Records being compared" })
        expect(within(strip).getAllByRole("link", { name: "CC BY 4.0" })).toHaveLength(2)
        expect(within(strip).getAllByRole("link", { name: "CC BY-NC 4.0 (non-commercial)" })).toHaveLength(1)
        expect(within(strip).getAllByRole("link", { name: "Contains ORCA data" })).toHaveLength(1)
        expect(await screen.findAllByText(/ORCA quantum chemistry program/)).toHaveLength(1)
    })
})

describe("reaction compare page: every entry hidden by default", () => {
    const hiddenOverview = (status: string) => ({
        review_summary: summary, records: [], pagination: { offset: 0, limit: 50, returned: 0, total: 0 },
        request: { hidden_by_default: { counts: { rejected: 0, deprecated: 0, [status]: 1 }, include_with: { rejected: "include_rejected=true", deprecated: "include_deprecated=true" }, counted: "reaction_entries" } },
    })

    it("opens under a banner instead of saying the reaction was not found", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", ({ request }) => (
            new URL(request.url).searchParams.get("include_deprecated") === "true" ? HttpResponse.json(overview()) : HttpResponse.json(hiddenOverview("deprecated"))
        )), ...handlers())
        window.history.replaceState({}, "", `/reactions/${reactionRef}/compare`)
        render(<App />)
        expect(await screen.findByText("Every entry of this reaction was deprecated")).toBeVisible()
        expect(screen.queryByRole("heading", { name: "Reaction not found" })).not.toBeInTheDocument()
        expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1)
    })

    it("still says not found for a reaction that does not exist", async () => {
        server.use(http.get("/api/v1/scientific/reactions/search", () => HttpResponse.json({ ...hiddenOverview("rejected"), request: {} })), ...handlers())
        window.history.replaceState({}, "", `/reactions/${reactionRef}/compare`)
        render(<App />)
        expect(await screen.findByRole("heading", { name: "Reaction not found" })).toBeVisible()
    })
})
