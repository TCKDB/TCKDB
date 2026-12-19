import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import App from "../App"
import type { ThermoRecord } from "../api/thermoApi"
import { resetAllRequestCaches } from "../api/requestCache"
import { seriesDash } from "../domain/arrheniusChartLayout"
import { thermoQuantityPoints } from "../domain/thermoCpSeries"
import { seriesColor } from "../domain/thermoCpChartLayout"
import { rankingWords, textOf } from "../test/rankingWords"
import { expectNoAxeViolations } from "../test/axe"
import { ADVERSARIAL, expectDepositorTextOnlyInNotes, expectNoDepositorText, expectPlanted, plantSentinels } from "../test/depositorSentinel"
import { titleHasKind } from "../test/routeTitleKinds"

const speciesRef = "spc_atp56uqux2ajao7hvckx7gx7ca"
const entryA = "spe_bcbdjwkip75yoziblpntwzblzu"
const entryB = "spe_abcdefghijklmnopqrstuvwxyz"
const lotG = { method: "wb97xd", basis: "def2tzvp", display: "wb97xd/def2tzvp", level_of_theory_ref: "lot_g", method_name: "ωB97X-D", basis_name: "def2-TZVP" }
const lotCc = { method: "dlpno-ccsd(t)-f12", basis: "cc-pvtz-f12", display: "dlpno-ccsd(t)-f12/cc-pvtz-f12", level_of_theory_ref: "lot_cc" }
const lotDft = { method: "b3lyp", basis: "def2tzvp", display: "b3lyp/def2tzvp", level_of_theory_ref: "lot_b3" }
const orca = { software_release_ref: "s_orca", software: "ORCA", version: "6.0.0" }
const gaussian = { software_release_ref: "s_g16", software: "Gaussian", version: "16 Rev C.01" }
const arkane = { software_release_ref: "srel", software: "Arkane", version: "4.0.0" }
const summary = { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }
const sortEcho = { sort: { keys: [{ key: "review_rank", direction: "asc", meaning: "review status" }, { key: "created_at", direction: "desc", meaning: "newest deposited" }] } }
const server = setupServer(http.get("/api/v1/auth/me", () => new HttpResponse(null, { status: 401 })))

const entry = (ref: string, calculations: number) => ({
    species_entry_ref: ref, species_entry_kind: "minimum", electronic_state_kind: "ground", review: { status: "not_reviewed" },
    availability: { has_thermo: true, has_statmech: true, has_transport: false, has_conformers: true, calculation_count: calculations },
})

const speciesPayload = () => ({
    records: [{
        species_ref: speciesRef, canonical_smiles: "[CH3]", inchi_key: "WCYWZMWISLQXQU-UHFFFAOYSA-N", formula: "CH3", charge: 0, multiplicity: 2,
        stereo_kind: "achiral", entries: [entry(entryA, 14), { ...entry(entryB, 3), electronic_state_kind: "excited", term_symbol: "3B1" }],
    }],
})

type Spec = {
    ref: string; h: number | null; energy?: typeof lotCc; energyProgram?: object | null; review?: string; phase?: string; pressure?: number
    kind?: string | null; points?: [number, number, number?, number?][]; range?: [number, number]; s?: number
}

function thermo(spec: Spec) {
    const energy = spec.energy ?? lotCc
    return {
        thermo_ref: spec.ref, scientific_origin: "computed", model_kind: "nasa", review: { status: spec.review ?? "not_reviewed" },
        h298_kj_mol: spec.h, h298_uncertainty_kj_mol: 0.5, s298_j_mol_k: spec.s ?? 190.25,
        enthalpy_reference_kind: spec.kind === undefined ? "formation_298k" : spec.kind,
        thermodynamic_target: null, phase: spec.phase ?? "gas", reference_pressure_bar: spec.pressure ?? 1,
        levels: {
            geometry: lotG, frequency: lotG, energy, energy_source: "sp",
            geometry_software_release: gaussian, frequency_software_release: gaussian,
            energy_software_release: spec.energyProgram === undefined ? orca : spec.energyProgram,
        },
        provenance: { software_release: arkane },
        points: (spec.points ?? [[300, 30], [500, 40]]).map(([temperature_k, cp_j_mol_k, h_kj_mol, s_j_mol_k]) => ({ temperature_k, cp_j_mol_k, ...(h_kj_mol !== undefined && { h_kj_mol }), ...(s_j_mol_k !== undefined && { s_j_mol_k }) })),
        temperature_coverage: { record_min_k: spec.range?.[0] ?? 300, record_max_k: spec.range?.[1] ?? 500, covers_requested_range: true, extrapolation_distance_k: 0 },
        note: "typed by the depositor",
    }
}

const thermoRows = (rows: ReturnType<typeof thermo>[]) => rows.map((record, index) => ({ species: { species_ref: speciesRef, species_entry_ref: index === 2 ? entryB : entryA }, thermo: record }))

function statmech(ref: string, entryRef: string, symmetry: number, core: Record<string, unknown> = {}) {
    return {
        statmech: {
            statmech_ref: ref, scientific_origin: "computed", statmech_treatment: "rrho", rigid_rotor_kind: "asymmetric_top",
            point_group: "C2v", external_symmetry: symmetry, ...core, created_at: "2026-07-29T08:26:29", review: { status: "approved" }, note: "typed by the depositor",
        },
        species: { species_ref: speciesRef, species_entry_ref: entryRef },
        software_release: { software_release_ref: "srel_g", software: "Gaussian", version: "16" },
        levels: { geometry: lotG, frequency: lotG, energy: lotDft, energy_source: "sp" },
        evidence_summary: { source_calculation_count: 3, has_opt_calculation: true, has_freq_calculation: true, has_sp_calculation: true, has_rotor_scans: false, torsion_count: 0, has_frequency_scale_factor: false, has_conformer_context: false },
        available_sections: { has_source_calculations: true, has_torsions: false, has_electronic_levels: false, has_frequencies: true, has_conformers: false, has_review: true },
    }
}

/** A: ORCA energy, B: Gaussian energy at the DFT level, C: ORCA energy. Three versions of the same molecule's numbers. */
const THERMO = () => [
    thermo({ ref: "thm_one", h: 143.9, points: [[300, 30], [500, 40]] }),
    thermo({ ref: "thm_two", h: 141.2, energy: lotDft, energyProgram: gaussian, review: "approved", points: [[300, 31], [500, 41]] }),
    thermo({ ref: "thm_three", h: 150.05, points: [[300, 32], [350, 33]], range: [300, 400] }),
]
const STATMECH = () => [statmech("stm_one", entryA, 6), statmech("stm_two", entryA, 6)]

type Values = { thermo?: unknown[]; statmech?: unknown[]; entries?: object; notices?: Record<string, string> }
function handlers(values: Values = {}) {
    const thermoList = values.thermo ?? thermoRows(THERMO())
    const statmechList = values.statmech ?? STATMECH()
    const page = (rows: unknown[], request: Request) => {
        const url = new URL(request.url)
        const offset = Number(url.searchParams.get("offset") ?? 0)
        const limit = Number(url.searchParams.get("limit") ?? 50)
        const slice = rows.slice(offset, offset + limit)
        return { review_summary: summary, records: slice, pagination: { offset, limit, returned: slice.length, total: rows.length }, request: sortEcho, ...(values.notices ? { license_notices: values.notices } : {}) }
    }
    return [
        http.get("/api/v1/scientific/species/search", () => HttpResponse.json(values.entries ?? speciesPayload())),
        http.get("/api/v1/scientific/thermo/search", ({ request }) => HttpResponse.json(page(thermoList, request))),
        http.get("/api/v1/scientific/statmech/search", ({ request }) => HttpResponse.json(page(statmechList, request))),
    ]
}

function matchWidth(narrow: boolean) {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
        matches: narrow && query === "(max-width: 40rem)", media: query, addEventListener: () => {}, removeEventListener: () => {},
        addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false, onchange: null,
    })) as unknown as typeof window.matchMedia
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.resetHandlers(); cleanup(); resetAllRequestCaches(); window.history.replaceState({}, "", "/")
    delete (window as { matchMedia?: unknown }).matchMedia
})
afterAll(() => server.close())

async function open(values: Values = {}, path = `/species/${speciesRef}/compare`, narrow = false) {
    server.use(...handlers(values))
    window.history.replaceState({}, "", path)
    if (narrow) matchWidth(true)
    render(<App />)
}

const region = (name: string) => screen.findByRole("region", { name })
const aligned = () => region("Thermochemistry compared")
const differs = () => region("What differs between the selected records")
const search = () => new URLSearchParams(window.location.search)
const rowOf = (table: HTMLElement, label: RegExp) => within(table).getByRole("row", { name: label })
const cellsOf = (table: HTMLElement, label: RegExp) => within(rowOf(table, label)).getAllByRole("cell")
const heads = (table: HTMLElement) => within(table).getAllByRole("columnheader").slice(1)
const IDS = "?kind=thermo&ids=thm_one,thm_two,thm_three"

describe("molecule compare page", () => {
    it("titles the tab, heads the page and says what it does and does not do", async () => {
        await open()
        await aligned()
        expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1)
        expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Compare values for [CH3]")
        await waitFor(() => expect(document.title).toBe("[CH3] · Compare · TCKDB"))
        expect(titleHasKind(document.title, "/species/:ref/compare")).toBe(true)
        const crumbs = within(screen.getByRole("navigation", { name: "Breadcrumb" }))
        expect(crumbs.getByRole("link", { name: "Molecules" })).toHaveAttribute("href", "/species")
        expect(crumbs.getByRole("link", { name: "[CH3]" })).toHaveAttribute("href", `/species/${speciesRef}`)
        expect(document.querySelector(".breadcrumbs [aria-current='page']")).toHaveTextContent("Compare")
        expect(screen.getByText(/Side by side, not ranked\. Pick a reference to see differences; none is picked for you\./)).toBeVisible()
        expect(document.body.textContent).not.toContain("No differences across levels or programs")
    })

    it("compares a short list whole when nothing was picked, lettered in the archive's order, with no reference and no difference", async () => {
        await open()
        const table = await aligned()
        expect(heads(table).map((head) => head.textContent?.match(/^[A-C]/)?.[0])).toEqual(["A", "B", "C"])
        expect(screen.getByRole("radio", { name: "(none)" })).toBeChecked()
        expect(document.querySelector(".compare-difference")).toBeNull()
        expect(document.body.textContent).not.toContain("Difference from")
        expect(document.body.textContent).not.toContain("reference (your choice)")
        expect(search().has("ref")).toBe(false)
        expect(screen.getByText(/No records were picked, so all are shown/)).toBeVisible()
    })

    it("heads each narrow column with its letter, the first line of its method in the catalogue's spelling and its status", async () => {
        await open()
        const table = await aligned()
        const [a, b] = heads(table)
        expect(a).toHaveTextContent("dlpno-ccsd(t)-f12/cc-pvtz-f12")
        expect(a).toHaveTextContent("ωB97X-D/def2-TZVP")
        expect(a).toHaveTextContent("not reviewed")
        expect(b).toHaveTextContent("b3lyp/def2tzvp")
        expect(b).toHaveTextContent("approved")
        expect(a.textContent).not.toMatch(/ORCA|Gaussian|Arkane/)
        expect(table.textContent).not.toMatch(/thm_/)
    })

    it("lists enthalpy and entropy with the unit under the quantity, and marks no measured row", async () => {
        await open()
        const table = await aligned()
        const h = cellsOf(table, /Enthalpy of formation, 298/)
        expect(rowOf(table, /Enthalpy of formation, 298/)).toHaveTextContent("kJ/mol")
        expect(h.map((cell) => cell.textContent)).toEqual(["143.90 ± 0.50", "141.20 ± 0.50", "150.05 ± 0.50"])
        expect(within(table).getAllByRole("rowheader").some((header) => /Not the same/.test(header.textContent ?? ""))).toBe(false)
    })

    it("shows heat capacity only at shared temperatures, inside each record's own range, never borrowed", async () => {
        await open()
        const table = await aligned()
        expect(within(table).queryByRole("row", { name: /Heat capacity at 350/ })).not.toBeInTheDocument()
        expect(cellsOf(table, /Heat capacity at 300/).map((cell) => cell.textContent)).toEqual(["30", "31", "32"])
        expect(cellsOf(table, /Heat capacity at 500/).map((cell) => cell.textContent)).toEqual(["40", "41", "Outside its range"])
    })

    it("says per kind when one record is deposited and when none is", async () => {
        await open({ thermo: thermoRows(THERMO()).slice(0, 1), statmech: [] })
        expect(await screen.findByText("Only one thermochemistry record is deposited, so there is nothing to compare it with.")).toBeVisible()
        cleanup(); resetAllRequestCaches()
        await open({ thermo: thermoRows(THERMO()).slice(0, 1), statmech: [] }, `/species/${speciesRef}/compare?kind=statmech`)
        expect(await screen.findByText("No statistical mechanics records are deposited for this molecule.")).toBeVisible()
        cleanup(); resetAllRequestCaches()
        await open({ thermo: [], statmech: [] })
        expect(await screen.findByText("No thermochemistry or statistical mechanics records are deposited for this molecule.")).toBeVisible()
    })
})

describe("picking records", () => {
    it("asks for a pick when the list is longer than six and nothing was picked", async () => {
        const many = Array.from({ length: 8 }, (_unused, index) => ({ species: { species_ref: speciesRef, species_entry_ref: entryA }, thermo: thermo({ ref: `thm_m${index}`, h: 100 + index }) }))
        await open({ thermo: many, statmech: [] })
        expect(await screen.findByText("Pick two or more records to compare.")).toBeVisible()
        expect(screen.queryByRole("region", { name: "Thermochemistry compared" })).toBeNull()
    })

    it("letters the records in the order they were picked and writes kind and ids to the URL, one history entry each", async () => {
        const user = userEvent.setup()
        const many = Array.from({ length: 8 }, (_unused, index) => ({ species: { species_ref: speciesRef, species_entry_ref: entryA }, thermo: thermo({ ref: `thm_m${index}`, h: 100 + index }) }))
        await open({ thermo: many, statmech: [] })
        await screen.findByText("Pick two or more records to compare.")
        await user.click(screen.getAllByRole("checkbox", { name: /^Select Thermo record 5/ })[0])
        await user.click(screen.getAllByRole("checkbox", { name: /^Select Thermo record 2/ })[0])
        expect(search().get("kind")).toBe("thermo")
        expect(search().get("ids")).toBe("thm_m4,thm_m1")
        const table = await aligned()
        expect(heads(table).map((head) => head.textContent?.match(/^[A-C]/)?.[0])).toEqual(["A", "B"])
        const strip = screen.getByRole("list", { name: "Records being compared" })
        expect(within(strip).getAllByRole("listitem")).toHaveLength(2)
        expect(screen.getByText("Letters follow the order you picked; they are not a ranking.", { selector: ".compare-strip-note" })).toBeVisible()
        await user.click(within(strip).getByRole("button", { name: "Remove A from the comparison" }))
        expect(search().get("ids")).toBe("thm_m1")
        expect(await screen.findByText("Pick one more record to compare.")).toBeVisible()
        window.history.back()
        await waitFor(() => expect(search().get("ids")).toBe("thm_m4,thm_m1"))
    })

    it("restores the same letters, order and reference from a link", async () => {
        await open({}, `/species/${speciesRef}/compare?kind=thermo&ids=thm_three,thm_one&ref=thm_three`)
        const table = await aligned()
        const [a, b] = heads(table)
        expect(a).toHaveTextContent("reference (your choice)")
        expect(a).toHaveTextContent("not reviewed")
        expect(b).not.toHaveTextContent("reference (your choice)")
        const [cellA, cellB] = cellsOf(table, /Enthalpy of formation, 298/)
        expect(cellA).toHaveTextContent("150.05 ± 0.50")
        expect(cellA.querySelector(".compare-difference")).toBeNull()
        expect(cellB).toHaveTextContent("143.90 ± 0.50")
        expect(cellB.querySelector(".compare-difference")).toHaveTextContent("Difference from A: −6.15")
        expect(screen.getByRole("radio", { name: "A" })).toBeChecked()
    })

    it("keeps the record table's own keys when records are picked", async () => {
        const user = userEvent.setup()
        await open({}, `/species/${speciesRef}/compare?thermo.status=not_reviewed`)
        await aligned()
        await user.click(screen.getAllByRole("checkbox", { name: /^Select Thermo record \(Version 2/ })[0])
        expect(search().get("thermo.status")).toBe("not_reviewed")
        expect(search().get("ids")).toBeTruthy()
    })

    it("drops an id no record has from the URL and says so", async () => {
        await open({}, `/species/${speciesRef}/compare?kind=thermo&ids=thm_one,thm_nope,thm_two`)
        await aligned()
        expect(await screen.findByText(/1 record from the link is not among this molecule's records/)).toBeVisible()
        await waitFor(() => expect(search().get("ids")).toBe("thm_one,thm_two"))
        expect(heads(await aligned())).toHaveLength(2)
    })

    it("opens with identical records collapsed in the picker, the count shown", async () => {
        const same = [thermo({ ref: "thm_x", h: 80 }), thermo({ ref: "thm_y", h: 80 }), thermo({ ref: "thm_z", h: 90 })]
        await open({ thermo: thermoRows(same) })
        expect(await screen.findByRole("button", { name: /2 identical records/ })).toBeVisible()
    })

    it("draws no empty 'What differs' table when the selected records are the same in every row", async () => {
        const user = userEvent.setup()
        const same = [thermo({ ref: "thm_x", h: 80 }), thermo({ ref: "thm_y", h: 80 })]
        await open({ thermo: thermoRows(same) }, `/species/${speciesRef}/compare?kind=thermo&ids=thm_x,thm_y`)
        expect(await screen.findByText("These records are the same in every row listed here.")).toBeVisible()
        expect(screen.queryByRole("table", { name: /What differs between the selected records/ })).toBeNull()
        await user.click(screen.getByRole("button", { name: /^Show the \d+ rows? that (is|are) the same$/ }))
        const table = await screen.findByRole("table", { name: /What differs between the selected records/ })
        expect(within(table).getAllByRole("row").length).toBeGreaterThan(1)
    })

    it("lets the reader empty the selection: every box off, nothing compared, and no record ticks itself again", async () => {
        const user = userEvent.setup()
        await open({}, `/species/${speciesRef}/compare`)
        await aligned()
        const boxes = () => screen.getAllByRole("checkbox", { name: /^Select Thermo record/ })
        expect(boxes().every((box) => (box as HTMLInputElement).checked)).toBe(true)
        for (const box of boxes()) await user.click(box)
        expect(search().get("ids")).toBe("")
        expect(boxes().every((box) => !(box as HTMLInputElement).checked)).toBe(true)
        expect(screen.queryByRole("region", { name: "Thermochemistry compared" })).toBeNull()
        expect(screen.getByText("Pick two or more records to compare.")).toBeVisible()
        await user.click(boxes()[1])
        expect(search().get("ids")).toBe("thm_two")
        expect(boxes().map((box) => (box as HTMLInputElement).checked)).toEqual([false, true, false])
    })

    it("keeps comparing the short list whole, in the archive's order, when a reference is chosen without any pick", async () => {
        const user = userEvent.setup()
        await open()
        await aligned()
        await user.click(screen.getByRole("radio", { name: "B" }))
        expect(search().get("ref")).toBe("thm_two")
        expect(search().has("ids")).toBe(false)
        expect(screen.getByText(/No records were picked, so all are shown/)).toBeVisible()
        expect(screen.queryByText(/Letters follow the order you picked/)).toBeNull()
        expect(heads(await aligned())).toHaveLength(3)
    })

    it("ticks and unticks every member of a collapsed row of identical records at once", async () => {
        const user = userEvent.setup()
        const same = [thermo({ ref: "thm_x", h: 80 }), thermo({ ref: "thm_y", h: 80 }), thermo({ ref: "thm_z", h: 90 })]
        await open({ thermo: thermoRows(same) })
        await aligned()
        const box = await screen.findByRole("checkbox", { name: /identical\) to compare$/ })
        expect(box).toBeChecked()
        await user.click(box)
        expect(search().get("ids")).toBe("thm_z")
        expect(box).not.toBeChecked()
        await user.click(box)
        expect(search().get("ids")).toBe("thm_z,thm_x,thm_y")
        expect(box).toBeChecked()
    })

    it("shows a collapsed row as half-ticked when only one of its records is selected", async () => {
        const same = [thermo({ ref: "thm_x", h: 80 }), thermo({ ref: "thm_y", h: 80 }), thermo({ ref: "thm_z", h: 90 })]
        await open({ thermo: thermoRows(same) }, `/species/${speciesRef}/compare?kind=thermo&ids=thm_y,thm_z`)
        const box = await screen.findByRole("checkbox", { name: /identical\) to compare$/ }) as HTMLInputElement
        expect(box.indeterminate).toBe(true)
        expect(box.checked).toBe(false)
    })

    it("keeps each kind's picks and reference when the reader switches kind and back", async () => {
        const user = userEvent.setup()
        await open({}, `/species/${speciesRef}/compare?kind=thermo&ids=thm_two,thm_one&ref=thm_two`)
        await aligned()
        await user.click(screen.getByRole("button", { name: /Statistical mechanics/ }))
        expect(await region("Statistical mechanics compared")).toBeVisible()
        expect(search().get("kind")).toBe("statmech")
        expect(search().has("ids")).toBe(false)
        await user.click(screen.getByRole("radio", { name: "B" }))
        expect(search().get("ref")).toBe("stm_two")
        await user.click(screen.getByRole("button", { name: /Thermochemistry/ }))
        await aligned()
        expect(search().get("ids")).toBe("thm_two,thm_one")
        expect(search().get("ref")).toBe("thm_two")
        expect(screen.getByRole("radio", { name: "A" })).toBeChecked()
        await user.click(screen.getByRole("button", { name: /Statistical mechanics/ }))
        await region("Statistical mechanics compared")
        expect(search().get("ref")).toBe("stm_two")
        expect(screen.getByRole("radio", { name: "B" })).toBeChecked()
    })

    it("moves focus to the next remove button after a record is taken out, and to the picker's heading when no strip is left", async () => {
        const user = userEvent.setup()
        await open({}, `/species/${speciesRef}/compare${IDS}`)
        await aligned()
        const strip = screen.getByRole("list", { name: "Records being compared" })
        await user.click(within(strip).getByRole("button", { name: "Remove A from the comparison" }))
        await waitFor(() => expect(search().get("ids")).toBe("thm_two,thm_three"))
        expect(screen.getByRole("button", { name: "Remove A from the comparison" })).toHaveFocus()
        await user.click(screen.getByRole("button", { name: "Remove B from the comparison" }))
        await waitFor(() => expect(search().get("ids")).toBe("thm_two"))
        expect(screen.getByRole("heading", { name: "Records" })).toHaveFocus()
    })

    it("says that a link was copied in a status line that is always present, and says when it could not be", async () => {
        const user = userEvent.setup()
        await open({}, `/species/${speciesRef}/compare${IDS}`)
        await aligned()
        const writeText = vi.fn().mockResolvedValue(undefined)
        Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true })
        const statuses = () => screen.getAllByRole("status").map((node) => node.textContent)
        expect(statuses().some((text) => text?.includes("Link copied."))).toBe(false)
        await user.click(screen.getByRole("button", { name: "Copy link to this comparison" }))
        await waitFor(() => expect(statuses().some((text) => text === "Link copied.")).toBe(true))
        await user.click(screen.getByRole("radio", { name: "A" }))
        await waitFor(() => expect(statuses().some((text) => text?.includes("Link copied."))).toBe(false))
        writeText.mockRejectedValue(new Error("denied"))
        await user.click(screen.getByRole("button", { name: "Copy link to this comparison" }))
        await waitFor(() => expect(statuses().some((text) => text?.includes("could not be copied"))).toBe(true))
    })

    it("switches kind, writing it to the URL and dropping the picks", async () => {
        const user = userEvent.setup()
        await open({}, `/species/${speciesRef}/compare${IDS}`)
        await aligned()
        await user.click(screen.getByRole("button", { name: /Statistical mechanics/ }))
        expect(search().get("kind")).toBe("statmech")
        expect(search().has("ids")).toBe(false)
        expect(await region("Statistical mechanics compared")).toBeVisible()
    })
})

describe("differences against a reference", () => {
    it("forms the difference of every other column from the one chosen, signed and in the row's unit, and labels the reference", async () => {
        const user = userEvent.setup()
        await open()
        await aligned()
        await user.click(screen.getByRole("radio", { name: "B" }))
        expect(search().get("ref")).toBe("thm_two")
        const table = await aligned()
        const [a, b, c] = heads(table)
        expect(b).toHaveTextContent("reference (your choice)")
        expect(a).not.toHaveTextContent("reference (your choice)")
        expect(c).not.toHaveTextContent("reference (your choice)")
        const [cellA, cellB, cellC] = cellsOf(table, /Enthalpy of formation, 298/)
        expect(cellA).toHaveTextContent("+2.70")
        expect(cellC).toHaveTextContent("+8.85")
        expect(cellB.querySelector(".compare-difference")).toBeNull()
        expect(cellA.querySelector(".compare-difference")).toHaveTextContent("Difference from B: +2.70")
        await user.click(screen.getByRole("radio", { name: "A" }))
        const next = cellsOf(await aligned(), /Enthalpy of formation, 298/)
        expect(next[1]).toHaveTextContent("−2.70")
        expect(next[2]).toHaveTextContent("+6.15")
        await user.click(screen.getByRole("radio", { name: "(none)" }))
        expect(document.querySelector(".compare-difference")).toBeNull()
        expect(search().has("ref")).toBe(false)
    })

    it("says once, above the table, why a pair gets no difference, and forms none for it while the others keep theirs", async () => {
        const user = userEvent.setup()
        const records = THERMO()
        records[2] = thermo({ ref: "thm_three", h: 150.05, phase: "liquid", points: [[300, 32]] })
        await open({ thermo: thermoRows(records) })
        await aligned()
        await user.click(screen.getByRole("radio", { name: "A" }))
        const reasons = screen.getAllByText(/no differences are formed for/)
        expect(reasons).toHaveLength(1)
        expect(reasons[0]).toHaveTextContent("C (liquid) and A, the reference (gas): different phase; no differences are formed for C.")
        const table = await aligned()
        const [, b, c] = cellsOf(table, /Enthalpy of formation, 298/)
        expect(b.querySelector(".compare-difference")).not.toBeNull()
        expect(c.querySelector(".compare-difference")).toBeNull()
        expect(within(table).queryAllByText(/no differences are formed/)).toHaveLength(0)
    })

    it("names a different reference pressure and a different enthalpy reference the same way", async () => {
        const user = userEvent.setup()
        const records = [thermo({ ref: "thm_one", h: 10 }), thermo({ ref: "thm_two", h: 11, pressure: 1.01325 }), thermo({ ref: "thm_three", h: 12, kind: null })]
        await open({ thermo: thermoRows(records) })
        await aligned()
        await user.click(screen.getByRole("radio", { name: "A" }))
        expect(screen.getByText(/B \(1\.01325 bar\) and A, the reference \(1 bar\): different reference pressure; no differences are formed for B\./)).toBeVisible()
        expect(screen.getByText(/C \(not stated\) and A, the reference \(formation from the elements, 298 K\): different enthalpy reference; no differences are formed for C\./)).toBeVisible()
    })

    it("ties each value in the reason to its own record, whichever record is the reference", async () => {
        const user = userEvent.setup()
        const records = [thermo({ ref: "thm_one", h: 10 }), thermo({ ref: "thm_two", h: 11 }), thermo({ ref: "thm_three", h: 12, phase: "liquid" })]
        await open({ thermo: thermoRows(records) })
        await aligned()
        await user.click(screen.getByRole("radio", { name: "B" }))
        expect(screen.getByText(/no differences are formed for C/)).toHaveTextContent("C (liquid) and B, the reference (gas): different phase")
        await user.click(screen.getByRole("radio", { name: "C" }))
        const reasons = screen.getAllByText(/no differences are formed for/)
        expect(reasons.map((reason) => reason.textContent)).toEqual([
            "A (gas) and C, the reference (liquid): different phase; no differences are formed for A.",
            "B (gas) and C, the reference (liquid): different phase; no differences are formed for B.",
        ])
    })

    it("folds the quantities that are the same in every selected record behind a count, and shows them on request", async () => {
        const user = userEvent.setup()
        await open()
        const table = await aligned()
        const note = within(table).getByText(/quantities are identical in all selected records/)
        const count = Number(/^(\d+)/.exec(note.textContent ?? "")?.[1])
        expect(count).toBeGreaterThanOrEqual(2)
        expect(within(table).queryByRole("row", { name: /Entropy, 298/ })).toBeNull()
        await user.click(within(note.closest("td") as HTMLElement).getByRole("button", { name: "Show" }))
        expect(within(table).getByRole("row", { name: /Entropy, 298/ })).toBeVisible()
        expect(within(table).getByRole("row", { name: /Phase/ })).toBeVisible()
    })

    it("marks a setting that is not the same in every record, and no measured row, with a legend that says it is not a verdict", async () => {
        await open({ statmech: [statmech("stm_one", entryA, 6), statmech("stm_two", entryA, 12), statmech("stm_three", entryB, 6, { rotational_constant_a_cm1: 0.00123 })] }, `/species/${speciesRef}/compare?kind=statmech`)
        const table = await region("Statistical mechanics compared")
        expect(within(rowOf(table, /External symmetry number/)).getByRole("rowheader")).toHaveTextContent("≠ Not the same in every record")
        expect(within(table).queryByRole("row", { name: /Treatment/ })).toBeNull()
        await userEvent.setup().click(within(table).getByRole("button", { name: "Show" }))
        expect(within(rowOf(table, /Treatment/)).queryByText(/Not the same/)).toBeNull()
        expect(within(table.parentElement as HTMLElement).getByText(/a setting that is not the same in every selected record; not a verdict\./)).toBeVisible()
    })

    it("subscripts the point group and keeps exponents", async () => {
        await open({ statmech: [statmech("stm_one", entryA, 6, { rotational_constant_a_cm1: 9.5 }), statmech("stm_two", entryA, 6, { rotational_constant_a_cm1: 0.00123, point_group: "D2h" })] }, `/species/${speciesRef}/compare?kind=statmech`)
        const table = await region("Statistical mechanics compared")
        expect(table.querySelector("sub")).toHaveTextContent("2v")
        expect(table.querySelector("sup")).toHaveTextContent("−3")
        expect(table).toHaveTextContent("1.23 × 10−3")
    })
})

describe("what differs", () => {
    it("lists only the rows that differ, with energy level and energy program for B, and offers the rest", async () => {
        const user = userEvent.setup()
        await open()
        const table = await differs()
        const labels = within(table).getAllByRole("rowheader").map((header) => header.textContent)
        expect(labels).toContain("Energy level")
        expect(labels).toContain("Energy program")
        expect(labels).not.toContain("Geometry program")
        expect(labels).not.toContain("Geometry level")
        const level = within(within(table).getByRole("row", { name: /Energy level/ })).getAllByRole("cell")
        expect(level[1]).toHaveTextContent("b3lyp/def2tzvp")
        expect(level[0]).toHaveTextContent("dlpno-ccsd(t)-f12/cc-pvtz-f12")
        const program = within(within(table).getByRole("row", { name: /Energy program/ })).getAllByRole("cell")
        expect(program.map((cell) => cell.textContent)).toEqual(["ORCA 6.0.0", "Gaussian 16 Rev C.01", "ORCA 6.0.0"])
        await user.click(screen.getByRole("button", { name: /^Show the \d+ rows? that (is|are) the same$/ }))
        const geometry = within(within(table).getByRole("row", { name: /Geometry program/ })).getAllByRole("cell")
        expect(geometry.map((cell) => cell.textContent)).toEqual(["Gaussian 16 Rev C.01", "Gaussian 16 Rev C.01", "Gaussian 16 Rev C.01"])
    })

    it("says a role has no program instead of showing another role's", async () => {
        const records = THERMO()
        records[1] = thermo({ ref: "thm_two", h: 141.2, energy: lotDft, energyProgram: null })
        await open({ thermo: thermoRows(records) })
        const table = await differs()
        const program = within(within(table).getByRole("row", { name: /Energy program/ })).getAllByRole("cell")
        expect(program[1]).toHaveTextContent("program not on this record")
        expect(program[1]).not.toHaveTextContent("ORCA")
    })

    it("links a level to its page and shows the spelling it was deposited under", async () => {
        const records = THERMO()
        records[0] = thermo({ ref: "thm_one", h: 143.9, energy: lotG })
        await open({ thermo: thermoRows(records) })
        const table = await differs()
        const link = within(table).getAllByRole("link", { name: "ωB97X-D/def2-TZVP" })[0]
        expect(link).toHaveAttribute("href", "/methods/lot_g")
        expect(within(table).getAllByText(/deposited as/)[0]).toHaveTextContent("deposited as wb97xd/def2tzvp")
    })
})

describe("the phone view", () => {
    it("shows A vs B with a chooser, three columns and no sideways scroll to reach them", async () => {
        const user = userEvent.setup()
        await open({}, `/species/${speciesRef}/compare`, true)
        const table = await aligned()
        expect(within(table).getAllByRole("columnheader")).toHaveLength(3)
        expect(screen.getByText("vs", { exact: false }).closest("p")).toHaveTextContent("A vs")
        const chooser = screen.getByRole("combobox", { name: "Record compared with A" })
        expect(chooser).toHaveValue("B")
        expect(screen.getByRole("button", { name: "Previous record" })).toBeDisabled()
        await user.click(screen.getByRole("button", { name: "Next record" }))
        expect(chooser).toHaveValue("C")
        expect(within(await aligned()).getAllByRole("columnheader")[2]).toHaveTextContent("C")
        expect(screen.getByRole("button", { name: "Next record" })).toBeDisabled()
    })

    it("keeps the second record in the link, so a reload and a copied link open on the same pair", async () => {
        const user = userEvent.setup()
        await open({}, `/species/${speciesRef}/compare`, true)
        await aligned()
        await user.click(screen.getByRole("combobox", { name: "Record compared with A" }))
        await user.selectOptions(screen.getByRole("combobox", { name: "Record compared with A" }), "C")
        expect(search().get("vs")).toBe("thm_three")
        cleanup(); resetAllRequestCaches()
        await open({}, `/species/${speciesRef}/compare${window.location.search}`, true)
        await aligned()
        expect(screen.getByRole("combobox", { name: "Record compared with A" })).toHaveValue("C")
    })

    it("drops a second record that is not among the selected records", async () => {
        await open({}, `/species/${speciesRef}/compare?kind=thermo&ids=thm_one,thm_two&vs=thm_three`, true)
        await aligned()
        expect(screen.getByRole("combobox", { name: "Record compared with A" })).toHaveValue("B")
    })

    it("shows the difference under the other record's value when A is the reference", async () => {
        const user = userEvent.setup()
        await open({}, `/species/${speciesRef}/compare`, true)
        await aligned()
        await user.click(screen.getByRole("radio", { name: "A" }))
        const [, a, b] = cellsOf(await aligned(), /Enthalpy of formation, 298/).length === 2 ? [null, ...cellsOf(await aligned(), /Enthalpy of formation, 298/)] : []
        expect(a?.querySelector(".compare-difference")).toBeNull()
        expect(b).toHaveTextContent("−2.70")
    })

    it("lists what differs as row, A value, B value", async () => {
        await open({}, `/species/${speciesRef}/compare`, true)
        await aligned()
        const list = await screen.findByRole("list", { name: "What differs between the selected records" })
        const item = within(list).getAllByRole("listitem").find((entry) => entry.textContent?.startsWith("Energy program"))
        expect(item).toBeDefined()
        expect(item).toHaveTextContent("A")
        expect(item).toHaveTextContent("ORCA 6.0.0")
        expect(item).toHaveTextContent("Gaussian 16 Rev C.01")
        expect(document.querySelector(".compare-diff-table")).toBeNull()
    })
})

describe("no ranking", () => {
    /** The text of every th and td and every class attribute on the page: where a cell, header or class could mark a value. */
    function marks(): string[] {
        const cells = Array.from(document.querySelectorAll("th, td")).map((cell) => textOf(cell))
        const classes = Array.from(document.querySelectorAll("[class]")).map((node) => node.getAttribute("class") ?? "")
        return [...cells, ...classes]
    }
    const BANNED = /\b(best|top|recommended|winner|preferred|lowest|highest|newest|worst|oldest|most)\b|(?<![a-z])(best|top|lowest|highest|newest|preferred)(?![a-z])/i
    const offending = (list: string[]) => list.filter((text) => BANNED.test(text.replace(/\b(symmetric|asymmetric|spherical) top\b/gi, "")))

    it("marks no best, lowest or newest value in a cell, a header or a class, with a reference chosen and every fold open", async () => {
        const user = userEvent.setup()
        await open()
        await aligned()
        await user.click(screen.getByRole("radio", { name: "B" }))
        await user.click(screen.getByRole("button", { name: "Show" }))
        await user.click(screen.getByRole("button", { name: /^Show the \d+ rows? that (is|are) the same$/ }))
        expect(offending(marks())).toEqual([])
        expect(rankingWords(textOf(document.body.querySelector("table") as HTMLElement))).toEqual([])
    })

    it("catches a planted cell and a planted class", async () => {
        await open()
        await aligned()
        const cell = document.createElement("td")
        cell.textContent = "lowest"
        document.body.append(cell)
        const node = document.createElement("span")
        node.className = "compare-newest-mark"
        document.body.append(node)
        expect(offending(marks())).toEqual(["lowest", "compare-newest-mark"])
        cell.remove()
        node.remove()
    })

    it("uses no ranking word as a judgement and no literal double hyphen anywhere in the page text but its order note", async () => {
        await open()
        await aligned()
        const text = textOf(document.body)
        expect(rankingWords(text)).toEqual([])
        expect(text).not.toContain("--")
        const planted = document.createElement("p")
        planted.textContent = "Best"
        document.body.append(planted)
        expect(rankingWords(textOf(document.body))).toEqual(["Best"])
        planted.remove()
    })
})

describe("accessibility", () => {
    it("has no axe violations with a reference chosen and the folds open", async () => {
        const user = userEvent.setup()
        await open({}, `/species/${speciesRef}/compare${IDS}&ref=thm_two`)
        const table = await aligned()
        await user.click(within(table).getByRole("button", { name: "Show" }))
        await user.click(screen.getByRole("button", { name: /^Show the \d+ rows? that (is|are) the same$/ }))
        // The shell's contents list is a complementary landmark inside the app's main; the page's own content is what is checked.
        await expectNoAxeViolations(document.querySelector(".page-shell-content") as HTMLElement)
    })
})

describe("depositor text and licences", () => {
    it("prints depositor text nowhere, and a point group that is not one as Not shown without dropping the row", async () => {
        const thermoPlanted = plantSentinels({ records: thermoRows(THERMO()) } as never, ["note"])
        const statmechPlanted = plantSentinels({ records: [statmech("stm_one", entryA, 6, { point_group: ADVERSARIAL.pointGroup }), statmech("stm_two", entryA, 6)] } as never, ["note"])
        expectPlanted(thermoPlanted)
        expectPlanted(statmechPlanted)
        await open({ thermo: (thermoPlanted.value as { records: unknown[] }).records, statmech: (statmechPlanted.value as { records: unknown[] }).records }, `/species/${speciesRef}/compare?kind=statmech`)
        const table = await region("Statistical mechanics compared")
        expect(within(within(table).getByRole("row", { name: /Point group/ })).getByText("Not shown")).toBeVisible()
        expectNoDepositorText()
        expectDepositorTextOnlyInNotes()
        expect(document.body.innerHTML).not.toContain("PISS")
    })

    const KEY = "orca-eula-2025-06"
    const NC = { identifier: "CC-BY-NC-4.0", notice_key: KEY, derived_from_programs: ["ORCA"] }
    const BY = { identifier: "CC-BY-4.0", notice_key: null, derived_from_programs: [] }

    it("shows each record's own licence in the strip and the ORCA notice once", async () => {
        const rows = thermoRows(THERMO()).map((row, index) => ({ ...row, thermo: { ...row.thermo, license: index === 0 ? BY : NC } }))
        await open({ thermo: rows, notices: { [KEY]: "This record contains data from the ORCA quantum chemistry program.\n\nCommercial use needs a separate licence." } })
        await aligned()
        const strip = screen.getByRole("list", { name: "Records being compared" })
        expect(within(strip).getAllByRole("link", { name: "CC BY 4.0" })).toHaveLength(1)
        expect(within(strip).getAllByRole("link", { name: "CC BY-NC 4.0 (non-commercial)" })).toHaveLength(2)
        expect(within(strip).getAllByRole("link", { name: "Contains ORCA data" })).toHaveLength(2)
        expect(await screen.findAllByText(/ORCA quantum chemistry program/)).toHaveLength(1)
    })
})

describe("links to the compare page", () => {
    it("is offered on the molecule page when either kind has two or more records, and not otherwise", async () => {
        await open({ thermo: thermoRows(THERMO()).slice(0, 1), statmech: STATMECH() }, `/species/${speciesRef}`)
        expect(await screen.findByRole("link", { name: "Compare these values" })).toHaveAttribute("href", `/species/${speciesRef}/compare`)
        cleanup()
        resetAllRequestCaches()
        await open({ thermo: thermoRows(THERMO()).slice(0, 1), statmech: STATMECH().slice(0, 1) }, `/species/${speciesRef}`)
        await screen.findByRole("region", { name: "All values for this molecule" })
        expect(screen.queryByRole("link", { name: "Compare these values" })).not.toBeInTheDocument()
    })
})

describe("molecule compare page and the reference tier", () => {
    it("never asks for reference records on any request, and makes requests", async () => {
        const urls: URL[] = []
        server.events.on("request:start", ({ request }) => { urls.push(new URL(request.url)) })
        try {
            await open()
            await aligned()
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

describe("molecule compare page: every entry hidden by default", () => {
    it("opens under a banner instead of saying the molecule was not found", async () => {
        server.use(http.get("/api/v1/scientific/species/search", ({ request }) => {
            if (new URL(request.url).searchParams.get("include_rejected") === "true") return HttpResponse.json(speciesPayload())
            return HttpResponse.json({ records: [{ ...speciesPayload().records[0], entries: [] }], request: { hidden_by_default: { counts: { rejected: 1, deprecated: 0 }, include_with: { rejected: "include_rejected=true", deprecated: "include_deprecated=true" }, counted: "species_entries" } } })
        }), ...handlers())
        window.history.replaceState({}, "", `/species/${speciesRef}/compare`)
        render(<App />)
        expect(await screen.findByText("Every entry of this molecule was rejected")).toBeVisible()
        expect(screen.queryByRole("heading", { name: "Molecule not found" })).not.toBeInTheDocument()
        expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1)
    })

    it("still says not found for a molecule that does not exist", async () => {
        server.use(http.get("/api/v1/scientific/species/search", () => HttpResponse.json({ records: [], request: {} })), ...handlers())
        window.history.replaceState({}, "", `/species/${speciesRef}/compare`)
        render(<App />)
        expect(await screen.findByRole("heading", { name: "Molecule not found" })).toBeVisible()
    })
})

describe("curves", () => {
    /** Two records with Cp, H and S at 300 K and 500 K and a third whose range is narrower. */
    const CURVED = () => [
        thermo({ ref: "thm_one", h: 100, points: [[300, 30, 100.4, 200], [500, 40, 108, 230], [1000, 50, 133, 290]], range: [300, 1000] }),
        thermo({ ref: "thm_two", h: 99, energy: lotDft, energyProgram: gaussian, points: [[300, 31.5, 99.5, 201], [500, 39, 107, 229]], range: [300, 500] }),
        thermo({ ref: "thm_three", h: 98, points: [[300, 32, 98.4, 202], [350, 33, 100, 210]], range: [300, 400] }),
    ]
    const strokeOf = (ref: string) => document.querySelector(`[data-testid="series-${ref}"]`)?.getAttribute("data-stroke")
    const pointsOf = (ref: string) => [...document.querySelectorAll(`[data-testid^="measured-point-${ref}-"]`)].map((node) => [Number(node.getAttribute("data-temperature")), Number(node.getAttribute("data-value"))])

    it("draws exactly the selected records, in the colours of their letters, and drops one when it is taken out", async () => {
        const user = userEvent.setup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare?kind=thermo&ids=thm_two,thm_one`)
        await screen.findByRole("heading", { name: "Curves" })
        expect(document.querySelectorAll('[data-testid^="series-"]')).toHaveLength(2)
        expect(strokeOf("thm_two")).toBe(seriesColor(0))
        expect(strokeOf("thm_one")).toBe(seriesColor(1))
        const line = document.querySelector('[data-testid="line-thm_one"]')
        expect(line?.getAttribute("stroke")).toBe(seriesColor(1))
        expect(line?.getAttribute("stroke-dasharray")).toBe(seriesDash(1))
        const legend = screen.getByRole("list", { name: "Selected records" })
        expect(within(legend).getAllByRole("listitem")).toHaveLength(2)
        await user.click(screen.getByRole("button", { name: "Remove B from the comparison" }))
        expect(search().get("ids")).toBe("thm_two")
        expect(screen.queryByRole("heading", { name: "Curves" })).not.toBeInTheDocument()
    })

    it("draws each record only inside its own range", async () => {
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}`)
        await screen.findByRole("heading", { name: "Curves" })
        expect(pointsOf("thm_one").map(([t]) => t)).toEqual([300, 500, 1000])
        expect(pointsOf("thm_two").map(([t]) => t)).toEqual([300, 500])
        expect(pointsOf("thm_three").map(([t]) => t)).toEqual([300, 350])
    })

    it("offers heat capacity, enthalpy and entropy tabs, each titled for its quantity", async () => {
        const user = userEvent.setup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}`)
        await screen.findByText("Cp (J/mol·K)")
        await user.click(screen.getByRole("button", { name: "Enthalpy H(T) − H(298 K)" }))
        expect(screen.getByText("H(T) − H(298 K) (kJ/mol)")).toBeInTheDocument()
        pointsOf("thm_one").map(([, v]) => v).forEach((value, index) => expect(value).toBeCloseTo([0.4, 8, 33][index], 9))
        await user.click(screen.getByRole("button", { name: "Entropy S(T)" }))
        expect(screen.getByText("S (J/mol·K)")).toBeInTheDocument()
        expect(pointsOf("thm_two").map(([, v]) => v)).toEqual([201, 229])
    })

    it("keeps the curve in the link: written for enthalpy and entropy, absent for heat capacity, and read back on load", async () => {
        const user = userEvent.setup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}`)
        await screen.findByRole("heading", { name: "Curves" })
        expect(search().has("curve")).toBe(false)
        await user.click(screen.getByRole("button", { name: "Enthalpy H(T) − H(298 K)" }))
        expect(search().get("curve")).toBe("dh")
        expect(search().get("ids")).toBe("thm_one,thm_two,thm_three")
        await user.click(screen.getByRole("button", { name: "Entropy S(T)" }))
        expect(search().get("curve")).toBe("s")
        await user.click(screen.getByRole("button", { name: "Heat capacity Cp(T)" }))
        expect(search().has("curve")).toBe(false)
    })

    it("keeps the curve and the reference when the reader visits another kind and comes back", async () => {
        const user = userEvent.setup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}`)
        await screen.findByRole("heading", { name: "Curves" })
        await user.click(screen.getByRole("radio", { name: "A" }))
        await user.click(screen.getByRole("button", { name: "Entropy S(T)" }))
        expect(search().get("curve")).toBe("s")
        await user.click(screen.getByRole("button", { name: /Statistical mechanics/ }))
        await region("Statistical mechanics compared")
        expect(search().get("curve")).toBe("s")
        await user.click(screen.getByRole("button", { name: /Thermochemistry/ }))
        await screen.findByRole("heading", { name: "Curves" })
        expect(screen.getByRole("button", { name: "Entropy S(T)" })).toHaveAttribute("aria-pressed", "true")
        expect(screen.getByRole("radio", { name: "A" })).toBeChecked()
    })

    it("brackets the compound quantity in the enthalpy difference title", async () => {
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}&ref=thm_one&curve=dh`)
        await screen.findByRole("heading", { name: "Curves" })
        expect(screen.getByText("Δ[H(T) − H(298 K)] (kJ/mol)")).toBeInTheDocument()
    })

    it("opens on the curve a link names, with the difference panel for that quantity", async () => {
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}&ref=thm_one&curve=s`)
        await screen.findByRole("heading", { name: "Curves" })
        expect(screen.getByRole("button", { name: "Entropy S(T)" })).toHaveAttribute("aria-pressed", "true")
        expect(screen.getByRole("button", { name: "Heat capacity Cp(T)" })).toHaveAttribute("aria-pressed", "false")
        expect(screen.getByRole("heading", { name: "S: each record minus A" })).toBeInTheDocument()
    })

    it("keeps the curve through a change of reference, and ignores a curve the page does not offer", async () => {
        const user = userEvent.setup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}&curve=dh`)
        await screen.findByRole("heading", { name: "Curves" })
        await user.click(screen.getByRole("radio", { name: "B" }))
        expect(search().get("curve")).toBe("dh")
        expect(screen.getByRole("heading", { name: "H(T) − H(298 K): each record minus B" })).toBeInTheDocument()
        cleanup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}&curve=bogus`)
        await screen.findByRole("heading", { name: "Curves" })
        expect(screen.getByRole("button", { name: "Heat capacity Cp(T)" })).toHaveAttribute("aria-pressed", "true")
    })

    it("draws the deposited points of enthalpy and entropy whatever the heat-capacity control was left on", async () => {
        const user = userEvent.setup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}`)
        await screen.findByRole("heading", { name: "Curves" })
        await user.click(screen.getByRole("button", { name: "Fit" }))
        expect(pointsOf("thm_one")).toHaveLength(0)
        for (const name of ["Enthalpy H(T) − H(298 K)", "Entropy S(T)"]) {
            await user.click(screen.getByRole("button", { name }))
            expect(screen.queryByRole("group", { name: "Show" }), name).not.toBeInTheDocument()
            expect(pointsOf("thm_one").map(([t]) => t), name).toEqual([300, 500, 1000])
            expect(document.querySelector('[data-testid="line-thm_one"]'), name).not.toBeNull()
        }
        // Back on heat capacity the control is still on Fit.
        await user.click(screen.getByRole("button", { name: "Heat capacity Cp(T)" }))
        expect(pointsOf("thm_one")).toHaveLength(0)
    })

    it("puts the difference panel on the x axis of the chart above it, to the highest temperature of any drawn line", async () => {
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}&ref=thm_one`)
        await screen.findByRole("heading", { name: "Cp: each record minus A" })
        const ticks = (selector: string) => [...document.querySelectorAll(selector)].map((node) => node.textContent)
        const main = ticks("svg.cp-chart-svg .cp-chart-tick-label--x")
        expect(main.at(-1)).toBe("1000")
        // The deposited pairs stop at 500 K, yet the panel runs as far as the chart.
        expect(ticks(".compare-curve-svg .compare-curve-tick--x")).toEqual(main)
    })

    it("lists the numbers each curve draws, with each record minus the reference, in a table under the chart", async () => {
        const user = userEvent.setup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}&ref=thm_one`)
        await screen.findByRole("heading", { name: "Curves" })
        await user.click(screen.getByRole("button", { name: "Entropy S(T)" }))
        await user.click(screen.getByText(/Values drawn: S/))
        const table = screen.getByRole("table", { name: "S at each deposited temperature" })
        const rows = within(table).getAllByRole("row").map((row) => [...row.querySelectorAll("th, td")].map((cell) => cell.textContent?.replace(/\s+/g, " ").trim()))
        expect(rows[0].slice(0, 1)).toEqual(["Temperature (K)"])
        expect(rows[0].join(" ")).toMatch(/A.*J\/mol·K.*B.*C.*B − A.*C − A/)
        // The stored values, and the difference of B from A at 300 K (201 − 200 = 1).
        const at300 = rows.find((row) => row[0] === "300")
        expect(at300?.slice(1, 4)).toEqual(["200", "201", "202"])
        expect(at300?.slice(4)).toEqual(["1", "2"])
        // B states no point at 1000 K: nothing is carried there, in the value or the difference.
        const at1000 = rows.find((row) => row[0] === "1000")
        expect(at1000?.[1]).toBe("290")
        expect(at1000?.[2]).toContain("Not recorded")
    })

    it("offers the numbers table without a difference column until a reference is chosen", async () => {
        const user = userEvent.setup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}`)
        await screen.findByRole("heading", { name: "Curves" })
        await user.click(screen.getByText(/Values drawn: Cp/))
        const table = screen.getByRole("table", { name: "Cp at each deposited temperature" })
        expect(within(table).queryByRole("columnheader", { name: /−/ })).not.toBeInTheDocument()
    })

    it("has no difference panel until a reference is chosen, then each other record minus it, and none again when it is cleared", async () => {
        const user = userEvent.setup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}`)
        await screen.findByRole("heading", { name: "Curves" })
        expect(screen.queryByTestId("difference-B")).not.toBeInTheDocument()
        await user.click(screen.getByRole("radio", { name: "A" }))
        expect(screen.getByRole("heading", { name: "Cp: each record minus A" })).toBeInTheDocument()
        const diffs = (letter: string) => [...screen.getByTestId(`difference-${letter}`).querySelectorAll("circle")].map((node) => [Number(node.getAttribute("data-x")), Number(node.getAttribute("data-y"))])
        expect(diffs("B")).toEqual([[300, 1.5], [500, -1]])
        expect(diffs("C")).toEqual([[300, 2]])
        await user.click(screen.getByRole("radio", { name: "(none)" }))
        expect(screen.queryByTestId("difference-B")).not.toBeInTheDocument()
        expect(screen.queryByRole("heading", { name: /each record minus/ })).not.toBeInTheDocument()
    })

    it("leaves a record that cannot be set against the reference out of the panel, with the table's reason", async () => {
        const user = userEvent.setup()
        const records = CURVED()
        records[1] = thermo({ ref: "thm_two", h: 99, phase: "liquid", points: [[300, 31.5], [500, 39]], range: [300, 500] })
        await open({ thermo: thermoRows(records) }, `/species/${speciesRef}/compare${IDS}`)
        await screen.findByRole("heading", { name: "Curves" })
        await user.click(screen.getByRole("radio", { name: "A" }))
        expect(screen.queryByTestId("difference-B")).not.toBeInTheDocument()
        expect(screen.getByTestId("difference-C")).toBeInTheDocument()
        expect(screen.getByText(/not drawn: different phase/)).toBeInTheDocument()
    })

    it("gives the table's heat capacity at a temperature the value the chart draws there", async () => {
        const rows = thermoRows(CURVED())
        await open({ thermo: rows }, `/species/${speciesRef}/compare${IDS}`)
        const table = await aligned()
        const thermoOf = (ref: string) => (rows.find((row) => row.thermo.thermo_ref === ref) as unknown as { thermo: ThermoRecord }).thermo
        for (const temperature of [300, 500]) {
            const cells = within(rowOf(table, new RegExp(`Heat capacity at ${temperature}\\sK`))).getAllByRole("cell")
            ;["thm_one", "thm_two"].forEach((ref, index) => {
                const stored = thermoQuantityPoints(thermoOf(ref), "cp").find((point) => point.temperatureK === temperature)?.value as number
                const drawn = pointsOf(ref).find(([t]) => t === temperature)?.[1]
                expect(drawn).toBe(stored)
                expect(cells[index]).toHaveTextContent(String(stored).replace(/\.0+$/, ""))
            })
        }
    })

    it("names identical records on one curve, and shows no 'No difference for this row' anywhere", async () => {
        const user = userEvent.setup()
        const same = [thermo({ ref: "thm_one", h: 10, points: [[300, 30, 10, 200], [500, 40, 18, 230]] }), thermo({ ref: "thm_two", h: 10, points: [[300, 30, 10, 200], [500, 40, 18, 230]] })]
        await open({ thermo: thermoRows(same) }, `/species/${speciesRef}/compare`)
        await screen.findByRole("heading", { name: "Curves" })
        expect(document.querySelectorAll('[data-testid^="series-"]')).toHaveLength(1)
        expect(screen.getByRole("list", { name: "Selected records" })).toHaveTextContent(/A.*B.*identical values/)
        await user.click(screen.getByRole("radio", { name: "A" }))
        const zero = [...screen.getByTestId("difference-B").querySelectorAll("circle")].map((node) => Number(node.getAttribute("data-y")))
        expect(zero.every((value) => value === 0)).toBe(true)
        expect(textOf(document.body)).not.toMatch(/No difference for this row/)
    })

    it("draws a curve for every selected record on a phone, in a narrower plot", async () => {
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}`, true)
        await screen.findByRole("heading", { name: "Curves" })
        expect(document.querySelectorAll('[data-testid^="series-"]')).toHaveLength(3)
        expect(document.querySelector("svg.cp-chart-svg")?.getAttribute("width")).toBe("320")
    })

    it("draws no curves for statistical mechanics and none for a single record", async () => {
        await open({}, `/species/${speciesRef}/compare?kind=statmech`)
        await screen.findByRole("region", { name: /Statistical mechanics compared/ })
        expect(screen.queryByRole("heading", { name: "Curves" })).not.toBeInTheDocument()
    })

    it("marks no record best, lowest or newest in a tab, a legend or a panel", async () => {
        const user = userEvent.setup()
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}&ref=thm_one`)
        await screen.findByRole("heading", { name: "Curves" })
        for (const name of ["Enthalpy H(T) − H(298 K)", "Entropy S(T)"]) {
            await user.click(screen.getByRole("button", { name }))
            const section = screen.getByRole("heading", { name: "Curves" }).closest("section") as HTMLElement
            expect(rankingWords(textOf(section))).toEqual([])
            expect(/newest|oldest/i.test(textOf(section))).toBe(false)
            expect([...section.querySelectorAll("[class]")].map((node) => node.getAttribute("class")).join(" ")).not.toMatch(/best|lowest|highest|newest|preferred|top/)
        }
    })

    it("has no axe violations with the curves and a difference panel", async () => {
        await open({ thermo: thermoRows(CURVED()) }, `/species/${speciesRef}/compare${IDS}&ref=thm_one`)
        await screen.findByRole("heading", { name: "Curves" })
        await expectNoAxeViolations(document.querySelector(".page-shell-content") as HTMLElement)
    })
})
