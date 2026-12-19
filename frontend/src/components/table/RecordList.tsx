import type { ElementType, ReactNode } from "react"
import { columnPriority, hasGroupRange, type CellContext, type GroupingDef, type RecordColumn } from "./columns"
import { GroupToggle } from "./GroupHeader"
import type { Noun } from "./nouns"
import { rangeText } from "./rangeText"
import type { LayoutGroup } from "./rowLayout"

const NO_PAD = () => ({ pad: 0, point: false })

type Heading = ElementType<{ id?: string; className?: string; children?: ReactNode }>

/**
 * The records of a table as a list, for a screen too narrow for columns. Each record is an article: its name and
 * status, the values its table always shows, its method (the levels cut to two lines, the programs under them), and a More button that opens every other
 * shown column and the same details the table's detail row holds. It draws what the table is given (the rows after
 * the filters, the sort, the grouping and the collapse of identical records) and keeps no filter or sort of its own.
 */
export function RecordList<R>({
    layout, columns, grouping, rowId, nameOf, detail, collapsedRecord, domId, headingLevel,
    openRow, onOpenRow, opened, onToggleSame, closedGroups, onToggleGroup, noun, select,
}: {
    /** What a row is called in counts. */
    noun: Noun
    layout: readonly LayoutGroup<R>[]
    /** The columns shown, in order. */
    columns: readonly RecordColumn<R>[]
    grouping: GroupingDef<R> | null
    rowId: (row: R) => string
    /** The record's name, for the name of its More button. */
    nameOf: (row: R) => string
    detail?: (row: R, members: readonly R[], context: { compact: boolean; list?: boolean }) => ReactNode
    collapsedRecord?: (rows: readonly R[], context: { compact: boolean }) => { names: string; shared: ReactNode }
    domId: string
    /** The level of a record's heading; a group's heading takes this level and its records the next. */
    headingLevel: 3 | 4 | 5
    openRow: string | null
    onOpenRow: (key: string | null) => void
    opened: ReadonlySet<string>
    onToggleSame: (key: string) => void
    closedGroups: ReadonlySet<string>
    onToggleGroup: (key: string) => void
    /** The checkbox of a record, drawn on line 1 beside its heading, with the words naming a record and a row of identical ones. */
    select?: {
        box: (ids: string[], name: string) => ReactNode
        rowName: (row: R) => string
        sameName: (members: readonly R[], names: string | undefined) => string
    }
}) {
    const rowHeader = columns.find((column) => column.rowHeader)
    const method = columns.find((column) => column.type === "method")
    const others = columns.filter((column) => !column.rowHeader && column.type !== "method")
    const lead = others.filter((column) => columnPriority(column) === 1)
    const rest = others.filter((column) => columnPriority(column) !== 1)
    const recordLevel = grouping ? Math.min(headingLevel + 1, 6) : headingLevel
    const Title = `h${recordLevel}` as Heading
    const GroupTitle = `h${headingLevel}` as Heading

    const contextFor = (key: string, collapsed?: number): CellContext => ({
        detailOpen: openRow === key, detailId: `${domId}-${key}`, toggleDetail: () => onOpenRow(openRow === key ? null : key), compact: false, list: true,
        ...(collapsed ? { collapsed } : {}),
    })

    /** A value as a header and value pair; the unit follows the number, as the table's header would give it, and is left off a dash. */
    const pair = (column: RecordColumn<R>, row: R, key: string, collapsed?: number) => (
        <div key={column.id}>
            <dt>{column.header}</dt>
            <dd>
                {column.cell(row, contextFor(key, collapsed))}
                {column.unit && !column.unitInCell && (column.value ? column.value(row) != null : true) && <span className="record-list-unit t-preserve-case"> {column.unit}</span>}
            </dd>
        </div>
    )

    const more = (key: string, row: R, members: readonly R[], name: string) => {
        const open = openRow === key
        const panelId = `${domId}-${key}`
        if (rest.length === 0 && !detail) return null
        return (
            <>
                <button
                    type="button"
                    id={`${panelId}-more`}
                    className="record-list-more"
                    aria-expanded={open}
                    aria-controls={open ? panelId : undefined}
                    aria-label={`More about ${name}`}
                    onClick={() => onOpenRow(open ? null : key)}
                >
                    <span className="record-table-group-mark" aria-hidden="true">{open ? "▾" : "▸"}</span> More
                </button>
                {open && (
                    <div id={panelId} className="record-list-panel">
                        {rest.length > 0 && <dl className="record-list-rest">{rest.map((column) => pair(column, row, key, members.length))}</dl>}
                        {detail?.(row, members, { compact: false, list: true })}
                    </div>
                )}
            </>
        )
    }

    const body = (key: string, row: R, members: readonly R[], name: string) => (
        <>
            {lead.length > 0 && <dl className="record-list-values">{lead.map((column) => pair(column, row, key, members.length))}</dl>}
            {method && <div className="record-list-method">{method.cell(row, contextFor(key, members.length))}</div>}
            {more(key, row, members, name)}
        </>
    )

    const article = (key: string, id: string | undefined, className: string, title: ReactNode, content: ReactNode, escapeKey: string, box?: ReactNode) => {
        const headId = `${domId}-${key}-title`
        return (
            <li key={key}>
                <article
                    id={id}
                    className={className}
                    aria-labelledby={headId}
                    onKeyDown={(event) => {
                        if (event.key !== "Escape" || openRow !== escapeKey) return
                        event.stopPropagation()
                        onOpenRow(null)
                        document.getElementById(`${domId}-${escapeKey}-more`)?.focus()
                    }}
                >
                    {box
                        ? <div className="record-list-head"><Title id={headId} className="record-list-title">{title}</Title>{box}</div>
                        : <Title id={headId} className="record-list-title">{title}</Title>}
                    {content}
                </article>
            </li>
        )
    }

    const record = (row: R, member = false) => {
        const key = rowId(row)
        return article(
            key, key, member ? "record-list-item record-list-member" : "record-list-item",
            rowHeader?.cell(row, contextFor(key)), body(key, row, [], nameOf(row)), key, select?.box([key], select.rowName(row)),
        )
    }

    const same = (members: readonly R[]) => {
        const first = members[0]
        const key = rowId(first)
        const isOpen = opened.has(key)
        const text = collapsedRecord?.(members, { compact: false })
        const sameKey = `${key}~same`
        const title = (
            <>
                <button
                    type="button"
                    className="record-table-same-toggle"
                    aria-expanded={isOpen}
                    aria-controls={isOpen ? members.map(rowId).join(" ") : undefined}
                    onClick={() => onToggleSame(key)}
                >
                    <span className="record-table-group-mark" aria-hidden="true">{isOpen ? "▾" : "▸"}</span>{" "}
                    {members.length} identical {noun.many}
                </button>
                {text?.shared}
                {text && <span className="record-table-same-names">{text.names}</span>}
            </>
        )
        return [
            article(sameKey, undefined, "record-list-item record-list-same", title, body(sameKey, first, members, text?.names ?? `the ${members.length} identical ${noun.many}`), sameKey, select?.box(members.map(rowId), select.sameName(members, text?.names))),
            ...(isOpen ? members.map((member) => record(member, true)) : []),
        ]
    }

    return (
        <div className="record-list">
            {layout.map((group, index) => {
                const items = group.items.flatMap((item) => (item.kind === "same" ? same(item.rows) : [record(item.row)]))
                if (group.key === null || !grouping) return <ul key="all" className="record-list-items">{items}</ul>
                const groupKey = group.key
                const isOpen = !closedGroups.has(groupKey)
                const bodyId = `${domId}-group-${index}`
                const numeric = lead.filter(hasGroupRange)
                return (
                    <section key={groupKey} className="record-list-group" aria-labelledby={`${bodyId}-title`}>
                        <GroupTitle id={`${bodyId}-title`} className="record-list-group-title">
                            <GroupToggle label={grouping.heading(group.rows)} count={group.rows.length} open={isOpen} bodyId={bodyId} onToggle={() => onToggleGroup(groupKey)} noun={noun} />
                        </GroupTitle>
                        {grouping.summary && <div className="record-list-group-summary">{grouping.summary(group.rows)}</div>}
                        {group.rows.length >= 2 && numeric.length > 0 && (
                            <div className="record-list-range">
                                <p className="record-list-range-title">Range in this group</p>
                                <dl>
                                    {numeric.map((column) => (
                                        <div key={column.id}>
                                            <dt>{column.header}</dt>
                                            <dd>{rangeText(column, group.rows, NO_PAD)}{column.unit && <span className="record-list-unit t-preserve-case"> {column.unit}</span>}</dd>
                                        </div>
                                    ))}
                                </dl>
                            </div>
                        )}
                        {isOpen && <ul id={bodyId} className="record-list-items">{items}</ul>}
                    </section>
                )
            })}
        </div>
    )
}
