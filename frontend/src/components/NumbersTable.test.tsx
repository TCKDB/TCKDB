import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import type { ThermoRecord } from "../api/thermoApi"
import type { LevelOfTheory } from "../api/scientificSchemas"
import { thermoRow } from "../domain/entryNumbers"
import { LocationProbe } from "../test/LocationProbe"
import css from "../record-table.css?raw"
import { NumbersTable } from "./NumbersTable"

afterEach(cleanup)

function row(pressure: number) {
    return thermoRow({
        thermo_ref: "thm_a", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" },
        h298_kj_mol: 10, s298_j_mol_k: 200, enthalpy_reference_kind: "formation_298k", phase: "gas", reference_pressure_bar: pressure, points: [],
    } as unknown as ThermoRecord)
}

function setup(pressure: number) {
    render(
        <MemoryRouter>
            <NumbersTable rows={[row(pressure)]} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} />
        </MemoryRouter>,
    )
}

describe("NumbersTable source lines", () => {
    function named(...refs: string[]) {
        return refs.map((ref, index) => ({ ...row(index + 1), ref }))
    }

    it("names same-kind records by their number so their source links read differently", () => {
        render(
            <MemoryRouter>
                <NumbersTable rows={named("thm_a", "thm_b", "thm_c")} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} />
            </MemoryRouter>,
        )
        expect([...document.querySelectorAll("tbody th[scope=row] .entry-numbers-record")].map((cell) => cell.textContent)).toEqual(["Thermo record 1", "Thermo record 2", "Thermo record 3"])
    })

    it("leaves the only record of its kind unnumbered", () => {
        setup(1)
        expect(document.querySelector("tbody th[scope=row] .entry-numbers-record")?.textContent).toBe("Thermo record")
    })
})

describe("NumbersTable rounding", () => {
    it("shows a reference pressure to 6 significant figures with the stored value as title and one note", () => {
        setup(1.0132500001)
        const shown = screen.getByText("1.01325")
        expect(shown).toHaveAttribute("title", "1.0132500001")
        expect(shown.tagName).toBe("DATA")
        expect(shown).toHaveAttribute("value", "1.0132500001")
        expect(screen.getAllByText("6 significant figures; hover for the stored value.")).toHaveLength(1)
    })

    it("has neither title nor note for a pressure that needs no rounding", () => {
        setup(1.01325)
        expect(screen.getByText("1.01325")).not.toHaveAttribute("title")
        expect(screen.queryByText(/6 significant figures/)).not.toBeInTheDocument()
    })
})

describe("NumbersTable levels and fold line", () => {
    const lot = (ref: string): LevelOfTheory => ({ method: "b3lyp", basis: "def2tzvp", level_of_theory_ref: ref }) as LevelOfTheory
    const record = (extra: Record<string, unknown>) => thermoRow({
        thermo_ref: "thm_x", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" },
        h298_kj_mol: 10, s298_j_mol_k: null, enthalpy_reference_kind: "formation_298k", phase: "gas", points: [],
        ...extra,
    } as unknown as ThermoRecord)
    const show = (rows: ReturnType<typeof record>[], compact = false) => render(
        <MemoryRouter>
            <NumbersTable rows={rows} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} compact={compact} />
        </MemoryRouter>,
    )
    const recorded = { levels: { geometry: lot("lot_a"), frequency: lot("lot_a"), energy: lot("lot_a"), energy_source: "opt" }, provenance: { software_release: { software: "Gaussian", version: "16" } } }

    it("prints one level once, with no roles, when all three stages share it", () => {
        show([record(recorded)])
        expect(document.querySelector(".record-table-method")).toHaveTextContent("b3lyp/def2tzvp")
        expect(document.querySelector(".record-table-method")).not.toHaveTextContent("(geometry")
        expect(document.querySelector(".method-cell-levels")?.textContent).toBe("b3lyp/def2tzvp")
    })

    it("says the stage is not recorded when the levels were copied from provenance, not recorded per stage", () => {
        show([record({ provenance: { level_of_theory: lot("lot_a"), software_release: { software: "Gaussian", version: "16" } } })])
        expect(document.querySelector(".method-cell-levels")).toHaveTextContent("b3lyp/def2tzvp (stage not recorded)")
    })

    it("puts the fitting program and the workflow tool after the separator, never against a level", () => {
        show([record({ ...recorded, provenance: { software_release: { software: "Arkane", version: "4.0.0" }, workflow_tool_release: { workflow_tool: "ARC", version: "1.1.0" } } })])
        expect(document.querySelector(".method-cell-programs")?.textContent).toBe("│ Arkane 4 · ARC 1")
        expect(document.querySelector(".method-cell-levels")).not.toHaveTextContent("Arkane")
    })

    it("says Not recorded in this record for one record, and in any of these records for several", () => {
        show([record(recorded)])
        expect(screen.getByText(/^Not recorded in this record: .*entropy, 298 K/)).toBeVisible()
        cleanup()
        show([record(recorded), { ...record(recorded), ref: "thm_y" }])
        expect(screen.getByText(/^Not recorded in any of these records: .*entropy, 298 K/)).toBeVisible()
    })

    it("scrolls each table inside its own focusable box, with the kind heading outside it", () => {
        show([record(recorded)])
        const box = screen.getByRole("region", { name: "Values table, thermochemistry" })
        expect(box).toHaveClass("entry-numbers-table-box")
        expect(box.querySelector("table")).not.toBeNull()
        expect(box.querySelector("h3, h4")).toBeNull()
        expect(screen.getByRole("heading", { level: 3, name: /Thermochemistry/ })).toBeVisible()
    })

    it("puts the scroll hint above an overflowing table and ties it to the box", () => {
        const original = Object.getOwnPropertyDescriptors(HTMLElement.prototype)
        Object.defineProperty(HTMLElement.prototype, "scrollWidth", { configurable: true, get: () => 900 })
        Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => 300 })
        const observe = globalThis.ResizeObserver
        globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver
        try {
            show([record(recorded)])
            const box = screen.getByRole("region", { name: "Values table, thermochemistry" })
            const hint = screen.getByText("Scroll sideways inside the box to see every column.")
            expect(box).toHaveAccessibleDescription("Scroll sideways inside the box to see every column.")
            expect(hint.compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
        } finally {
            globalThis.ResizeObserver = observe
            if (original.scrollWidth) Object.defineProperty(HTMLElement.prototype, "scrollWidth", original.scrollWidth)
            else delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollWidth
            if (original.clientWidth) Object.defineProperty(HTMLElement.prototype, "clientWidth", original.clientWidth)
            else delete (HTMLElement.prototype as unknown as Record<string, unknown>).clientWidth
        }
    })

    it("heads each kind one level below the section in the compact form", () => {
        show([record(recorded)], true)
        expect(screen.getByRole("heading", { level: 4, name: /Thermochemistry/ })).toBeVisible()
    })
})

describe("NumbersTable absent values", () => {
    const record = (ref: string, extra: Record<string, unknown>) => thermoRow({
        thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" },
        h298_kj_mol: 10, s298_j_mol_k: 200, enthalpy_reference_kind: "formation_298k", phase: "gas", ...extra,
    } as unknown as ThermoRecord)
    const table = (rows: ReturnType<typeof record>[]) => render(
        <MemoryRouter>
            <NumbersTable rows={rows} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} />
        </MemoryRouter>,
    )

    it("draws a muted dash with hidden words for a value the record does not state, and says what the dash means once", () => {
        table([record("thm_a", { reference_pressure_bar: 1 }), record("thm_b", { reference_pressure_bar: null, h298_kj_mol: 11 })])
        const dashes = document.querySelectorAll(".record-table-absent-dash")
        expect(dashes.length).toBeGreaterThan(0)
        for (const dash of dashes) {
            expect(dash).toHaveAttribute("aria-hidden", "true")
            expect(dash.textContent).toBe("–")
            expect(dash.nextElementSibling).toHaveTextContent("Not recorded")
            expect(dash.nextElementSibling).toHaveClass("record-table-visually-hidden")
        }
        expect(screen.getAllByText("A dash (–) means the record does not state the value.")).toHaveLength(1)
        expect(screen.queryAllByText("Not recorded").every((node) => node.classList.contains("record-table-visually-hidden"))).toBe(true)
    })

    it("has no legend when no dash is drawn, and still names a column no record carries once under the table", () => {
        table([record("thm_a", { reference_pressure_bar: 1 }), record("thm_b", { reference_pressure_bar: 2, h298_kj_mol: 11 })])
        expect(document.querySelector(".record-table-absent-dash")).toBeNull()
        expect(screen.queryByText(/A dash/)).toBeNull()
        expect(screen.getByText(/Not recorded in any of these records: .*enthalpy of formation, 0 K/i)).toBeVisible()
    })
})

describe("NumbersTable legend, version groups and the range row", () => {
    const record = (ref: string, extra: Record<string, unknown>) => ({
        ...thermoRow({
            thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" },
            h298_kj_mol: 10, s298_j_mol_k: 200, enthalpy_reference_kind: "formation_298k", phase: "gas", ...extra,
        } as unknown as ThermoRecord),
        entryRef: "spe_a",
    })
    const table = (rows: ReturnType<typeof record>[], entry = "/") => render(
        <MemoryRouter initialEntries={[entry]}>
            <NumbersTable
                rows={rows} caption="Values" label="Values table" groupLabels={new Map()}
                hrefs={() => ({ to: null, entryPath: null })} tableIds={{ thermo: "thermo" }} listComplete={{ thermo: true }}
                version={(row) => <a href={`/species-entries/${row.entryRef}`}>Version 1</a>}
                versionName={() => "Version 1"}
            />
        </MemoryRouter>,
    )
    const dashed = [record("thm_a", { reference_pressure_bar: 1 }), record("thm_b", { reference_pressure_bar: null, h298_kj_mol: 11 })]

    it("says what a dash means only while a row that draws one is shown", () => {
        table(dashed)
        expect(screen.getByText(/A dash \(–\) means/)).toBeVisible()
        cleanup()
        table(dashed, "/?thermo.h298f=..10.5")
        expect(document.querySelector(".record-table-absent-dash")).toBeNull()
        expect(screen.queryByText(/A dash/)).toBeNull()
        cleanup()
        table(dashed, "/?thermo.h298f=500..")
        expect(document.querySelectorAll("tbody tr[id]")).toHaveLength(0)
        expect(screen.queryByText(/A dash/)).toBeNull()
    })

    it("heads a version group with the version's name as text, not a link inside the toggle", () => {
        table(dashed, "/?thermo.group=version")
        const toggle = document.querySelector("button.record-table-group-toggle") as HTMLElement
        expect(toggle).toHaveTextContent("Version 1 · 2 records")
        expect(toggle.querySelector("a, button")).toBeNull()
    })

    it("ends a range's last number in the pad that lines its decimal point up with the column's", () => {
        table([record("thm_a", { reference_pressure_bar: 1 }), record("thm_b", { reference_pressure_bar: 2.25 }), record("thm_c", { reference_pressure_bar: 3.5 })], "/?thermo.group=energy")
        const ranges = [...document.querySelectorAll("tr.record-table-group-range .record-table-range-values")]
        const withPad = ranges.find((cell) => cell.textContent?.includes("1 to 3.5"))
        expect(withPad).toBeDefined()
        expect(withPad?.querySelector(".record-table-num-pad")).toHaveStyle("--pad: 1")
    })
})

describe("NumbersTable phone width", () => {
    it("makes the scroll box the containing block of the hidden words, so a dash far to the right cannot widen the page", () => {
        expect(css).toMatch(/\.record-table-box\s*\{[^}]*position:\s*relative/)
        expect(css).toMatch(/\.record-table-visually-hidden\s*\{[^}]*position:\s*absolute/)
    })
})

describe("NumbersTable unit switch", () => {
    const record = (ref: string, h: number, extra: Record<string, unknown> = {}) => thermoRow({
        thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" },
        h298_kj_mol: h, h298_uncertainty_kj_mol: 4.184, s298_j_mol_k: 200.5, enthalpy_reference_kind: "formation_298k", phase: "gas", ...extra,
    } as unknown as ThermoRecord)
    const table = (entry = "/") => render(
        <MemoryRouter initialEntries={[entry]}>
            <NumbersTable
                rows={[record("thm_a", 143.9), record("thm_b", 100)]} caption="Values" label="Values table" groupLabels={new Map()}
                hrefs={() => ({ to: null, entryPath: null })} tableIds={{ thermo: "thermo" }} listComplete={{ thermo: true }}
            />
            <LocationProbe />
        </MemoryRouter>,
    )
    const heads = () => Array.from(document.querySelectorAll("thead th")).map((head) => head.textContent ?? "")

    it("shows kJ/mol and J/mol·K until kcal is chosen, then converts values, spread and headers from the stored numbers", async () => {
        const user = userEvent.setup()
        table()
        expect(heads().some((text) => text.includes("(kJ/mol)"))).toBe(true)
        expect(screen.getByText("143.90 ± 4.18")).toBeVisible()
        expect(screen.queryByText(/Converted from/)).toBeNull()
        await user.click(screen.getByRole("radio", { name: "kcal/mol, cal/mol·K" }))
        expect(search()).toBe("?thermo.unit=kcal")
        expect(heads().some((text) => text.includes("(kcal/mol)"))).toBe(true)
        expect(heads().some((text) => text.includes("(cal/mol·K)"))).toBe(true)
        expect(screen.getByText("34.39 ± 1.00")).toBeVisible()
        expect(screen.getAllByText("47.92")).toHaveLength(2)
        expect(screen.getByText("Converted from kJ/mol and J/mol·K for display; each record's details give the deposited values.")).toBeVisible()
        await user.click(screen.getByRole("radio", { name: "kJ/mol, J/mol·K" }))
        expect(search()).toBe("")
    })

    it("keeps the deposited values at full precision in the details of a converted row", async () => {
        const user = userEvent.setup()
        table("/?thermo.unit=kcal")
        await user.click(screen.getByRole("button", { name: /^Method of Thermo record 1:/ }))
        const list = (document.querySelector(".record-table-deposited") as HTMLElement)
        expect(within(list).getByText(/Enthalpy of formation, 298 K: 143.9 ± 4.184 kJ\/mol/)).toBeVisible()
        expect(within(list).getByText(/Entropy, 298 K: 200.5 J\/mol·K/)).toBeVisible()
    })

    it("filters in the stored unit while the inputs and chip read in the displayed one", async () => {
        const user = userEvent.setup()
        table("/?thermo.unit=kcal&thermo.h298f=..100")
        expect(document.querySelector(".record-table-summary")).toHaveTextContent("Enthalpy of formation, 298 K: at most 23.9006 kcal/mol")
        expect(document.querySelectorAll("tbody tr[id]")).toHaveLength(1)
        await user.click(screen.getByRole("button", { name: /^More filters/ }))
        const group = screen.getByRole("group", { name: "Enthalpy of formation, 298 K (kcal/mol)" })
        await user.clear(within(group).getByLabelText("To"))
        await user.type(within(group).getByLabelText("To"), "50")
        expect(search()).toBe("?thermo.h298f=..209.2&thermo.unit=kcal")
        expect(document.querySelectorAll("tbody tr[id]")).toHaveLength(2)
    })

    it("offers no unit choice in the compact form, or for a kind with nothing to convert", () => {
        render(
            <MemoryRouter>
                <NumbersTable compact rows={[record("thm_a", 1)]} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} />
            </MemoryRouter>,
        )
        expect(screen.queryByRole("radio", { name: /kcal/ })).toBeNull()
    })
})

const search = () => screen.getByTestId("location-search").textContent

describe("NumbersTable review mark in the short form", () => {
    afterEach(() => { Reflect.deleteProperty(window, "localStorage") })

    function shortForm() {
        render(
            <MemoryRouter>
                <NumbersTable compact rows={[row(1)]} caption="Values" label="Values table" groupLabels={new Map()} hrefs={() => ({ to: null, entryPath: null })} />
            </MemoryRouter>,
        )
    }

    it("shows the status as a mark with a legend when the reader's density is compact, and as a chip otherwise", () => {
        const store = new Map<string, string>([["tckdb.table-density", "compact"]])
        Object.defineProperty(window, "localStorage", {
            value: { getItem: (key: string) => store.get(key) ?? null, setItem: (key: string, value: string) => { store.set(key, value) } },
            configurable: true,
        })
        shortForm()
        expect(document.querySelector("tbody th .review-mark")).toHaveAttribute("data-status", "not_reviewed")
        expect(document.querySelector("tbody th .review-chip")).toBeNull()
        expect(document.querySelector(".record-table-legend")).toHaveTextContent("Review status:not reviewed")
        cleanup()
        store.set("tckdb.table-density", "comfortable")
        shortForm()
        expect(document.querySelector("tbody th .review-chip")).not.toBeNull()
        expect(document.querySelector(".record-table-legend")).toBeNull()
    })
})
