import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import "../design-system.css"
import { matchNarrow, resetMatchMedia } from "../test/matchMedia"
import { EnergyProfile } from "./EnergyProfile"
import { UNAVAILABLE_WORDS } from "../domain/energyProfile"
import { rankingWords, textOf } from "../test/rankingWords"

const REF = "rxe_prof1"
const server = setupServer()

beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.resetHandlers()
    cleanup()
})
afterAll(() => server.close())

const software = (version: string | null) => ({ program: "Gaussian", version })
const lot = (ref: string, method: string) => ({ level_of_theory_ref: ref, method, basis: "def2tzvp" })
const DEFINITION = "Each molecule's energy at this level from this program. Electronic energy, no zero-point correction."

function point(calc: string, hartree: number, extra: Record<string, unknown> = {}) {
    return { calculation_ref: calc, energy_type: "single_point", electronic_energy_hartree: hartree, software: software("16"), review_status: "not_reviewed", convergence_unrecorded: false, ...extra }
}

function profile(tse: string, level: ReturnType<typeof lot> & Record<string, unknown>, program: string, kj: [number, number, number], extra: Record<string, unknown> = {}) {
    return {
        transition_state_entry_ref: tse,
        transition_state_entry_review_status: "not_reviewed",
        level_of_theory: level,
        program,
        energy_types: ["single_point"],
        versions: ["16"],
        energy_kind: "electronic",
        definition: DEFINITION,
        reactants: [{ species_entry_ref: "spe_a", count: 1, ...point("calc_ra", -40.1) }, { species_entry_ref: "spe_b", count: 1, ...point("calc_rb", -75.2) }],
        transition_state: { transition_state_entry_ref: tse, ...point("calc_ts", -115.2) },
        products: [{ species_entry_ref: "spe_c", count: 2, ...point("calc_pc", -57.6) }],
        energy_hartree: { reactants: -115.3, transition_state: -115.2, products: -115.2 },
        relative_kj_mol: { reactants: 0, transition_state: kj[1], products: kj[2] },
        ...extra,
    }
}

const FIRST = profile("tse_one", lot("lot_a", "wb97xd"), "Gaussian", [0, 84.31, -12.04])
const SECOND = profile("tse_one", lot("lot_b", "b3lyp"), "Orca", [0, 40.2, -5], {
    energy_types: ["single_point", "optimization"],
    versions: ["5", null],
    transition_state: { transition_state_entry_ref: "tse_one", ...point("calc_ts2", -115.25, { energy_type: "optimization", convergence_unrecorded: true, software: { program: "Orca", version: null } }) },
})
const THIRD = profile("tse_two", lot("lot_a", "wb97xd"), "Gaussian", [0, 70, 3])

function read(overrides: Record<string, unknown> = {}) {
    return { request: { hidden_by_default: null, hidden_by_default_by_scope: {} }, reaction_entry_ref: REF, profiles: [FIRST, SECOND, THIRD], unavailable: [], cited_by_kinetics: [], ...overrides }
}

function mount(payload: object) {
    server.use(http.get(`/api/v1/scientific/reaction-entries/${REF}/energy-profile`, () => HttpResponse.json(payload)))
    return render(
        <MemoryRouter>
            <EnergyProfile entryRef={REF} speciesLabels={new Map([["spe_a", "CH4"], ["spe_b", "OH"], ["spe_c", "H2O"]])} />
        </MemoryRouter>,
    )
}

async function loaded() {
    await screen.findByRole("group", { name: /Energy relative to the reactants/ })
}

describe("EnergyProfile", () => {
    it("draws the first profile in response order with its points, not one picked by energy", async () => {
        mount(read())
        await loaded()
        const figure = screen.getByRole("group", { name: /Energy relative to the reactants/ })
        expect(figure.tagName.toLowerCase()).toBe("svg")
        expect(figure).toHaveTextContent("+84.3 kJ/mol")
        expect(figure).toHaveTextContent("−12.0 kJ/mol")
        expect(figure.querySelectorAll("a")).toHaveLength(0)
        const picker = screen.getByLabelText("Profile") as HTMLSelectElement
        expect(picker.value).toBe("0")
        expect(screen.getByText(/The first is shown until you pick another/)).toBeInTheDocument()
        // The second profile has the smaller barrier; it is not the one shown.
        expect(figure).not.toHaveTextContent("+40.2")
    })

    it("lists every point as a link to its calculation, with kind of energy, program, review and the relative energy", async () => {
        mount(read())
        await loaded()
        const table = screen.getByRole("table", { name: /Every point of the selected profile/ })
        for (const calc of ["calc_ra", "calc_rb", "calc_ts", "calc_pc"]) {
            const link = within(table).getAllByRole("link").find((anchor) => anchor.getAttribute("href") === `/calculations/${calc}`)
            expect(link, calc).toBeTruthy()
        }
        expect(within(table).getByText("× 2")).toBeInTheDocument()
        expect(table).toHaveTextContent("Reactants, summed")
        expect(table).toHaveTextContent("+84.3 kJ/mol")
        expect(table).toHaveTextContent("Gaussian 16")
        expect(table).toHaveTextContent("not reviewed")
        expect(table).toHaveTextContent("single-point energy")
    })

    it("names which points used which spin treatment when a profile mixes them, and says nothing otherwise", async () => {
        const spin = (name: string) => ({ ...lot("lot_u", "wb97xd"), spin_treatment: name })
        const mixed = profile("tse_one", spin("unrestricted"), "Gaussian", [0, 84.31, -12.04], {
            spin_treatments: ["restricted", "unrestricted"],
            reactants: [
                { species_entry_ref: "spe_a", count: 1, ...point("calc_ra", -40.1, { level_of_theory: { ...lot("lot_r", "wb97xd"), spin_treatment: "restricted" } }) },
                { species_entry_ref: "spe_b", count: 1, ...point("calc_rb", -75.2, { level_of_theory: spin("unrestricted") }) },
            ],
            transition_state: { transition_state_entry_ref: "tse_one", ...point("calc_ts", -115.2, { level_of_theory: spin("unrestricted") }) },
            products: [{ species_entry_ref: "spe_c", count: 1, ...point("calc_pc", -57.6, { level_of_theory: spin("unrestricted") }) }],
        })
        mount(read({ profiles: [mixed] }))
        await loaded()
        const note = screen.getByText(/different spin treatments of the same level of theory/)
        expect(note).toHaveTextContent("restricted: CH4")
        expect(note).toHaveTextContent("unrestricted: OH, Transition state, H2O")
        expect(screen.getByText("Level of theory (transition state)")).toBeInTheDocument()
        const table = screen.getByRole("table", { name: /Every point of the selected profile/ })
        expect(table).toHaveTextContent("Gaussian 16 · restricted")
    })

    it("writes a restricted-open spin treatment as words, not the raw token", async () => {
        const spin = (name: string) => ({ ...lot("lot_u", "wb97xd"), spin_treatment: name })
        const mixed = profile("tse_one", spin("unrestricted"), "Gaussian", [0, 84.31, -12.04], {
            spin_treatments: ["restricted_open", "unrestricted"],
            reactants: [
                { species_entry_ref: "spe_a", count: 1, ...point("calc_ra", -40.1, { level_of_theory: spin("restricted_open") }) },
                { species_entry_ref: "spe_b", count: 1, ...point("calc_rb", -75.2, { level_of_theory: spin("unrestricted") }) },
            ],
            transition_state: { transition_state_entry_ref: "tse_one", ...point("calc_ts", -115.2, { level_of_theory: spin("unrestricted") }) },
            products: [{ species_entry_ref: "spe_c", count: 1, ...point("calc_pc", -57.6, { level_of_theory: spin("unrestricted") }) }],
        })
        mount(read({ profiles: [mixed] }))
        await loaded()
        expect(screen.getByText(/different spin treatments of the same level of theory/)).toHaveTextContent("restricted open: CH4")
        const table = screen.getByRole("table", { name: /Every point of the selected profile/ })
        expect(table).toHaveTextContent("Gaussian 16 · restricted open")
        expect(table).not.toHaveTextContent("restricted_open")
    })

    it("adds no spin note or spin text to a profile with one spin treatment", async () => {
        mount(read({ profiles: [{ ...FIRST, spin_treatments: ["unrestricted"] }] }))
        await loaded()
        expect(screen.queryByText(/different spin treatments/)).toBeNull()
        expect(screen.getByText("Level of theory")).toBeInTheDocument()
        expect(screen.getByRole("table", { name: /Every point of the selected profile/ })).not.toHaveTextContent("unrestricted")
    })

    it("states the server's definition, which carries electronic energy and no zero-point correction, once", async () => {
        mount(read())
        await loaded()
        expect(screen.getByText("Electronic energy, no zero-point correction.")).toBeVisible()
        expect(screen.getByText("Each molecule's energy at this level from this program.")).not.toBeVisible()
        expect(document.body.textContent?.match(/no zero-point correction/g)).toHaveLength(1)
    })

    it("draws a linear kJ/mol axis with a zero line, a minimum span and values on the bars", async () => {
        mount(read({ profiles: [profile("tse_one", lot("lot_a", "wb97xd"), "Gaussian", [0, 3, -2])] }))
        await loaded()
        const svg = document.querySelector(".energy-profile-svg") as SVGElement
        const ticks = Array.from(svg.querySelectorAll(".energy-profile-tick")).map((tick) => tick.textContent)
        expect(ticks).toContain("0")
        expect(ticks.length).toBeGreaterThanOrEqual(3)
        expect(ticks.length).toBeLessThanOrEqual(6)
        expect(svg.querySelectorAll(".energy-profile-zero")).toHaveLength(1)
        expect(svg.textContent).toContain("kJ/mol relative to reactants")
        // A 5 kJ/mol spread is drawn on an axis at least 50 kJ/mol tall: the bars stay near each other.
        const ys = Array.from(svg.querySelectorAll(".energy-profile-bar")).map((bar) => Number(bar.getAttribute("y1")))
        expect(Math.max(...ys) - Math.min(...ys)).toBeLessThan(40)
        expect(svg.textContent).toContain("+3.0 kJ/mol")
    })

    it("says the axis is set per profile when there are several, and names the order truthfully", async () => {
        mount(read())
        await loaded()
        expect(screen.getByRole("group", { name: /Each profile has its own axis/ })).toBeInTheDocument()
        expect(screen.getByText(/By TS entry, then level, program and the radicals' spin treatment\./)).toBeInTheDocument()
    })

    it("adds the differing qualifier, never a ref, to picker options that would otherwise read the same", async () => {
        const twin = profile("tse_one", { level_of_theory_ref: "lot_other", method: "wb97xd", basis: "def2tzvp", dispersion: "d3bj" }, "Gaussian", [0, 10, -5])
        mount(read({ profiles: [FIRST, twin] }))
        await loaded()
        const options = within(screen.getByLabelText("Profile")).getAllByRole("option").map((option) => option.textContent)
        expect(options).toEqual(["wb97xd/def2tzvp, Gaussian", "wb97xd/def2tzvp · dispersion d3bj, Gaussian"])
    })

    it("marks sum members as part of the sum above, and has no scroll region while nothing overflows", async () => {
        mount(read())
        await loaded()
        expect(screen.getAllByText("part of the reactant sum above")).toHaveLength(2)
        expect(screen.getByText("part of the product sum above")).toBeInTheDocument()
        expect(screen.queryByText(/see rows below/)).not.toBeInTheDocument()
        expect(screen.queryByRole("region", { name: /Energy profile picture/ })).not.toBeInTheDocument()
        expect(screen.queryByText(/Scroll sideways inside the box/)).not.toBeInTheDocument()
    })

    it("becomes a labelled, focusable scroll region with a hint above it only when the picture overflows", async () => {
        class Observer { callback: () => void; constructor(callback: () => void) { this.callback = callback } observe() { this.callback() } disconnect() {} }
        vi.stubGlobal("ResizeObserver", Observer)
        const scrollWidth = vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(600)
        const clientWidth = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(300)
        try {
            mount(read())
            await loaded()
            const box = await screen.findByRole("region", { name: /Energy profile picture/ })
            expect(box).toHaveAttribute("tabindex", "0")
            const hint = screen.getByText(/Scroll sideways inside the box/)
            expect(hint.compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
        } finally {
            scrollWidth.mockRestore()
            clientWidth.mockRestore()
            vi.unstubAllGlobals()
        }
    })

    it("states mixed program versions even when every point is a single-point energy", async () => {
        const versionsOnly = profile("tse_one", lot("lot_a", "wb97xd"), "Gaussian", [0, 30, -4], { versions: ["09", "16"] })
        mount(read({ profiles: [versionsOnly] }))
        await loaded()
        expect(screen.getByText(/mixes kinds of energy or program versions/)).toHaveTextContent("Program versions: 09, 16")
    })

    it("switches profile from the picker, marks unrecorded convergence and states mixed kinds and versions", async () => {
        const user = userEvent.setup()
        mount(read())
        await loaded()
        expect(screen.queryByText(/mixes kinds of energy/)).not.toBeInTheDocument()
        await user.selectOptions(screen.getByLabelText("Profile"), "1")
        const figure = screen.getByRole("group", { name: /Energy relative to the reactants/ })
        expect(figure).toHaveTextContent("+40.2 kJ/mol")
        expect(screen.getByText(/convergence not recorded/)).toBeInTheDocument()
        const mixed = screen.getByText(/mixes kinds of energy/)
        expect(mixed).toHaveTextContent("single-point energy and optimisation final energy")
        expect(mixed).toHaveTextContent("5, version not recorded")
    })

    it("names the transition-state entry in the picker only when there are several", async () => {
        mount(read())
        await loaded()
        const options = within(screen.getByLabelText("Profile")).getAllByRole("option").map((option) => option.textContent)
        expect(options[0]).toBe("Transition state 1, wb97xd/def2tzvp, Gaussian")
        expect(options[2]).toBe("Transition state 2, wb97xd/def2tzvp, Gaussian")
    })

    it("shows no picker for a single profile", async () => {
        mount(read({ profiles: [FIRST] }))
        await loaded()
        expect(screen.queryByLabelText("Profile")).not.toBeInTheDocument()
    })

    it("words every unavailable code, and shows an unknown code as code", async () => {
        const wordings = {
            no_reactant_energy_at_level: "Not every reactant has an energy at this level of theory from this program.",
            no_product_energy_at_level: "Not every product has an energy at this level of theory from this program.",
            points_from_different_programs: "The energies come from different programs, so they are not combined.",
            no_ts_energy: "This transition state has no single-point or optimisation energy that can be used.",
            no_program_recorded: "The only energies come from calculations with no recorded program, so no program can be named.",
        }
        expect(UNAVAILABLE_WORDS).toEqual(wordings)
        const codes = [...Object.keys(wordings), "something_new"]
        mount(read({
            profiles: [],
            unavailable: codes.map((code) => ({ transition_state_entry_ref: "tse_x", transition_state_entry_review_status: "approved", code, level_of_theory: lot("lot_a", "wb97xd"), program: "Gaussian" })),
        }))
        expect(await screen.findByText("No profile for these transition states")).toBeInTheDocument()
        const items = screen.getAllByRole("listitem")
        for (const code of Object.keys(wordings) as (keyof typeof wordings)[]) {
            expect(items.some((item) => item.textContent?.includes(wordings[code])), code).toBe(true)
            expect(document.body.textContent).not.toContain(code)
        }
        expect(screen.getByText("something_new").tagName.toLowerCase()).toBe("code")
        expect(screen.getByText("No complete energy profile is available for this reaction entry.")).toBeInTheDocument()
    })

    it("lists energies a record cites in a table of their own, never inside the profile table", async () => {
        mount(read({
            cited_by_kinetics: [{
                kinetics_ref: "kin_x",
                calculations: [
                    { role: "ts_energy", calculation_ref: "calc_cited", review_status: "approved", transition_state_entry_ref: "tse_one", level_of_theory_ref: "lot_c", level_of_theory: lot("lot_c", "ccsdt"), energy_type: "single_point", electronic_energy_hartree: -115.19, software: software("16") },
                    { role: "reactant_energy", calculation_ref: "calc_nulls", review_status: "not_reviewed", species_entry_ref: "spe_a", electronic_energy_hartree: null },
                ],
            }],
        }))
        await loaded()
        const cited = screen.getByRole("table", { name: /Calculations cited by each record/ })
        expect(screen.getByText("Energies a record cites")).toBeInTheDocument()
        expect(cited).toHaveTextContent("Record 1")
        expect(cited).not.toHaveTextContent("Rate record")
        expect(cited).not.toHaveTextContent("kin_x")
        expect(cited).toHaveTextContent("Transition-state energy")
        expect(within(cited).getByText("Level of theory", { selector: "th" })).toBeInTheDocument()
        expect(within(cited).queryByRole("link", { name: "Level of theory" })).toBeNull()
        expect(cited).not.toHaveTextContent("not named here")
        expect(within(cited).getByRole("link", { name: /^ccsdt\/def2tzvp/ })).toHaveAttribute("href", "/methods/lot_c")
        expect(cited).toHaveTextContent("not recorded")
        const profileTable = screen.getByRole("table", { name: /Every point of the selected profile/ })
        expect(profileTable).not.toHaveTextContent("calc_cited")
        expect(profileTable).not.toHaveTextContent("kin_x")
    })

    it("names the level of a cited energy from the calculation itself, and says so when it has none", async () => {
        mount(read({
            profiles: [profile("tse_one", lot("lot_a", "wb97xd"), "Gaussian", [0, 3, -2])],
            cited_by_kinetics: [{
                kinetics_ref: "kin_x",
                calculations: [
                    { role: "ts_energy", calculation_ref: "calc_known", review_status: "approved", transition_state_entry_ref: "tse_one", level_of_theory_ref: "lot_elsewhere", level_of_theory: lot("lot_elsewhere", "b3lyp"), energy_type: "single_point", electronic_energy_hartree: -1.5, software: software("16") },
                    { role: "ts_energy", calculation_ref: "calc_unknown", review_status: "approved", transition_state_entry_ref: "tse_one", level_of_theory_ref: null, level_of_theory: null, energy_type: "single_point", electronic_energy_hartree: -1.6, software: software("16") },
                ],
            }],
        }))
        await loaded()
        const cited = screen.getByRole("table", { name: /Calculations cited by each record/ })
        const [known, unknown] = [...cited.querySelectorAll("tbody tr")].map((row) => row.querySelectorAll("td")[2]?.textContent)
        expect(known).toContain("b3lyp/def2tzvp")
        expect(unknown).toBe("not recorded")
        expect(cited).toHaveClass("record-table")
        expect(cited.querySelector("tbody tr td .level-label-cell")).not.toBeNull()
    })

    it("tells apart two energies of one role in one record by their level, in the name of each More button", async () => {
        matchNarrow(true)
        try {
            mount(read({
                cited_by_kinetics: [{
                    kinetics_ref: "kin_x",
                    calculations: [
                        { role: "ts_energy", calculation_ref: "calc_a", review_status: "approved", transition_state_entry_ref: "tse_one", level_of_theory_ref: "lot_a", level_of_theory: lot("lot_a", "wb97xd"), energy_type: "single_point", electronic_energy_hartree: -1.5, software: software("16") },
                        { role: "ts_energy", calculation_ref: "calc_b", review_status: "approved", transition_state_entry_ref: "tse_one", level_of_theory_ref: "lot_c", level_of_theory: lot("lot_c", "ccsdt"), energy_type: "single_point", electronic_energy_hartree: -1.6, software: software("16") },
                    ],
                }],
            }))
            await loaded()
            const list = screen.getByText("Energies a record cites").closest(".energy-profile-cited") as HTMLElement
            const names = within(list).getAllByRole("button", { name: /^More about/ }).map((button) => button.getAttribute("aria-label") ?? button.textContent)
            expect(names).toHaveLength(2)
            expect(new Set(names).size).toBe(2)
        } finally {
            resetMatchMedia()
        }
    })

    it("is a list of one article per cited calculation at a phone width", async () => {
        matchNarrow(true)
        try {
            mount(read({
                cited_by_kinetics: [{
                    kinetics_ref: "kin_x",
                    calculations: [
                        { role: "ts_energy", calculation_ref: "calc_one", review_status: "approved", transition_state_entry_ref: "tse_one", energy_type: "single_point", electronic_energy_hartree: -115.19 },
                        { role: "reactant_energy", calculation_ref: "calc_two", review_status: "approved", species_entry_ref: "spe_a", energy_type: "single_point", electronic_energy_hartree: -40.5 },
                    ],
                }],
            }))
            await loaded()
            expect(screen.queryByRole("table", { name: /Calculations cited by each record/ })).toBeNull()
            const list = screen.getByText("Energies a record cites").closest(".energy-profile-cited") as HTMLElement
            expect(within(list).getAllByRole("article")).toHaveLength(2)
            expect(within(list).getByRole("link", { name: /115\.19/ })).toHaveAttribute("href", "/calculations/calc_one")
        } finally {
            resetMatchMedia()
        }
    })

    it("numbers the cited records by the page's numbering when it is given, and by the cited order when it is not", async () => {
        const cited = (ref: string) => ({ kinetics_ref: ref, calculations: [{ role: "ts_energy", calculation_ref: `calc_${ref}`, review_status: "approved", transition_state_entry_ref: "tse_one", energy_type: "single_point", electronic_energy_hartree: -1.5 }] })
        server.use(http.get(`/api/v1/scientific/reaction-entries/${REF}/energy-profile`, () => HttpResponse.json(read({ cited_by_kinetics: [cited("kin_b"), cited("kin_a")] }))))
        render(
            <MemoryRouter>
                <EnergyProfile entryRef={REF} speciesLabels={new Map()} recordNumbers={new Map([["kin_a", 1], ["kin_b", 2]])} />
            </MemoryRouter>,
        )
        await loaded()
        const rows = () => [...screen.getByRole("table", { name: /Calculations cited by each record/ }).querySelectorAll("tbody th a")].map((anchor) => [anchor.getAttribute("href"), anchor.textContent])
        expect(rows()).toEqual([["#kinetics-kin_b", "Record 2"], ["#kinetics-kin_a", "Record 1"]])
        cleanup()
        mount(read({ cited_by_kinetics: [cited("kin_b"), cited("kin_a")] }))
        await loaded()
        expect(rows()).toEqual([["#kinetics-kin_b", "Record 1"], ["#kinetics-kin_a", "Record 2"]])
    })

    it("says what the default view left out, by kind", async () => {
        mount(read({ request: { hidden_by_default: null, hidden_by_default_by_scope: { transition_state_entries: { rejected: 2 }, kinetics_records: { deprecated: 1 } } } }))
        await loaded()
        expect(screen.getByText("Not listed by default: 2 rejected transition-state entries.")).toBeInTheDocument()
        expect(screen.getByText("Not listed by default: 1 deprecated kinetics record.")).toBeInTheDocument()
    })

    it("says so when the read fails", async () => {
        server.use(http.get(`/api/v1/scientific/reaction-entries/${REF}/energy-profile`, () => HttpResponse.json({ detail: "x" }, { status: 500 })))
        render(<MemoryRouter><EnergyProfile entryRef={REF} speciesLabels={new Map()} /></MemoryRouter>)
        expect(await screen.findByText("The energy profile could not be loaded.")).toBeInTheDocument()
    })

    it("uses no ranking word of its own, and no literal double hyphen", async () => {
        mount(read({ unavailable: [{ transition_state_entry_ref: "tse_x", transition_state_entry_review_status: "approved", code: "no_ts_energy" }] }))
        await loaded()
        expect(rankingWords(textOf(document.body))).toEqual([])
        expect(textOf(document.body)).not.toContain("--")
    })

    it("reads with the keyboard: Tab reaches the picker, then the table's links", async () => {
        const user = userEvent.setup()
        mount(read())
        await loaded()
        const picker = screen.getByLabelText("Profile")
        await user.tab()
        expect(document.activeElement).toBe(picker)
        await user.selectOptions(picker, "2")
        expect(screen.getByRole("group", { name: /Energy relative to the reactants/ })).toHaveTextContent("+70.0 kJ/mol")
        const table = screen.getByRole("table", { name: /Every point of the selected profile/ })
        let reached = false
        for (let step = 0; step < 10 && !reached; step++) {
            await user.tab()
            reached = table.contains(document.activeElement) && document.activeElement?.tagName.toLowerCase() === "a"
        }
        expect(reached).toBe(true)
    })

    describe("same energies from another profile", () => {
        const sameCalc = (role: string, calc: string, hartree: number, species?: string) => ({
            role,
            species_entry_ref: species ?? null,
            calculation_ref: calc,
            energy_type: "optimization",
            electronic_energy_hartree: hartree,
            review_status: "not_reviewed",
        })
        const SAME = {
            level_of_theory: { level_of_theory_ref: "lot_none", method: "wb97xd", basis: "def2tzvp" },
            energy_types: ["optimization"],
            versions: ["16"],
            largest_difference_hartree: 0,
            calculations: [
                sameCalc("reactant", "calc_opt_ra", -40.1, "spe_a"),
                sameCalc("reactant", "calc_opt_rb", -75.2, "spe_b"),
                sameCalc("transition_state", "calc_opt_ts", -115.2),
                sameCalc("product", "calc_opt_pc", -57.6, "spe_c"),
            ],
        }

        it("states the largest point difference when the energies are not identical", async () => {
            mount(read({ profiles: [{ ...FIRST, same_energies_from: [{ ...SAME, largest_difference_hartree: 4e-7 }] }] }))
            await loaded()
            expect(screen.getByText(/Optimisation final energies at/)).toHaveTextContent("give the same energies, with every point within 0.0000004 hartree.")
        })

        it("names the calculations that give the same energies, each linked, and offers one profile", async () => {
            mount(read({ profiles: [{ ...FIRST, same_energies_from: [SAME] }] }))
            await loaded()
            expect(screen.queryByLabelText("Profile")).toBeNull()
            expect(screen.getByText(/Optimisation final energies at/)).toHaveTextContent(
                "Optimisation final energies at wb97xd/def2tzvp, with no spin treatment stated, give the same energies, to every recorded digit.",
            )
            const disclosure = screen.getByText("Calculations that give the same energies").closest("details") as HTMLElement
            const hrefs = within(disclosure).getAllByRole("link").map((link) => link.getAttribute("href"))
            expect(hrefs).toEqual(["/calculations/calc_opt_ra", "/calculations/calc_opt_rb", "/calculations/calc_opt_ts", "/calculations/calc_opt_pc"])
            expect(disclosure).toHaveTextContent("CH4")
            expect(disclosure).toHaveTextContent("Transition state: −115.200000 hartree")
        })

        it("says nothing about other calculations when none agree", async () => {
            mount(read())
            await loaded()
            expect(screen.queryByText(/give the same energies/)).toBeNull()
            expect(screen.queryByText("Calculations that give the same energies")).toBeNull()
        })

        it("uses no ranking word of its own, and no literal double hyphen", async () => {
            mount(read({ profiles: [{ ...FIRST, same_energies_from: [SAME] }] }))
            await loaded()
            expect(rankingWords(textOf(document.body))).toEqual([])
            expect(textOf(document.body)).not.toContain("--")
        })
    })
})
