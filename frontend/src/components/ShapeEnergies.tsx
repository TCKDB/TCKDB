import { useMemo } from "react"
import { Link } from "react-router-dom"
import { spreadText, type ShapeRow, type SpreadLine } from "../domain/conformerGallery"
import { calculationOrder } from "../domain/shapeGrouping"
import {
    calculationLinkNames, energyText, groupKey, groupSpreads, kindWords, memberDates, KIND_ORDER, shapeIdentity, shapeItems, shapeTableItems, USUAL_ENERGY_KIND,
    type ShapeTableItem,
} from "../domain/shapeTable"
import { displayLevel, inlineForSummaries, programLabeler, shortLine, structurePrograms, type Program } from "../domain/methodSummary"
import { words } from "../domain/provenanceFormat"
import type { SinglePointsState } from "../hooks/useSpeciesSinglePoints"
import { LevelLabel, LevelLabelScope } from "./LevelLabel"
import { ReviewChip } from "./ReviewChip"
import { ReviewMark } from "./ReviewMark"
import { ValueLink } from "./ValueLink"
import { AbsentDash as Dash } from "./table/AbsentDash"
import { MethodCell } from "./table/MethodCell"
import { MethodDetails } from "./table/MethodDetails"
import { methodColumn, recordColumn, valueColumn, type CellContext, type FacetDef, type GroupingDef, type RecordColumn } from "./table/columns"
import { RecordTable } from "./table/RecordTable"
import { shapeFacetsFor } from "./table/shapeFacets"
import "../record-link.css"
import "../record-table.css"
import "../entry-numbers.css"

const SPREAD_WORDS = { sp: "single-point energies", opt: "final energies of the optimisation" } as const
const CALCULATIONS = { one: "calculation", many: "calculations" }
const NO_ROWS: readonly ShapeRow[] = []

/** The kind of calculation; for an energy, the archive's own kind is added when it is not the usual one for the calculation's type. */
function kindText(item: ShapeTableItem, ordinal: string, list: boolean) {
    const energy = item.energy
    const unusual = energy?.energyKind && energy.energyKind !== USUAL_ENERGY_KIND[energy.kind] ? words(energy.energyKind) : null
    // The place among calculations of one kind tells two rows of one heading apart; the table leaves it to a screen reader.
    return <>{kindWords(item.type)}{ordinal && <span className={list ? undefined : "record-table-visually-hidden"}>{ordinal}</span>}{unusual && <> ({unusual})</>}</>
}

function Spread({ line }: { line: SpreadLine }) {
    const unusual = line.energyKind && line.energyKind !== USUAL_ENERGY_KIND[line.kind] ? words(line.energyKind) : null
    return (
        <span className="shape-group-spread">
            spread of {SPREAD_WORDS[line.kind]}{unusual && <> ({unusual})</>}: <span className="t-preserve-case">{spreadText(line.kjMol)} kJ/mol</span> across {line.count}
        </span>
    )
}

/** Level, program and workflow tool of a group, as one run of text; a missing part is said, never filled in. */
function Where({ item, label }: { item: ShapeTableItem; label: (program: Program) => string }) {
    // The program is named as the method cells of the table name it.
    const programs = structurePrograms(item.method).map(label)
    return (
        <>
            {item.level ? <LevelLabel levelOfTheory={displayLevel(item.level)} link={false} plain /> : "level not recorded"}
            {" · "}
            {programs.length > 0 ? <span className="t-preserve-case">{programs.join(" · ")}</span> : "program not recorded"}
            {item.workflowTool && <>{" · "}<span className="t-preserve-case">{item.workflowTool}</span></>}
        </>
    )
}

/** Group by where the calculations ran: level, program and workflow tool together, so a spread never runs across any of them. */
const levelGrouping = (label: (program: Program) => string): GroupingDef<ShapeTableItem> => ({
    id: "level",
    label: "Level of theory",
    key: groupKey,
    heading: (members) => <Where item={members[0]} label={label} />,
    summary: (members) => groupSpreads(members).map((line) => <Spread key={`${line.kind}-${line.energyKind}`} line={line} />),
})

const kindRank = (type: string): number => {
    const known = KIND_ORDER.indexOf(type)
    return known >= 0 ? known : KIND_ORDER.length
}

/**
 * Every calculation run on one shape and the energy each gave, in one record table. Identical calculations share one
 * row and each keeps its own link. Grouped by level, a group states a spread only between energies of one kind at one
 * level, program and workflow tool, and only for what the filters leave. Nothing is picked or averaged.
 */
export function ShapeEnergies({ rows, otherRows = NO_ROWS, singlePoints, optimisations }: {
    rows: readonly ShapeRow[]
    /** Rows of the other shapes the page holds; they only name a ticked option this shape lacks. */
    otherRows?: readonly ShapeRow[]
    singlePoints: SinglePointsState
    optimisations: SinglePointsState
}) {
    const items = useMemo(() => shapeTableItems(shapeItems(rows), calculationOrder(rows)), [rows])
    const others = useMemo(() => shapeItems(otherRows), [otherRows])
    const facets = useMemo(() => shapeFacetsFor(others) as readonly FacetDef<ShapeTableItem>[], [others])
    const linkNames = useMemo(() => calculationLinkNames(items, items.flatMap((item) => (item.level ? [item.level] : []))), [items])
    const labelOf = useMemo(() => programLabeler(items.map((item) => item.method)), [items])
    const groupings = useMemo(() => [levelGrouping(labelOf)], [labelOf])
    const inline = useMemo(() => inlineForSummaries(items.map((item) => item.method)), [items])
    // A calculation's name among those of its kind, for the name of its method button.
    const names = useMemo(() => {
        const total = new Map<string, number>()
        for (const item of items) total.set(item.type, (total.get(item.type) ?? 0) + 1)
        const seen = new Map<string, number>()
        return new Map(items.map((item): [string, string] => {
            const place = (seen.get(item.type) ?? 0) + 1
            seen.set(item.type, place)
            return [item.ref, (total.get(item.type) ?? 0) > 1 ? `${kindWords(item.type)} ${place}` : kindWords(item.type)]
        }))
    }, [items])
    // The deposit date of each member of identical calculations, only where the dates tell them apart.
    const dates = useMemo(() => {
        const identical = new Map<string, ShapeTableItem[]>()
        for (const item of items) identical.set(shapeIdentity(item), [...(identical.get(shapeIdentity(item)) ?? []), item])
        const out = new Map<string, string>()
        for (const members of identical.values()) {
            const shown = memberDates(members)
            if (shown) members.forEach((member, index) => out.set(member.ref, shown[index]))
        }
        return out
    }, [items])
    const nameOf = (item: ShapeTableItem) => names.get(item.ref) ?? kindWords(item.type)

    const columns = useMemo((): RecordColumn<ShapeTableItem>[] => {
        const energyCell = (item: ShapeTableItem, context: CellContext) => {
            const energy = item.energy
            if (!energy) return <span className="entry-numbers-absent">No energy</span>
            if (energy.hartree === null) return <span className="entry-numbers-absent">{(energy.kind === "sp" ? singlePoints : optimisations).status === "failed" ? "Could not be read" : "Energy not recorded"}</span>
            const value = energyText(energy.hartree, item.digits)
            // One row of identical calculations has no single calculation to link; each member's row has its own.
            return context.collapsed ? <>{value}</> : <ValueLink value={value} full={String(energy.hartree)} to={`/calculations/${item.ref}`} />
        }
        const calculationCell = (item: ShapeTableItem, context: CellContext) => {
            if (context.collapsed) return <span className="record-table-absent">one link each when opened</span>
            const date = dates.get(item.ref)
            return (
                <>
                    <Link className="record-link" to={`/calculations/${item.ref}`} aria-label={linkNames.get(item.ref)}>View</Link>
                    {date && <span className="shape-calc-date">{date}</span>}
                </>
            )
        }
        return [
            recordColumn<ShapeTableItem>({ id: "kind", header: "Kind", priority: 1, value: (item) => kindRank(item.type), cell: (item, context) => kindText(item, nameOf(item).slice(kindWords(item.type).length), Boolean(context.list)) }),
            valueColumn<ShapeTableItem>({
                id: "energy", header: "Energy", unit: "hartree", numeric: true, priority: 1, filter: false, groupRange: false,
                value: (item) => item.energy?.hartree ?? null,
                shown: (item) => (item.energy?.hartree == null ? null : { text: energyText(item.energy.hartree, item.digits) }),
                cell: (item, context) => energyCell(item, context),
            }),
            methodColumn<ShapeTableItem>({
                header: "Method", priority: 1,
                value: (item) => `${shortLine(item.method, inline)}\u0000${item.ref}`,
                cell: (item, context) => (
                    <MethodCell summary={item.method} recordName={nameOf(item)} label={labelOf} open={context.detailOpen} detailId={context.detailId} onToggle={context.toggleDetail} compact={context.compact} plain={context.list} />
                ),
            }),
            {
                id: "tool", header: "Tool", type: "tool", priority: 2,
                value: (item) => item.workflowTool,
                cell: (item) => (item.workflowTool ? <span className="t-preserve-case">{item.workflowTool}</span> : <Dash />),
            },
            { id: "calculations", header: "Calculations", type: "links", priority: 1, cell: calculationCell },
            {
                id: "review", header: "Review", type: "status", priority: 1,
                value: (item) => item.review,
                cell: (item, context) => (item.review ? (context.compact ? <ReviewMark status={item.review} /> : <ReviewChip status={item.review} explain={false} />) : <Dash />),
            },
        ]
    // `nameOf` and the label helpers follow `items`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [items, singlePoints, optimisations, linkNames, dates, labelOf, inline, names])

    return (
        <>
            <p className="note">Every calculation run on this geometry and the energy each gave.</p>
            {/* Its own scope, so two levels of this table that read alike print what tells them apart, as the filter does. */}
            <LevelLabelScope>
                <RecordTable<ShapeTableItem>
                    rows={items}
                    columns={columns}
                    rowId={(item) => `calc-${item.ref}`}
                    caption="Calculations on this geometry and the energy each gave"
                    label="Calculations on this geometry"
                    tableId="shape"
                    facets={facets}
                    groupings={groupings}
                    identity={shapeIdentity}
                    views
                    noun={CALCULATIONS}
                    // A link to a calculation (#calc-<ref>) opens its details and lands on it, after the content above has loaded.
                    openOnHash
                    nameOf={nameOf}
                    listHeading={3}
                    collapsedRecord={(members) => ({ names: kindWords(members[0].type), shared: null })}
                    detail={(item, _members, { compact }) => (
                        <>
                            {compact && item.review && <p className="method-details-line">Review status: {words(item.review)}</p>}
                            <MethodDetails summary={item.method} recordName={nameOf(item)} />
                        </>
                    )}
                />
            </LevelLabelScope>
        </>
    )
}
