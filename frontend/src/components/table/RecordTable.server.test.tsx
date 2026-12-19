import { cleanup, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import { expectNoAxeViolations } from "../../test/axe"
import { recordColumn, valueColumn, type FacetDef } from "./columns"
import { RecordTable } from "./RecordTable"

afterEach(cleanup)

type Row = { id: string; kind: string }
const ROWS: Row[] = [{ id: "a", kind: "x" }, { id: "b", kind: "y" }]
const COLUMNS = [
    recordColumn<Row>({ header: "Record", priority: 1, cell: (row) => row.id }),
    valueColumn<Row>({ id: "kind", header: "Kind", numeric: false, value: (row) => row.kind, cell: (row) => row.kind }),
]
const FACETS: FacetDef<Row>[] = [{
    id: "kind", label: "Kind", chipLabel: "Kind", values: (row) => [row.kind],
    options: (rows) => [...new Set(rows.map((row) => row.kind))].map((kind) => ({ id: kind, tokens: [kind], label: kind })),
}]

function show(server?: { total: number; localOnly?: readonly string[] }, tableId: string | undefined = "t") {
    return render(
        <MemoryRouter>
            <RecordTable<Row> rows={ROWS} columns={COLUMNS} rowId={(row) => row.id} caption="Things" label="Things table" tableId={tableId} facets={FACETS} server={server} tableDomId="things-table" />
        </MemoryRouter>,
    )
}

describe("RecordTable: a list the server cut off", () => {
    it("says the filters search every record on the server, with the count", () => {
        show({ total: 1234 })
        expect(screen.getByText("The filters above search all 1,234 records on the server.")).toBeInTheDocument()
    })

    it("names the filters only the loaded rows answer", () => {
        show({ total: 1234, localOnly: ["kind"] })
        expect(screen.getByText("The filters above search the 1,234 records on the server, except Kind, which applies only to the records loaded.")).toBeInTheDocument()
    })

    it("says nothing when the list is whole", () => {
        show(undefined)
        expect(screen.queryByText(/on the server/)).toBeNull()
    })

    it("gives the table the id the page asked for", () => {
        show()
        expect(screen.getByRole("table", { name: "Things" })).toHaveAttribute("id", "things-table")
    })

    it("has no axe violations with the note shown", async () => {
        const { container } = show({ total: 1234 })
        await expectNoAxeViolations(container)
    })
})
