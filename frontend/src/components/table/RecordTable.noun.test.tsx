import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import { recordColumn, valueColumn, type FacetDef, type GroupingDef } from "./columns"
import { RecordTable } from "./RecordTable"

afterEach(cleanup)

type Row = { id: string; kind: string; value: number; same: string }

const ROWS: Row[] = [
    { id: "a", kind: "sp", value: 1, same: "x" },
    { id: "b", kind: "sp", value: 2, same: "x" },
    { id: "c", kind: "opt", value: 3, same: "y" },
]
const NOUN = { one: "calculation", many: "calculations" }
const FACETS: FacetDef<Row>[] = [{
    id: "kind", label: "Kind", chipLabel: "Kind", values: (row) => [row.kind],
    options: (rows) => [...new Set(rows.map((row) => row.kind))].map((kind) => ({ id: kind, tokens: [kind], label: kind })),
}]
const GROUPINGS: GroupingDef<Row>[] = [{ id: "kind", label: "Kind", key: (row) => row.kind, heading: (rows) => rows[0].kind, summary: (rows) => `sum ${rows.reduce((total, row) => total + row.value, 0)}` }]

function show({ start = "/", noun, groupRange, complete = true }: { start?: string; noun?: typeof NOUN; groupRange?: false; complete?: boolean } = {}) {
    return render(
        <MemoryRouter initialEntries={[start]}>
            <RecordTable<Row>
                rows={ROWS}
                columns={[
                    recordColumn<Row>({ header: "Name", priority: 1, cell: (row) => row.id }),
                    valueColumn<Row>({ id: "value", header: "Value", numeric: true, value: (row) => row.value, shown: (row) => ({ text: String(row.value) }), ...(groupRange === false && { groupRange }), cell: (row) => String(row.value) }),
                ]}
                rowId={(row) => `row-${row.id}`}
                caption="Rows"
                label="Rows table"
                tableId="t"
                facets={FACETS}
                groupings={GROUPINGS}
                identity={(row) => row.same}
                views
                complete={complete}
                noun={noun}
            />
        </MemoryRouter>,
    )
}

describe("the noun of a table", () => {
    it("says records unless the page names another noun", () => {
        show({ start: "/?t.kind=sp&t.group=kind" })
        expect(screen.getByText("Showing 2 of 3 records")).toBeVisible()
        expect(screen.getByRole("button", { name: "2 identical records" })).toBeVisible()
        expect(screen.getByText(/· 2 records/)).toBeVisible()
    })

    it("says the page's noun in the summary, the group count, the identical row and the empty note", () => {
        show({ noun: NOUN, start: "/?t.kind=sp&t.group=kind" })
        expect(screen.getByText("Showing 2 of 3 calculations")).toBeVisible()
        expect(screen.getByRole("button", { name: "2 identical calculations" })).toBeVisible()
        expect(screen.getByText(/· 2 calculations/)).toBeVisible()
        expect(document.body.textContent).toContain("Identical calculations have the same values")
        expect(document.body.textContent).not.toMatch(/records/)
    })

    it("says no calculation matches, and announces the count of calculations", async () => {
        const user = userEvent.setup()
        show({ noun: NOUN, start: "/?t.kind=nothing", complete: false })
        expect(screen.getByText("No calculation matches these filters.")).toBeVisible()
        await user.click(screen.getAllByRole("button", { name: "Clear all" })[0])
        expect(screen.queryByText(/No calculation matches/)).toBeNull()
    })
})

describe("the range of a group", () => {
    it("is drawn under a group of two or more records by default", () => {
        show({ start: "/?t.group=kind" })
        expect(screen.getByText("Range in this group")).toBeVisible()
    })

    it("is left out when no numeric column offers one", () => {
        show({ start: "/?t.group=kind", groupRange: false })
        expect(screen.queryByText("Range in this group")).toBeNull()
    })
})

describe("the summary of a group", () => {
    it("is drawn under the group's button, outside it, in the table", () => {
        show({ start: "/?t.group=kind" })
        const summaries = screen.getAllByText(/^sum \d+$/)
        expect(summaries.map((summary) => summary.textContent).sort()).toEqual(["sum 3", "sum 3"])
        for (const summary of summaries) {
            expect(summary.closest("button")).toBeNull()
            expect(summary.closest("th")).toHaveAttribute("scope", "rowgroup")
            expect(summary).toBeVisible()
        }
    })
})
