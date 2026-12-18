import { ROUNDED_NOTE } from "./QuantityValue"
import { conformerGroupWords, RECORD_KIND_NOUN } from "../domain/recordWords"
import { useMemo, type ReactNode } from "react"
import { Link } from "react-router-dom"
import "../entry-numbers.css"
import type { HiddenByDefault } from "../api/listEnvelope"
import {
    inThermoUnit, numberAnchor, numberColumnPriority, numberColumns, pointGroupParts, valueId,
    type Describes, type NumberKind, type NumberRow, type NumberValue, type ThermoUnit,
} from "../domain/entryNumbers"
import { inlineQualifiers, levelKey, levelLine } from "../domain/levelLabel"
import {
    displayLevel, familyToken, fullProgram, inlineForSummaries, methodLineParts, NO_LEVEL_TEXT, programLabeler, programLine, shortLine,
    type MethodSummary,
} from "../domain/methodSummary"
import { formatQuantity } from "../domain/quantityFormat"
import { JOULES_PER_CALORIE } from "../domain/thermoNasa"
import { legendStatuses, reviewWord } from "../domain/reviewWords"
import { MethodCell } from "./table/MethodCell"
import { MethodDetails } from "./table/MethodDetails"
import { methodColumn, recordColumn, valueColumn, type CellContext, type FacetDef, type GroupingDef, type RecordColumn, type Shown } from "./table/columns"
import { FACETS_BY_KIND } from "./table/numberFacets"
import { RecordTable, type RecordSelection, type TableView } from "./table/RecordTable"
import { hiddenByDefaultNote } from "../domain/paging"
import { formatWaitSeconds } from "../domain/rateLimitFormat"
import { ReviewChip } from "./ReviewChip"
import { ReviewMark, ReviewMarkGlyph } from "./ReviewMark"
import { ValueLink } from "./ValueLink"

const KIND_WORDS: Record<NumberKind, string> = {
    thermo: "Thermochemistry",
    statmech: "Statistical mechanics",
    transport: "Transport",
}

export function PointGroup({ value }: { value: string }) {
    const { symbol, subscript } = pointGroupParts(value)
    return <span className="t-preserve-case">{symbol}{subscript && <sub>{subscript}</sub>}</span>
}

/** A value the record does not state: a muted dash, and the words for a screen reader. */
function Dash() {
    return (
        <>
            <span className="record-table-absent-dash" aria-hidden="true">–</span>
            <span className="record-table-visually-hidden">Not recorded</span>
        </>
    )
}

function ValueCell({ value, to, unit = true }: { value: NumberValue | undefined; to: string | null; unit?: boolean }) {
    if (!value || value.value === null) return value?.absent ? <span className="entry-numbers-absent">{value.absent}</span> : <Dash />
    if (value.kind === "pointGroup") return <PointGroup value={value.value} />
    if (value.kind === "code") return <code className="t-preserve-case">{value.value}</code>
    if (value.kind === "text") return <>{value.value}</>
    const number: ReactNode = value.exponent ? <>{value.value} × 10<sup>{value.exponent}</sup></> : value.value
    return <ValueLink value={number} unit={unit ? (value.unit ?? undefined) : undefined} to={to} full={value.full} />
}

/** The loading, waiting and failure lines of a list that walks every page of a read; nothing once it is ready. */
export function WalkStatus({ state, loading, failed }: {
    state: { status: string; retryAfterSeconds?: number }
    loading: string
    failed: string
}) {
    const wait = formatWaitSeconds(state.retryAfterSeconds ?? 0)
    if (state.status === "loading") return <p className="note" role="status" aria-busy="true">{loading}</p>
    if (state.status === "retrying") return <p className="note" role="status" aria-busy="true">The archive is busy. Retrying in {wait}.</p>
    if (state.status === "rate-limited") return <p className="note" role="alert">The archive is receiving too many requests right now. Wait {wait} and reload the page.</p>
    if (state.status === "failed") return <p className="note" role="alert">{failed}</p>
    return null
}

/** A label read mid-sentence: its first letter lowered unless the word is a symbol. */
function lowerFirst(label: string): string {
    return /^[A-Z][a-z]/.test(label) ? label.charAt(0).toLowerCase() + label.slice(1) : label
}

/** Said once above the tables when a method line uses the `//` or bracket notation. */
const NOTATION_NOTE = "A method line reads energy level // geometry level. Frequencies use the geometry level unless the line says freq:. The second line names the programs that ran the levels, then, after │, the program that fitted the record and the workflow tool."


const THERMO_UNITS = [
    { id: "kj", label: "kJ/mol, J/mol·K" },
    { id: "kcal", label: "kcal/mol, cal/mol·K" },
] as const

/**
 * One table per kind of record, one row per record and one column per field, the unit in the column header. A field no
 * record of the kind carries is named once under the table. `hrefs` says where each row's values and `describes` link
 * go; `version` adds a line naming the version a row belongs to. A kind named in `tableIds` also gets sort buttons and
 * the filter toolbar, whose state is kept in the URL under that id; `listComplete` says that kind's list is whole.
 * Outside the short form every table also offers grouping, collapse of identical records, columns and density.
 */
export function NumbersTable<R extends NumberRow>({ rows, caption, label, groupLabels, hrefs, version, versionName, compact = false, tableIds, listComplete, selection }: {
    rows: readonly R[]
    caption: string
    label: string
    groupLabels: Map<string, string>
    hrefs: (row: R) => { to: string | null; entryPath: string | null }
    version?: (row: R) => ReactNode
    /** The version's name as plain text, for a group heading (a heading holds no link). */
    versionName?: (row: R) => string
    /** The short form: no level count, no controls and every record on its own row. */
    compact?: boolean
    tableIds?: Partial<Record<NumberKind, string>>
    listComplete?: Partial<Record<NumberKind, boolean>>
    /** A kind named here gets a checkbox on each record, to pick records for a comparison; refs, not row ids. */
    selection?: Partial<Record<NumberKind, RecordRefSelection>>
}) {
    const positions = useMemo(() => recordPositions(rows), [rows])
    const kinds = useMemo(() => [...new Set(rows.map((row) => row.kind))], [rows])
    const levelCount = new Set(rows.flatMap((row) => row.method.roles.map((item) => familyToken(item.level)))).size
    const notation = rows.some((row) => methodLineParts(row.method).some((part) => part.type === "text" && /\/\/|\(/.test(part.text)))
    return (
        <>
            {!compact && levelCount > 0 && <p className="entry-numbers-levels">{levelCount} {levelCount === 1 ? "level" : "levels"} of theory.</p>}
            {notation && <p className="note">{NOTATION_NOTE}</p>}
            {kinds.map((kind) => (
                <KindTable
                    key={kind}
                    kind={kind}
                    rows={rows.filter((row) => row.kind === kind)}
                    caption={`${caption}: ${KIND_WORDS[kind].toLowerCase()}`}
                    label={`${label}, ${KIND_WORDS[kind].toLowerCase()}`}
                    compact={compact}
                    groupLabels={groupLabels}
                    hrefs={hrefs}
                    version={version}
                    versionName={versionName}
                    positions={positions}
                    tableId={tableIds?.[kind]}
                    complete={listComplete?.[kind] ?? false}
                    selection={selection?.[kind]}
                />
            ))}
            {rows.some((row) => row.values.some((value) => value.full !== undefined)) && <p className="note">{ROUNDED_NOTE}</p>}
        </>
    )
}

/** The records ticked for a comparison, by record ref. */
export type RecordRefSelection = {
    selected: ReadonlySet<string>
    onToggle: (ref: string, on: boolean) => void
    /** Ticks or unticks several records in one step, for a row of identical records; without it each goes through `onToggle`. */
    onToggleMany?: (refs: string[], on: boolean) => void
    limit?: number
}

/** "Thermo records 1 to 6", "Thermo records 1 to 3 and 5": the records' names, consecutive ones as a run. */
function memberNames(kind: NumberKind, positions: readonly number[]): string {
    const sorted = [...positions].sort((a, b) => a - b)
    const runs: [number, number][] = []
    for (const position of sorted) {
        const last = runs.at(-1)
        if (last && position === last[1] + 1) last[1] = position
        else runs.push([position, position])
    }
    const words = runs.map(([from, to]) => (from === to ? String(from) : to === from + 1 ? `${from} and ${to}` : `${from} to ${to}`))
    const joined = words.length > 1 ? `${words.slice(0, -1).join(", ")} and ${words.at(-1)}` : words[0]
    return `${RECORD_KIND_NOUN[kind]}s ${joined}`
}

/** The number of a value as the table prints it, for aligning decimals and for a group's range. */
function shownOf(value: NumberValue | undefined): Shown | null {
    if (!value || value.value === null || value.kind !== "number") return null
    return { text: value.value, ...(value.exponent !== undefined && { exponent: value.exponent }) }
}

function KindTable<R extends NumberRow>({ kind, rows, caption, label, compact, groupLabels, hrefs, version, versionName, positions, tableId, complete, selection }: {
    kind: NumberKind
    rows: readonly R[]
    caption: string
    label: string
    compact: boolean
    groupLabels: Map<string, string>
    hrefs: (row: R) => { to: string | null; entryPath: string | null }
    version?: (row: R) => ReactNode
    versionName?: (row: R) => string
    positions: Map<R, number>
    tableId?: string
    complete: boolean
    selection?: RecordRefSelection
}) {
    const columns = useMemo(() => numberColumns(rows), [rows])
    const hidden = columns.filter((column) => column.allAbsent)
    const withDescribes = rows.some((row) => row.describes !== null)
    const labelOf = useMemo(() => programLabeler(rows.map((row) => row.method)), [rows])
    const inline = useMemo(() => inlineForSummaries(rows.map((row) => row.method)), [rows])
    const convertible = kind === "thermo" && !compact && rows.some((row) => row.values.some((value) => value.dimension))
    const nameOf = (row: R) => {
        const noun = RECORD_KIND_NOUN[row.kind]
        const position = positions.get(row)
        return position ? `${noun} ${position}` : noun
    }
    /** The status as a word in a chip, or as a mark alone when the rows are compact. */
    const reviewOf = (status: string, compact: boolean) => (
        <span className="entry-numbers-review">{compact ? <ReviewMark status={status} /> : <ReviewChip status={status} explain={false} />}</span>
    )
    const recordCell = (row: R, context: CellContext) => {
        const { to } = hrefs(row)
        const named = nameOf(row)
        const versionLine = version?.(row)
        return (
            <>
                <span className="entry-numbers-record">
                    {to ? <Link to={to} aria-label={`Source: ${named}`}>{named}</Link> : named}
                </span>
                {reviewOf(row.review, context.compact)}
                {versionLine && <span className="entry-numbers-version">{versionLine}</span>}
            </>
        )
    }
    const columnsFor = ({ unit }: TableView): RecordColumn<R>[] => {
        const thermoUnit: ThermoUnit = convertible && unit === "kcal" ? "kcal" : "kj"
        const cellOf = (row: R, id: string) => {
            const value = row.values.find((candidate) => valueId(candidate) === id)
            return value ? inThermoUnit(value, thermoUnit) : undefined
        }
        return [
            recordColumn<R>({ header: "Record", priority: 1, cell: recordCell }),
            ...columns.filter((column) => !column.allAbsent).map((column) => {
                const stored = rows.flatMap((row) => row.values.filter((candidate) => valueId(candidate) === column.id))
                const sample = stored.find((value) => value.dimension && value.value !== null)
                const shownUnit = sample ? inThermoUnit(sample, thermoUnit).unit : column.unit
                const numeric = rows.every((row) => {
                    const cell = row.values.find((candidate) => valueId(candidate) === column.id)
                    return !cell || cell.value === null || cell.kind === "number"
                })
                const isSpan = column.id === "trange"
                const enumerated = stored.length > 0 && stored.every((value) => value.code !== undefined || value.value === null)
                return valueColumn<R>({
                    id: column.id,
                    header: column.label,
                    unit: shownUnit,
                    numeric,
                    kind: isSpan ? "range" : enumerated ? "enum" : undefined,
                    priority: numberColumnPriority(column.id),
                    value: (row) => row.values.find((candidate) => valueId(candidate) === column.id)?.raw ?? null,
                    shown: (row) => shownOf(cellOf(row, column.id)),
                    scale: thermoUnit === "kcal" && sample ? JOULES_PER_CALORIE : 1,
                    unitInCell: column.unitInCell,
                    ...(isSpan && {
                        range: (row: R) => row.coverage,
                        filter: "covers" as const,
                        bound: (n: number) => formatQuantity("thermo_temperature_k", n)?.value ?? String(n),
                    }),
                    cell: (row) => <ValueCell value={cellOf(row, column.id)} to={hrefs(row).to} unit={column.unitInCell} />,
                })
            }),
            ...(withDescribes ? [valueColumn<R>({
                id: "describes", header: "Describes", numeric: false, priority: 2,
                cell: (row) => (row.describes
                    ? <DescribesLine describes={row.describes} entryPath={hrefs(row).entryPath} groupLabels={groupLabels} />
                    : <Dash />),
            })] : []),
            methodColumn<R>({
                header: "Method",
                priority: 1,
                value: (row) => `${shortLine(row.method, inline)}\u0000${row.ref}`,
                cell: (row, context) => (
                    <MethodCell summary={row.method} recordName={nameOf(row)} label={labelOf} open={context.detailOpen} detailId={context.detailId} onToggle={context.toggleDetail} compact={context.compact} plain={context.list} />
                ),
            }),
        ]
    }

    const withVersion = versionName !== undefined && rows.some((row) => (row as { entryRef?: string | null }).entryRef !== undefined)
    const groupings: GroupingDef<R>[] = useMemo(() => {
        const energyLevel = (row: R) => row.method.roles.find((item) => item.role === "energy")?.level ?? null
        const line = (summary: MethodSummary) => shortLine(summary, inline)
        const list: GroupingDef<R>[] = [
            {
                id: "level", label: "Level of theory",
                key: (row) => methodLineParts(row.method).map((part) => (part.type === "text" ? part.text : levelKey(part.level))).join(""),
                heading: (members) => line(members[0].method),
            },
            {
                id: "energy", label: "Energy level",
                key: (row) => { const level = energyLevel(row); return level ? levelKey(level) : NO_LEVEL_TEXT },
                heading: (members) => { const level = energyLevel(members[0]); return level ? levelLine(displayLevel(level), inlineQualifiers(rows.flatMap((row) => row.method.roles.map((item) => displayLevel(item.level))))) : NO_LEVEL_TEXT },
            },
            {
                id: "method", label: "Method, any basis",
                key: (row) => { const level = energyLevel(row); return level ? displayLevel(level).method.trim().toLowerCase() : NO_LEVEL_TEXT },
                heading: (members) => { const level = energyLevel(members[0]); return level ? displayLevel(level).method : NO_LEVEL_TEXT },
            },
            {
                id: "programs", label: "Programs",
                key: (row) => programLine(row.method, labelOf),
                heading: (members) => programLine(members[0].method, labelOf) || "No program recorded",
            },
            {
                id: "tool", label: "Workflow tool",
                key: (row) => (row.method.tool ? fullProgram(row.method.tool) : ""),
                heading: (members) => (members[0].method.tool ? labelOf(members[0].method.tool) : "No workflow tool recorded"),
            },
            {
                id: "status", label: "Review status",
                key: (row) => row.review,
                heading: (members) => reviewWord(members[0].review),
            },
        ]
        if (withVersion) list.push({ id: "version", label: "Version", key: (row) => (row as { entryRef?: string | null }).entryRef ?? "", heading: (members) => versionName?.(members[0]) })
        return list
    // `labelOf` and `inline` follow `rows`; `version` is the page's own render function.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [rows, labelOf, inline, withVersion])

    /** Said under the table only when a dash is drawn: a value missing from a row shown, in a column shown. */
    const dashLegend = (shown: readonly R[], columnIds: ReadonlySet<string>) => shown.some((row) => (
        (withDescribes && columnIds.has("describes") && row.describes === null)
        || columns.some((column) => {
            if (column.allAbsent || !columnIds.has(column.id)) return false
            const value = row.values.find((candidate) => valueId(candidate) === column.id)
            return !value || (value.value === null && value.absent === undefined)
        })
    )) && <p className="note record-table-dash-legend">A dash (–) means the record does not state the value.</p>
    const rowSelection = useMemo<RecordSelection<R> | undefined>(() => {
        if (!selection) return undefined
        const byId = new Map(rows.map((row) => [numberAnchor(row.kind, row.ref), row]))
        return {
            selected: new Set([...selection.selected].map((ref) => numberAnchor(kind, ref))),
            onToggle: (id, on) => { const row = byId.get(id); if (row) selection.onToggle(row.ref, on) },
            onToggleMany: selection.onToggleMany
                ? (ids, on) => selection.onToggleMany?.(ids.flatMap((id) => byId.get(id)?.ref ?? []), on)
                : undefined,
            label: (row) => (versionName ? `${nameOf(row)} (${versionName(row)})` : nameOf(row)),
            limit: selection.limit,
        }
    // `nameOf` follows `rows` and `positions`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [selection, rows, kind, positions])
    const Heading = compact ? "h4" : "h3"
    return (
        <div className="entry-numbers-kind-block">
            <Heading className="t-heading-2 entry-numbers-kind-heading">{KIND_WORDS[kind]} <span className="entry-numbers-count">{rows.length} {rows.length === 1 ? "record" : "records"}</span></Heading>
            <RecordTable<R>
                rows={rows}
                columns={columnsFor}
                rowId={(row) => numberAnchor(row.kind, row.ref)}
                caption={caption}
                label={label}
                tableId={tableId}
                facets={FACETS_BY_KIND[kind] as unknown as readonly FacetDef<R>[]}
                complete={complete}
                views={!compact}
                groupings={compact ? undefined : groupings}
                identity={compact ? undefined : (row) => row.identity}
                units={convertible ? THERMO_UNITS : undefined}
                nameOf={nameOf}
                selection={rowSelection}
                listHeading={compact ? 5 : 4}
                footnote={dashLegend}
                unitNotes={convertible ? { kcal: "Converted from kJ/mol and J/mol·K for display; each record's details give the deposited values." } : undefined}
                legend={(shown) => (
                    <>
                        Review status:
                        {legendStatuses(shown.map((row) => row.review)).map((status) => (
                            <span key={status} className="review-legend-item"><ReviewMarkGlyph status={status} />{reviewWord(status)}</span>
                        ))}
                    </>
                )}
                collapsedRecord={(members, { compact: tight }) => ({
                    names: memberNames(kind, members.flatMap((member) => positions.get(member) ?? [])),
                    shared: (
                        <>
                            {reviewOf(members[0].review, tight)}
                            {version?.(members[0]) && <span className="entry-numbers-version">{version(members[0])}</span>}
                        </>
                    ),
                })}
                detail={(row, members, { compact: tight }) => (
                    <DetailBody
                        row={row}
                        members={members}
                        nameOf={nameOf}
                        hrefs={hrefs}
                        converted={convertible}
                        compact={tight}
                    />
                )}
            />
            {hidden.length > 0 && <p className="note entry-numbers-absent-note">{rows.length === 1 ? "Not recorded in this record: " : "Not recorded in any of these records: "}{hidden.map((column) => lowerFirst(column.label)).join("; ")}.</p>}
        </div>
    )
}

/** A row's place among the rows of its kind and version, for telling same-kind records apart; absent for the only one. */
function recordPositions<R extends NumberRow>(rows: readonly R[]): Map<R, number> {
    const groupOf = (row: R) => `${row.kind}|${(row as { entryRef?: string | null }).entryRef ?? ""}`
    const sizes = new Map<string, number>()
    for (const row of rows) sizes.set(groupOf(row), (sizes.get(groupOf(row)) ?? 0) + 1)
    const seen = new Map<string, number>()
    const positions = new Map<R, number>()
    for (const row of rows) {
        const key = groupOf(row)
        const position = (seen.get(key) ?? 0) + 1
        seen.set(key, position)
        if ((sizes.get(key) ?? 0) > 1) positions.set(row, position)
    }
    return positions
}

/**
 * What a row's method button opens: where its levels and programs come from, the values as deposited when the table
 * shows them in another unit, and, for a row standing for several identical records, each of those records.
 */
function DetailBody<R extends NumberRow>({ row, members, nameOf, hrefs, converted, compact }: {
    row: R
    members: readonly R[]
    nameOf: (row: R) => string
    hrefs: (row: R) => { to: string | null; entryPath: string | null }
    converted: boolean
    /** A compact row shows its status as a mark alone, so its details say the word. */
    compact: boolean
}) {
    const deposited = converted ? row.values.filter((value) => value.dimension && value.value !== null && typeof value.raw === "number") : []
    return (
        <>
            {compact && <p className="method-details-line">Review status: {reviewWord(row.review)}</p>}
            <MethodDetails summary={row.method} recordName={nameOf(row)} />
            {deposited.length > 0 && (
                <div className="record-table-deposited">
                    <p className="method-details-line">Deposited values</p>
                    <ul>
                        {deposited.map((value) => (
                            <li key={valueId(value)} className="t-preserve-case">
                                {value.label}: {String(value.raw)}{typeof value.spreadRaw === "number" ? ` ± ${value.spreadRaw}` : ""} {value.unit}
                            </li>
                        ))}
                    </ul>
                </div>
            )}
            {members.length > 0 && (
                <div className="record-table-members">
                    <p className="method-details-line">The {members.length} identical records</p>
                    <ul>
                        {members.map((member) => {
                            const { to } = hrefs(member)
                            return <li key={member.ref}>{to ? <Link to={to}>{nameOf(member)}</Link> : nameOf(member)}</li>
                        })}
                    </ul>
                </div>
            )}
        </>
    )
}

type CountedList = { capped: boolean; records: readonly unknown[]; total: number; hiddenByDefault: HiddenByDefault | null }

/** Notes for a list the cap cut short and for records the default visibility left out. `rest` says where the remainder is. */
export function ListNotes({ lists, rest }: { lists: readonly (readonly [string, CountedList])[]; rest: (label: string) => string }) {
    const notes: string[] = []
    for (const [label, list] of lists) {
        if (list.capped) notes.push(`Showing the first ${list.records.length.toLocaleString("en-US")} of ${list.total.toLocaleString("en-US")} ${label} records. ${rest(label)}`)
        const hidden = hiddenByDefaultNote(list.hiddenByDefault, `${label} records`, `${label} record`)
        if (hidden) notes.push(hidden)
    }
    return <>{notes.map((note) => <p className="note" key={note} role="note">{note}</p>)}</>
}

function DescribesLine({ describes, entryPath, groupLabels }: { describes: Describes; entryPath: string | null; groupLabels: Map<string, string> }) {
    let body: ReactNode
    if (describes.kind === "all") body = "all shapes together"
    else if (describes.kind === "unnamed") body = "one shape (not named)"
    else if (describes.kind === "unknown") body = <code className="t-preserve-case">{describes.code}</code>
    else if (describes.kind === "unstated") body = "not stated by the depositor"
    else {
        const ref = describes.groupRef as string
        const name = groupLabels.get(ref) ?? conformerGroupWords()
        body = <>one shape, {entryPath ? <Link to={`${entryPath}?conformer=${encodeURIComponent(ref)}`}>{name}</Link> : name}</>
    }
    return <>{body}{describes.implied && " (implied by the CHEMKIN format)"}</>
}
