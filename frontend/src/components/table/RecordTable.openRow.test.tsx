import { act, cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import axe from "axe-core"
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import { useEffect } from "react"
import { methodColumn, recordColumn, valueColumn, type FacetDef } from "./columns"
import { listOptions } from "./facetOptions"
import { Announcer } from "../Announcer"
import { RecordTable } from "./RecordTable"

type Row = { id: string; name: string; value: number }

const ROWS: Row[] = [
    { id: "row-a", name: "Record 1", value: 1 },
    { id: "row-b", name: "Record 2", value: 2 },
    { id: "row-c", name: "Record 3", value: 3 },
]

const COLUMNS = [
    recordColumn<Row>({ header: "Record", priority: 1, cell: (row) => row.name }),
    valueColumn<Row>({ id: "value", header: "Value", numeric: true, priority: 1, value: (row) => row.value, cell: (row) => String(row.value) }),
    methodColumn<Row>({
        header: "Method",
        priority: 1,
        cell: (row, context) => (
            <button type="button" id={`${context.detailId}-toggle`} aria-expanded={context.detailOpen} onClick={context.toggleDetail}>Method of {row.name}</button>
        ),
    }),
]

function show(rows: readonly Row[], props: { defaultOpenRow?: string | null; openOnHash?: boolean } = {}, entry = "/") {
    return render(
        <MemoryRouter initialEntries={[entry]}>
            <RecordTable<Row>
                rows={rows}
                columns={COLUMNS}
                rowId={(row) => row.id}
                caption="Rows"
                label="Rows table"
                nameOf={(row) => row.name}
                detail={(row) => <p>Detail of {row.name}</p>}
                {...props}
            />
        </MemoryRouter>,
    )
}

function matchNarrow(narrow: boolean) {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
        matches: narrow && query === "(max-width: 40rem)",
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
        addListener: () => {},
        removeListener: () => {},
        dispatchEvent: () => false,
        onchange: null,
    })) as unknown as typeof window.matchMedia
}

afterEach(() => {
    cleanup()
    delete (window as { matchMedia?: unknown }).matchMedia
})

describe("a row that starts open", () => {
    it("opens the named row's detail on mount, with aria-expanded on its method cell", () => {
        show(ROWS, { defaultOpenRow: "row-b" })
        expect(screen.getByRole("button", { name: "Method of Record 2" })).toHaveAttribute("aria-expanded", "true")
        expect(screen.getByText("Detail of Record 2")).toBeVisible()
        expect(screen.getByRole("button", { name: "Method of Record 1" })).toHaveAttribute("aria-expanded", "false")
        expect(screen.queryByText("Detail of Record 1")).toBeNull()
    })

    it("opens no detail without the prop", () => {
        show(ROWS)
        expect(document.querySelector(".record-table-detail")).toBeNull()
    })

    it("lets the reader close and reopen it", async () => {
        const user = userEvent.setup()
        show(ROWS, { defaultOpenRow: "row-a" })
        await user.click(screen.getByRole("button", { name: "Method of Record 1" }))
        expect(screen.queryByText("Detail of Record 1")).toBeNull()
        await user.click(screen.getByRole("button", { name: "Method of Record 1" }))
        expect(screen.getByText("Detail of Record 1")).toBeVisible()
    })

    it("opens the More panel of the list on a phone, and has no axe violation", async () => {
        matchNarrow(true)
        const { container } = show(ROWS, { defaultOpenRow: "row-c" })
        expect(screen.queryByRole("table")).toBeNull()
        expect(screen.getByRole("button", { name: "More about Record 3" })).toHaveAttribute("aria-expanded", "true")
        expect(screen.getByText("Detail of Record 3")).toBeVisible()
        expect(screen.getByRole("button", { name: "More about Record 1" })).toHaveAttribute("aria-expanded", "false")
        const result = await axe.run(container)
        expect(result.violations).toEqual([])
    })
})

describe("a row opened by the address", () => {
    it("opens the detail of the row the hash names, with openOnHash", () => {
        show(ROWS, { openOnHash: true }, "/#row-b")
        expect(screen.getByRole("button", { name: "Method of Record 2" })).toHaveAttribute("aria-expanded", "true")
        expect(screen.getByText("Detail of Record 2")).toBeVisible()
    })

    it("only scrolls to the row without openOnHash", () => {
        show(ROWS, {}, "/#row-b")
        expect(document.querySelector(".record-table-detail")).toBeNull()
    })

    it("ignores a hash that names no row", () => {
        show(ROWS, { openOnHash: true }, "/#elsewhere")
        expect(document.querySelector(".record-table-detail")).toBeNull()
    })

    it("opens the More panel of the list on a phone", () => {
        matchNarrow(true)
        show(ROWS, { openOnHash: true }, "/#row-c")
        expect(screen.getByRole("button", { name: "More about Record 3" })).toHaveAttribute("aria-expanded", "true")
    })
})

// A link that names a record the filters hide clears them; the clear takes the place of the link's own history entry.
describe("a linked row hidden by the filters", () => {
    const FILTERED: Row[] = [
        { id: "row-a", name: "Record 1", value: 1 },
        { id: "row-b", name: "Record 2", value: 2 },
    ]
    const KIND: FacetDef<Row> = {
        id: "kind",
        label: "Kind",
        chipLabel: "Kind",
        values: (row) => [row.id === "row-a" ? "a" : "b"],
        options: () => listOptions([["a", "Kind A"], ["b", "Kind B"]]),
    }

    // The router's navigate, handed out of the render tree after commit (never assigned during render).
    const router: { navigate: (delta: number) => void } = { navigate: () => undefined }
    const navigateBy = (delta: number) => router.navigate(delta)
    function Probe() {
        const location = useLocation()
        const navigate = useNavigate()
        useEffect(() => {
            router.navigate = (delta) => navigate(delta)
        }, [navigate])
        return <output data-testid="where">{location.pathname}{location.search}{location.hash}</output>
    }

    function showFiltered(entries: string[], index?: number) {
        return render(
            <MemoryRouter initialEntries={entries} initialIndex={index}>
                <Announcer />
                <Probe />
                <RecordTable<Row>
                    rows={FILTERED}
                    columns={COLUMNS}
                    rowId={(row) => row.id}
                    caption="Rows"
                    label="Rows table"
                    tableId="t"
                    facets={[KIND]}
                    complete
                    nameOf={(row) => row.name}
                    detail={(row) => <p>Detail of {row.name}</p>}
                    openOnHash
                />
            </MemoryRouter>,
        )
    }
    const where = () => screen.getByTestId("where").textContent

    it("clears the filters, keeps the link and opens the record", () => {
        showFiltered(["/prev", "/?t.kind=a#row-b"])
        expect(where()).toBe("/#row-b")
        expect(screen.getByText("Detail of Record 2")).toBeVisible()
    })

    it("lets Back leave the entry it cleared, without clearing again", () => {
        showFiltered(["/prev", "/?t.kind=a#row-b"])
        expect(where()).toBe("/#row-b")
        act(() => navigateBy(-1))
        expect(where()).toBe("/prev")
    })

    it("returns to the filtered view after an in-page link, then to the page before it", () => {
        showFiltered(["/prev", "/?t.kind=a", "/?t.kind=a#row-b"], 1)
        expect(where()).toBe("/?t.kind=a")
        act(() => navigateBy(1))
        expect(where()).toBe("/#row-b")
        act(() => navigateBy(-1))
        expect(where()).toBe("/?t.kind=a")
        act(() => navigateBy(-1))
        expect(where()).toBe("/prev")
    })

    it("opens the record again on coming back to its link", async () => {
        const user = userEvent.setup()
        showFiltered(["/", "/#row-b"], 1)
        expect(screen.getByText("Detail of Record 2")).toBeVisible()
        await user.click(screen.getByRole("button", { name: "Method of Record 2" }))
        expect(screen.queryByText("Detail of Record 2")).toBeNull()
        act(() => navigateBy(-1))
        expect(where()).toBe("/")
        act(() => navigateBy(1))
        expect(where()).toBe("/#row-b")
        expect(screen.getByText("Detail of Record 2")).toBeVisible()
    })

    it("says why the filters went and how many records show, in one message", async () => {
        showFiltered(["/?t.kind=a#row-b"])
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 120)) })
        expect(document.querySelector(".announcer")).toHaveTextContent("Filters cleared to show Record 2. All 2 records shown")
    })
})
