import { renderHook, waitFor } from "@testing-library/react"
import type { ReactNode } from "react"
import { MemoryRouter } from "react-router-dom"
import { describe, expect, it, vi } from "vitest"
import type { AllPages, WalkControl } from "../api/entryNumbersApi"
import type { LevelOfTheory } from "../api/scientificSchemas"
import type { MethodSummary } from "../domain/methodSummary"
import type { FilterableRow } from "../components/table/serverFilters"
import { useServerFilteredWalk } from "./useServerFilteredWalk"

const lot = { method: "ccsdt", basis: "ccpvtz", level_of_theory_ref: "lot_e1", display: "ccsdt/ccpvtz" } as LevelOfTheory
const row: FilterableRow = {
    method: { roles: [{ role: "energy", level: lot, program: null, programState: "not_on_record" }], fitting: null, tool: null, composite: null, levelsFromProvenance: false, energySource: null, style: "stages" } as MethodSummary,
}
const pages = (capped: boolean, total = capped ? 2000 : 3): AllPages<FilterableRow> => ({
    records: [row], total, capped, sort: null, hiddenByDefault: null, referenceNotShown: false, licenseNotices: {},
})
const ALL = new Set(["level_of_theory_ref", "software", "workflow_tool", "min_review_status"])
const FACETS = ["status", "level", "program", "fitting", "tool", "version"]

type Load = (ref: string, control: WalkControl) => Promise<AllPages<FilterableRow>>
const loader = (answer: () => Promise<AllPages<FilterableRow>>) => vi.fn<Load>(answer)

function wrapper(search: string) {
    return ({ children }: { children: ReactNode }) => <MemoryRouter initialEntries={[`/${search}`]}>{children}</MemoryRouter>
}

function run(capped: boolean, search: string, load: (ref: string, control: WalkControl) => Promise<AllPages<FilterableRow>>) {
    const first = pages(capped)
    return renderHook(() => useServerFilteredWalk<FilterableRow>({
        ref: "spe_1", tableId: "thermo", facets: FACETS, unfiltered: first, rows: first.records, load, accepts: ALL,
    }), { wrapper: wrapper(search) })
}

describe("useServerFilteredWalk", () => {
    it("walks the list again with the filters when the first walk was capped", async () => {
        const load = loader(async () => pages(false, 40))
        const { result } = run(true, "?thermo.status=approved", load)
        await waitFor(() => expect(result.current.list.total).toBe(40))
        expect(load).toHaveBeenCalledTimes(1)
        expect(load.mock.calls[0][0]).toBe("spe_1?min_review_status=approved")
        expect(result.current.server).toEqual({ total: 2000, localOnly: [] })
    })

    it("names the filters the server was not asked, so the note can say they cover the loaded rows only", async () => {
        const load = loader(async () => pages(false, 40))
        const { result } = run(true, "?thermo.status=approved&thermo.version=1.0", load)
        await waitFor(() => expect(result.current.list.total).toBe(40))
        expect(result.current.server).toEqual({ total: 2000, localOnly: ["version"] })
        expect(result.current.keptLocal).toEqual(["version"])
    })

    it("keeps the unfiltered rows, and claims no server search, until the answer is in or if it fails", async () => {
        const load = loader(async () => { throw new Error("down") })
        const { result } = run(true, "?thermo.status=approved", load)
        await waitFor(() => expect(load).toHaveBeenCalledTimes(1))
        expect(result.current.server).toBeUndefined()
        expect(result.current.list.total).toBe(2000)
    })

    it("asks nothing more when the list came whole, and offers no note", () => {
        const load = loader(async () => pages(false))
        const { result } = run(false, "?thermo.status=approved", load)
        expect(load).not.toHaveBeenCalled()
        expect(result.current.server).toBeUndefined()
        expect(result.current.list.total).toBe(3)
    })

    it("asks nothing more when no filter can be sent, and offers no note", () => {
        const load = loader(async () => pages(false))
        const { result } = run(true, "?thermo.status=not_reviewed", load)
        expect(load).not.toHaveBeenCalled()
        expect(result.current.server).toBeUndefined()
        expect(result.current.keptLocal).toEqual(["status"])
    })

    it("asks nothing more when nothing is filtered", () => {
        const load = loader(async () => pages(false))
        run(true, "", load)
        expect(load).not.toHaveBeenCalled()
    })
})
