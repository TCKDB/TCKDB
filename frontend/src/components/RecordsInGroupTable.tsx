import { useMemo, type ComponentProps, type ReactNode } from "react"
import { programLabeler, type MethodSummary } from "../domain/methodSummary"
import type { ProductLevels } from "../domain/productLevels"
import { LevelLabelScope } from "./LevelLabel"
import { LicenceLabel } from "./LicenceLabel"
import { ProductLevelsNotes } from "./ProductLevels"
import { ReviewChip } from "./ReviewChip"
import { ReviewMark } from "./ReviewMark"
import { AbsentDash as Dash } from "./table/AbsentDash"
import { MethodCell } from "./table/MethodCell"
import { MethodDetails } from "./table/MethodDetails"
import { methodColumn, recordColumn, type RecordColumn } from "./table/columns"
import { RecordTable } from "./table/RecordTable"
import "../record-table.css"

/** One record of an identical-values group: who it is, how it was reviewed and licensed, and the method behind it. */
export type GroupMember = {
    /** Unique among the page's rows; the row's id is built from it. */
    key: string
    /** "Record 3": the number the page gives the record. */
    name: string
    review: string
    license: ComponentProps<typeof LicenceLabel>["license"]
    /** `loading`: the calculations that say the method have not arrived yet; `error`: they could not be read. */
    method: MethodSummary | "loading" | "error"
    levels: ProductLevels | null
}

/**
 * The records that share one set of values, in the shared record table: Record, Review, Licence and Method (which
 * names the programs and the workflow tool), then whatever else the caller's kind of record needs. Each row keeps its
 * own provenance; nothing here is summarised from the group.
 */
export function RecordsInGroupTable<M extends GroupMember>({ members, extra, caption, regionLabel, idPrefix }: {
    members: M[]
    extra: RecordColumn<M>[]
    caption: string
    regionLabel: string
    idPrefix: string
}) {
    const ready = members.flatMap((member) => (typeof member.method === "string" ? [] : [member.method]))
    const labelOf = useMemo(() => programLabeler(ready), [ready])
    const columns: RecordColumn<M>[] = [
        recordColumn<M>({ header: "Record", priority: 1, cell: (member) => member.name }),
        {
            id: "review", header: "Review", type: "status", priority: 1,
            cell: (member, context): ReactNode => (context.compact ? <ReviewMark status={member.review} /> : <ReviewChip status={member.review} explain={false} />),
        },
        { id: "licence", header: "Licence", type: "text", priority: 2, cell: (member) => <LicenceLabel license={member.license} /> },
        methodColumn<M>({
            header: "Method", priority: 1,
            cell: (member, context) => {
                if (member.method === "loading") return <span className="record-table-absent">loading…</span>
                if (member.method === "error") return <Dash />
                return <MethodCell summary={member.method} recordName={member.name} label={labelOf} open={context.detailOpen} detailId={context.detailId} onToggle={context.toggleDetail} compact={context.compact} plain={context.list} />
            },
        }),
        ...extra,
    ]
    return (
        <LevelLabelScope>
            <RecordTable<M>
                rows={members}
                columns={columns}
                rowId={(member) => `${idPrefix}-${member.key}`}
                caption={caption}
                label={regionLabel}
                nameOf={(member) => member.name}
                listHeading={5}
                noun={{ one: "record", many: "records" }}
                detail={(member) => (typeof member.method === "string" ? null : (
                    <>
                        <MethodDetails summary={member.method} recordName={member.name} />
                        {member.levels && <ProductLevelsNotes levels={member.levels} />}
                    </>
                ))}
            />
        </LevelLabelScope>
    )
}
