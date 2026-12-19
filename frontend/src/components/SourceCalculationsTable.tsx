import { useContext, useMemo } from "react"
import { RecordLink } from "./RecordLink"
import { calculationWords } from "../domain/recordWords"
import { calculationMethodFromWire, fullProgram, programLabeler, programOf } from "../domain/methodSummary"
import { LevelLabelScope } from "./LevelLabel"
import { ReviewChip } from "./ReviewChip"
import { ReviewMark } from "./ReviewMark"
import { AbsentDash as Dash } from "./table/AbsentDash"
import { MethodCell } from "./table/MethodCell"
import { MethodDetails } from "./table/MethodDetails"
import { methodColumn, recordColumn, valueColumn, type RecordColumn } from "./table/columns"
import { RecordTable } from "./table/RecordTable"
import { TableRegionOwnerContext } from "./tableRegionOwnerContext"
import "../record-table.css"
import "../entry-numbers.css"

const statusLabel = (status: string) => status.replaceAll("_", " ")

/** What the calculation supplied to the record, in words: the stage it stands for, not the code of its type. */
const ROLE_WORDS: Readonly<Record<string, string>> = { sp: "Energy", opt: "Geometry", freq: "Frequencies" }
const roleWords = (role: string): string => (Object.hasOwn(ROLE_WORDS, role) ? ROLE_WORDS[role] : statusLabel(role))

/**
 * The `source_calculations` row shape is structurally identical between
 * `StatmechSourceCalculationSummary` (`api/statmechApi.ts`) and
 * `TransportSourceCalculationSummary` (`api/transportApi.ts`) — both are
 * `role, calculation_ref, calculation_type, created_at, review,
 * level_of_theory, software_release, workflow_tool_release`, read off the
 * same-shaped backend summary. One shared table renders both rather than
 * two byte-identical copies drifting apart.
 */
export interface SourceCalculationRow {
    role: string
    calculation_ref: string
    calculation_type: string
    review: { status: string }
    level_of_theory?: { method: string; basis?: string | null; display?: string } | null
    software_release?: { software: string; version?: string | null; [key: string]: unknown } | null
    workflow_tool_release?: { workflow_tool: string; version?: string | null; [key: string]: unknown } | null
}

type Entry = { row: SourceCalculationRow; index: number }

/**
 * Extracted into its own module (not an inline render-prop body) so it can
 * be `vi.mock`'d — see `EntryStatmechSection.errorBoundary.test.tsx` /
 * `EntryTransportSection.errorBoundary.test.tsx`, which mock this exact
 * export to prove the real `StatmechLazySection`/`TransportLazySection`
 * wiring isolates a throwing row, the same way
 * `GeometryDetailPage.errorBoundary.test.tsx` mocks `GeometryViewer`. An
 * inline arrow function passed as a `children` render prop cannot be
 * targeted by `vi.mock` — only a named export of its own module can.
 *
 * The table is drawn once per record, and one calculation can be a source of two records, so each row's id carries
 * the owning record's ref.
 */
export function SourceCalculationsTable({ rows, ownerRef = "" }: { rows: SourceCalculationRow[] | null | undefined; ownerRef?: string }) {
    const owner = useContext(TableRegionOwnerContext)
    const entries = useMemo<Entry[]>(() => (rows ?? []).map((row, index) => ({ row, index })), [rows])
    const methods = useMemo(() => new Map(entries.map((entry) => [entry, calculationMethodFromWire(entry.row as Parameters<typeof calculationMethodFromWire>[0])] as const)), [entries])
    const labelOf = useMemo(() => programLabeler([...methods.values()]), [methods])
    if (!rows || rows.length === 0) {
        return <p className="empty-projection">The archive returned no source-calculation rows.</p>
    }
    const nameOf = (entry: Entry) => `${calculationWords(entry.row.calculation_type)}, ${roleWords(entry.row.role).toLowerCase()}`
    const columns: RecordColumn<Entry>[] = [
        recordColumn<Entry>({
            id: "calculation", header: "Calculation", priority: 1,
            cell: ({ row }) => <RecordLink kind="calculation" to={`/calculations/${row.calculation_ref}`} label={calculationWords(row.calculation_type)} context={roleWords(row.role).toLowerCase()} />,
        }),
        valueColumn<Entry>({ id: "role", header: "Role", numeric: false, priority: 1, cell: ({ row }) => roleWords(row.role) }),
        methodColumn<Entry>({
            header: "Method", priority: 1,
            cell: (entry, context) => (
                <MethodCell summary={methods.get(entry)!} recordName={nameOf(entry)} label={labelOf} open={context.detailOpen} detailId={context.detailId} onToggle={context.toggleDetail} compact={context.compact} plain={context.list} />
            ),
        }),
        {
            id: "tool", header: "Tool", type: "tool", priority: 2,
            cell: ({ row }) => {
                const tool = programOf(row.workflow_tool_release)
                return tool ? <span className="t-preserve-case">{fullProgram(tool)}</span> : <Dash />
            },
        },
        {
            id: "review", header: "Review", type: "status", priority: 2,
            cell: ({ row }, context) => (context.compact ? <ReviewMark status={row.review.status} /> : <ReviewChip status={row.review.status} explain={false} />),
        },
    ]
    return (
        <LevelLabelScope>
            <RecordTable<Entry>
                rows={entries}
                columns={columns}
                rowId={({ row, index }) => `src-${ownerRef}-${row.calculation_ref}-${index}`}
                caption={owner ? `Source calculations, ${owner}` : "Source calculations"}
                label={owner ? `Source calculations, ${owner}` : "Source calculations"}
                views
                nameOf={nameOf}
                listHeading={4}
                noun={{ one: "calculation", many: "calculations" }}
                detail={(entry) => <MethodDetails summary={methods.get(entry)!} recordName={nameOf(entry)} />}
            />
        </LevelLabelScope>
    )
}
