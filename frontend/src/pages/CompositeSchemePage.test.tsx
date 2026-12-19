import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest"
import { cleanup, render, screen, within, waitFor } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import CompositeSchemePage from "./CompositeSchemePage"
import { LevelLabelScope } from "../components/LevelLabel"
import { resetAllRequestCaches } from "../api/requestCache"
import { expectNoDepositorText, expectPlanted, plantSentinels } from "../test/depositorSentinel"
import "../design-system.css"
import { titleHasKind } from "../test/routeTitleKinds"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
beforeEach(() => resetAllRequestCaches())
afterEach(() => { server.resetHandlers(); cleanup() })
afterAll(() => server.close())

const ENDPOINT = "/api/v1/scientific/composite-schemes/csch_x"

function page() {
    return render(
        <MemoryRouter initialEntries={["/methods/composite-schemes/csch_x"]}>
            <LevelLabelScope>
                <Routes>
                    <Route path="/methods/composite-schemes/:schemeRef" element={<CompositeSchemePage />} />
                </Routes>
            </LevelLabelScope>
        </MemoryRouter>,
    )
}

const lot = (basis: string, core?: string) => ({
    level_of_theory_ref: `lot_${basis}${core ?? ""}`,
    method: "CCSD(T)",
    basis,
    display: `CCSD(T)/${basis}`,
    core_treatment: core ?? null,
    label: core ? `CCSD(T)/${basis} (core=${core})` : `CCSD(T)/${basis}`,
})

function core(overrides: Record<string, unknown> = {}) {
    return {
        composite_scheme_ref: "csch_x",
        kind: "extrapolation",
        name: "CBS[ref:CCSD(T)/cc-pVQZ + corr:CCSD(T)/cc-pV{T,Q}Z; inverse_power x=3; n=3,4]",
        definition_hash: "h",
        geometry_level_of_theory: null,
        frequency_level_of_theory: null,
        recipe_zpe_scale_factor: null,
        source_literature_ref: null,
        note: null,
        created_at: "2026-10-03T12:00:00",
        ...overrides,
    }
}

function record(body: Record<string, unknown>) {
    return { record: { bound_levels_of_theory: [], terms: [], linear_in_energies: null, ...body } }
}

async function load(body: Record<string, unknown>) {
    server.use(http.get(ENDPOINT, () => HttpResponse.json(record(body))))
    page()
    return screen.findByRole("heading", { level: 1, name: /recipe$/ })
}

const EXTRAPOLATION_TERMS = [
    {
        position: 0, operation: "value", energy_component: "reference", formula: null, exponent: null, linearity: "linear",
        inputs: [{ slot: "value", cardinal_number: null, coefficient: 1, level_of_theory: lot("cc-pVQZ") }],
    },
    {
        position: 1, operation: "extrapolation", energy_component: "correlation", formula: "inverse_power", exponent: 3, linearity: "linear",
        inputs: [
            { slot: "cardinal", cardinal_number: 3, coefficient: -27 / 37, level_of_theory: lot("cc-pVTZ") },
            { slot: "cardinal", cardinal_number: 4, coefficient: 64 / 37, level_of_theory: lot("cc-pVQZ") },
        ],
    },
]

describe("CompositeSchemePage", () => {
    it("titles a user-built recipe from its kind, never the long server label, in the heading and the breadcrumb", async () => {
        const h1 = await load({ composite_scheme: core(), terms: EXTRAPOLATION_TERMS, linear_in_energies: true })
        expect(h1).toHaveTextContent("Basis-set extrapolation recipe")
        await waitFor(() => expect(titleHasKind(document.title, "/methods/composite-schemes/:ref")).toBe(true))
        expect(h1.textContent).not.toContain("CBS[")
        const crumb = screen.getByRole("navigation", { name: "Breadcrumb" })
        expect(crumb.querySelector("[aria-current='page']")?.textContent).toBe("Basis-set extrapolation recipe")
        // The full label stays on the page, beneath the title, in mono.
        const label = screen.getByText(/^CBS\[ref:CCSD\(T\)/)
        expect(label.tagName).toBe("CODE")
    })

    it("titles a named method by its own short name", async () => {
        const h1 = await load({ composite_scheme: core({ kind: "named_method", name: "CBS-QB3" }) })
        expect(h1).toHaveTextContent("CBS-QB3 recipe")
    })

    it("shows each coefficient and the sum, numbers terms from 1, and words the slots as the server defines them", async () => {
        await load({ composite_scheme: core(), terms: EXTRAPOLATION_TERMS, linear_in_energies: true })
        expect(screen.getByRole("heading", { level: 3, name: "Term 1" })).toBeInTheDocument()
        expect(screen.getByRole("heading", { level: 3, name: "Term 2" })).toBeInTheDocument()
        expect(screen.queryByRole("heading", { name: "Term 0" })).not.toBeInTheDocument()
        const inputs = screen.getByRole("table", { name: "Inputs of term 2" })
        expect(within(inputs).getByText("-27/37 (-0.729730)")).toBeInTheDocument()
        expect(within(inputs).getByText("64/37 (1.729730)")).toBeInTheDocument()
        expect(screen.getByText("−27/37 E(TZ) + 64/37 E(QZ)")).toBeInTheDocument()
        expect(screen.getByText("The total is a fixed weighted sum of the input energies.")).toBeInTheDocument()
        expect(screen.getAllByText("α (exponent)").length).toBeGreaterThan(0)
        expect(screen.queryByText("Exponent")).not.toBeInTheDocument()
    })

    it("draws each term's inputs with the shared record table, named by its caption", async () => {
        await load({ composite_scheme: core(), terms: EXTRAPOLATION_TERMS, linear_in_energies: true })
        const inputs = screen.getByRole("table", { name: "Inputs of term 2" })
        expect(inputs).toHaveClass("record-table")
        expect(inputs.querySelector("caption")).toHaveTextContent("Inputs of term 2")
    })

    it("puts the coefficient column right after the input level", async () => {
        await load({ composite_scheme: core(), terms: EXTRAPOLATION_TERMS, linear_in_energies: true })
        const headers = within(screen.getByRole("table", { name: "Inputs of term 2" })).getAllByRole("columnheader").map((h) => h.textContent)
        expect(headers).toEqual(["Input level of theory", "Coefficient", "Slot", "Cardinal number"])
    })

    it("says a non-linear term has no fixed coefficients, and gives none", async () => {
        await load({
            composite_scheme: core(),
            linear_in_energies: false,
            terms: [{
                position: 0, operation: "extrapolation", energy_component: "total", formula: "exponential_three_point", exponent: null,
                linearity: "nonlinear",
                inputs: [2, 3, 4].map((n) => ({ slot: "cardinal", cardinal_number: n, coefficient: null, level_of_theory: lot(`cc-pV${n}Z`) })),
            }],
        })
        expect(screen.getByText("non-linear (three-point exponential), no fixed coefficients")).toBeInTheDocument()
        expect(screen.getAllByText("none, not a fixed weight")).toHaveLength(3)
        expect(screen.queryByText("As a sum")).not.toBeInTheDocument()
        expect(screen.getByText(/not a fixed weighted sum/)).toBeInTheDocument()
    })

    it("tells the all-electron and frozen-core sides of a core-valence difference apart, with high and low sides", async () => {
        await load({
            composite_scheme: core({ kind: "additive", name: "Additive[...]" }),
            linear_in_energies: true,
            terms: [{
                position: 0, operation: "difference", energy_component: "total", formula: null, exponent: null, linearity: "linear",
                inputs: [
                    { slot: "high", cardinal_number: null, coefficient: 1, level_of_theory: lot("cc-pCVTZ", "all_electron") },
                    { slot: "low", cardinal_number: null, coefficient: -1, level_of_theory: lot("cc-pCVTZ", "frozen_core") },
                ],
            }],
        })
        const sum = screen.getByText(/^E\(CCSD\(T\)\/cc-pCVTZ/)
        expect(sum.textContent).toBe("E(CCSD(T)/cc-pCVTZ (core=all_electron)) − E(CCSD(T)/cc-pCVTZ (core=frozen_core))")
        const inputs = screen.getByRole("table", { name: "Inputs of term 1" })
        expect(await within(inputs).findByRole("link", { name: "CCSD(T)/cc-pCVTZ · all electron" })).toBeInTheDocument()
        expect(within(inputs).getByRole("link", { name: "CCSD(T)/cc-pCVTZ · frozen core" })).toBeInTheDocument()
        expect(within(inputs).getByText("high side")).toBeInTheDocument()
        expect(within(inputs).getByText("low side")).toBeInTheDocument()
        expect(within(inputs).queryByText(/larger basis|smaller basis/)).not.toBeInTheDocument()
    })

    it("says a recipe with no terms has none, once", async () => {
        await load({ composite_scheme: core({ kind: "named_method", name: "CBS-QB3" }) })
        expect(screen.getAllByText(/states no terms/)).toHaveLength(1)
    })
})

describe("CompositeSchemePage -- no depositor-typed text", () => {
    it("prints no note on a user-built recipe, while the scheme name (which can carry level-of-theory keywords) is still shown", async () => {
        const planted = plantSentinels({ scheme: core(), terms: EXTRAPOLATION_TERMS }, ["note"])
        expectPlanted(planted)
        server.use(http.get(ENDPOINT, () => HttpResponse.json(record({ composite_scheme: planted.value.scheme, terms: planted.value.terms }))))
        page()
        // The fixture reached the page: the recipe heading rendered.
        expect(await screen.findByRole("heading", { level: 1, name: /recipe$/ })).toBeVisible()

        expectNoDepositorText()
    })
})

describe("CompositeSchemePage -- a TCKDB-written note", () => {
    it("shows the note of a catalogued named method", async () => {
        server.use(http.get(ENDPOINT, () => HttpResponse.json(record({
            composite_scheme: core({ kind: "named_method", name: "CBS-QB3", note: "Defining paper: doi:10.1063/1.478522. Values as catalogued by TCKDB when the row was written." }),
        }))))
        page()
        await screen.findByRole("heading", { level: 1, name: /recipe$/ })
        expect(screen.getByText(/Defining paper: doi:10.1063\/1.478522/)).toBeVisible()
    })
})

describe("CompositeSchemePage -- kind row", () => {
    it("shows the Kind row for a named method", async () => {
        await load({ composite_scheme: core({ kind: "named_method", name: "CBS-QB3" }) })
        expect(screen.getByText("Kind")).toBeVisible()
    })

    it("shows the recipe label and no Kind row for a user-built recipe", async () => {
        await load({ composite_scheme: core(), terms: EXTRAPOLATION_TERMS, linear_in_energies: true })
        expect(screen.queryByText("Kind")).not.toBeInTheDocument()
        expect(screen.getByText("Recipe label")).toBeVisible()
    })
})
