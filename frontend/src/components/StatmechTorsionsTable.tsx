import { RecordLink } from "./RecordLink"
import type { StatmechRecord } from "../api/statmechApi"
import { useContext } from "react"
import { AbsentDash as Dash } from "./table/AbsentDash"
import { recordColumn, type RecordColumn } from "./table/columns"
import { RecordTable } from "./table/RecordTable"
import { TableRegionOwnerContext } from "./tableRegionOwnerContext"
import "../record-table.css"

const statusLabel = (status: string) => status.replaceAll("_", " ")

/**
 * Extracted into its own module (not an inline render-prop body) so it can
 * be `vi.mock`'d — see `EntryStatmechSection.errorBoundary.test.tsx`, which
 * mocks this exact export to prove the real `StatmechLazySection` /
 * `LazyRowBody` wiring isolates a throwing row, the same way
 * `GeometryDetailPage.errorBoundary.test.tsx` mocks `GeometryViewer`. An
 * inline arrow function passed as a `children` render prop cannot be
 * targeted by `vi.mock` — only a named export of its own module can.
 *
 * `invalidated_reason` is its own column, not folded into "Treatment" or
 * dropped — a torsion the archive has marked invalid (a scan that did not
 * close, e.g.) must never look identical to a sound one. `top_description`
 * is rendered for the same reason: both are parsed by `api/statmechApi.ts`.
 */
export function TorsionsTable({ rows, ownerRef = "" }: { rows: StatmechRecord["torsions"]; ownerRef?: string }) {
    const owner = useContext(TableRegionOwnerContext)
    if (!rows || rows.length === 0) {
        return <p className="empty-projection">The archive returned no torsion rows.</p>
    }
    type Row = NonNullable<StatmechRecord["torsions"]>[number]
    const columns: RecordColumn<Row>[] = [
        // A record in the phone list is headed by its cell, so there the number reads as the torsion's name.
        recordColumn<Row>({ id: "index", header: "Index", priority: 1, align: "end", cell: (row, context) => (context.list ? `Torsion ${row.torsion_index}` : row.torsion_index) }),
        { id: "treatment", header: "Treatment", type: "text", priority: 1, cell: (row) => (row.treatment_kind ? statusLabel(row.treatment_kind) : <Dash />) },
        { id: "dimension", header: "Dimension", type: "text", priority: 1, align: "end", cell: (row) => row.dimension },
        { id: "symmetry", header: "Symmetry number", type: "text", priority: 1, align: "end", cell: (row) => row.symmetry_number ?? <Dash /> },
        {
            id: "scan", header: "Source scan", type: "links", priority: 2,
            cell: (row) => (row.source_scan_calculation_ref
                ? <RecordLink kind="calculation" to={`/calculations/${row.source_scan_calculation_ref}`} label="Calculation" />
                : <Dash />),
        },
        { id: "invalidated", header: "Invalidated", type: "text", priority: 1, cell: (row) => (row.invalidated_reason ? "invalidated" : "not invalidated") },
    ]
    return (
        <RecordTable<Row>
            rows={rows}
            columns={columns}
            rowId={(row) => `torsion-${ownerRef}-${row.torsion_index}`}
            caption={owner ? `Torsions, ${owner}` : "Torsions"}
            label={owner ? `Torsions, ${owner}` : "Torsions"}
            nameOf={(row) => `Torsion ${row.torsion_index}`}
            listHeading={4}
            noun={{ one: "torsion", many: "torsions" }}
        />
    )
}
