import { useEffect, useId, useMemo, useRef, useState } from "react"
import { Link } from "react-router-dom"
import { spreadText, type ShapeCalculation, type ShapeRow, type SpreadLine } from "../domain/conformerGallery"
import { calculationOrder } from "../domain/shapeGrouping"
import { calculationLinkNames, energyText, groupShape, groupSpreads, kindWords, memberDates, shapeItems, shapeRowsOf, USUAL_ENERGY_KIND, type ShapeItem, type ShapeTableRow } from "../domain/shapeTable"
import { baseLabel, qualifierSignature } from "../domain/levelLabel"
import { depositedAs, displayLevel, storedSpelling } from "../domain/methodSummary"
import { words } from "../domain/provenanceFormat"
import { useAnnounce } from "../hooks/useAnnounce"
import type { SinglePointsState } from "../hooks/useSpeciesSinglePoints"
import { LevelLabel, LevelLabelScope } from "./LevelLabel"
import { ReviewChip } from "./ReviewChip"
import { TableScroll } from "./TableScroll"
import { ValueLink } from "./ValueLink"
import { FilterBar, type FacetView } from "./table/FilterBar"
import { FilterChips, FilterSummary, type FilterChip } from "./table/FilterSummary"
import type { FacetOption } from "./table/FacetMenu"
import { applyShapeFilters, offeredNames, SHAPE_FACETS, shapeFacetViews } from "./table/shapeFacets"
import { useTableUrlState, type FacetCheck } from "./table/useTableUrlState"
import "../record-link.css"
import "../record-table.css"

const SPREAD_WORDS = { sp: "single-point energies", opt: "final energies of the optimisation" } as const
const CALCULATIONS = { one: "calculation", many: "calculations" }
const COLUMNS = 4
const NO_ROWS: readonly ShapeRow[] = []

/** Level and program as one run of text; a missing part is said, never filled in. A workflow tool is named when there is one. */
function Where({ calculation, tellApart }: { calculation: ShapeCalculation; tellApart: boolean }) {
    return (
        <>
            {calculation.level
                ? <><LevelLabel levelOfTheory={displayLevel(calculation.level)} program={calculation.program} storedAs={tellApart ? storedSpelling(calculation.level) : null} />{!calculation.program && ", program not recorded"}</>
                : <>level not recorded, {calculation.program ? <span className="t-preserve-case">{calculation.program}</span> : "program not recorded"}</>}
            {calculation.workflowTool && <>, run by <span className="t-preserve-case">{calculation.workflowTool}</span></>}
        </>
    )
}

/** What a header prints of a level: the catalogue spelling, its qualifiers and the program. */
const headerReading = (calculation: ShapeCalculation): string | null => {
    if (!calculation.level) return null
    const shown = displayLevel(calculation.level)
    return [baseLabel(shown), qualifierSignature(shown), calculation.program ?? ""].join("\n")
}

/** The spelling a level is stored under, when the catalogue prints it otherwise. */
function DepositedAs({ calculation }: { calculation: ShapeCalculation }) {
    const stored = calculation.level ? depositedAs(calculation.level) : null
    return stored ? <span className="shape-group-stored">(deposited as <code className="t-preserve-case">{stored}</code>)</span> : null
}

/** The kind of calculation; for an energy, the archive's own kind is added when it is not the usual one for the calculation's type. */
function KindWords({ item }: { item: ShapeItem }) {
    const energy = item.energy
    const unusual = energy?.energyKind && energy.energyKind !== USUAL_ENERGY_KIND[energy.kind] ? words(energy.energyKind) : null
    return <>{kindWords(item.type)}{unusual && <> ({unusual})</>}</>
}

/**
 * A row's calculations: one link for a single calculation; for identical calculations a toggle that lists one link each.
 * A deposit date follows each link only where the members were deposited on different days.
 */
function CalculationLinks({ row, names, open, onToggle }: { row: ShapeTableRow; names: ReadonlyMap<string, string>; open: boolean; onToggle: () => void }) {
    const listId = useId()
    const link = (ref: string) => <Link className="record-link" to={`/calculations/${ref}`} aria-label={names.get(ref)}>View</Link>
    if (row.members.length === 1) return link(row.first.ref)
    const dates = memberDates(row.members)
    return (
        <>
            <button type="button" className="record-table-same-toggle" aria-expanded={open} aria-controls={open ? listId : undefined} onClick={onToggle}>
                <span className="record-table-group-mark" aria-hidden="true">{open ? "▾" : "▸"}</span>{" "}
                {row.members.length} identical calculations
            </button>
            {open && (
                <ul className="shape-calc-members" id={listId}>
                    {row.members.map((member, index) => (
                        <li key={member.ref}>
                            {link(member.ref)}
                            {dates && <span className="shape-calc-date">{dates[index]}</span>}
                        </li>
                    ))}
                </ul>
            )}
        </>
    )
}

function Spread({ line }: { line: SpreadLine }) {
    const unusual = line.energyKind && line.energyKind !== USUAL_ENERGY_KIND[line.kind] ? words(line.energyKind) : null
    return (
        <span className="shape-group-spread">
            spread of {SPREAD_WORDS[line.kind]}{unusual && <> ({unusual})</>}: <span className="t-preserve-case">{spreadText(line.kjMol)} kJ/mol</span> across {line.count}
        </span>
    )
}

function EnergyCell({ item, digits, singlePoints, optimisations }: { item: ShapeItem; digits: number; singlePoints: SinglePointsState; optimisations: SinglePointsState }) {
    const energy = item.energy
    if (!energy) return <span className="shape-energy-absent">No energy</span>
    if (energy.hartree === null) return <span className="shape-energy-absent">{(energy.kind === "sp" ? singlePoints : optimisations).status === "failed" ? "Could not be read" : "Energy not recorded"}</span>
    return <ValueLink value={energyText(energy.hartree, digits)} full={String(energy.hartree)} to={`/calculations/${item.ref}`} />
}

const countOf = (items: readonly ShapeItem[]): string => `${items.length} ${items.length === 1 ? CALCULATIONS.one : CALCULATIONS.many}`

/**
 * Every calculation run on one shape and the energy each gave, in one table grouped by level of theory, program and
 * workflow tool. Identical calculations share one row and each keeps its own link. Nothing is picked or averaged; a spread is stated only between energies of one
 * kind at one level, program and tool, and only for what the filters leave.
 */
export function ShapeEnergies({ rows, otherRows = NO_ROWS, singlePoints, optimisations }: {
    rows: readonly ShapeRow[]
    /** Rows of the other shapes the page holds; they only name a ticked option this shape lacks. */
    otherRows?: readonly ShapeRow[]
    singlePoints: SinglePointsState
    optimisations: SinglePointsState
}) {
    const introId = useId()
    const toolbarRef = useRef<HTMLDivElement | null>(null)
    const announce = useAnnounce()
    const url = useTableUrlState("shape", SHAPE_FACETS)
    const { filters } = url.state
    const order = useMemo(() => calculationOrder(rows), [rows])
    const items = useMemo(() => shapeItems(rows), [rows])
    const shown = useMemo(() => applyShapeFilters(items, filters), [items, filters])
    const groups = useMemo(() => groupShape(items, order), [items, order])
    const shownRefs = useMemo(() => new Set(shown.map((item) => item.ref)), [shown])
    const shownGroups = useMemo(() => groups.flatMap((group) => {
        const inGroup = group.items.filter((item) => shownRefs.has(item.ref))
        return inGroup.length === 0 ? [] : [{ group, inGroup, tableRows: shapeRowsOf(inGroup, order) }]
    }), [groups, shownRefs, order])
    const linkNames = useMemo(() => {
        const tableRows = shownGroups.flatMap((entry) => entry.tableRows)
        return calculationLinkNames(tableRows, tableRows.flatMap((row) => (row.first.level ? [row.first.level] : [])))
    }, [shownGroups])
    // Two headers that print the same level and program, whatever their spelling or ref, are told apart by the deposited spelling in the name of their details button.
    const readAlike = useMemo(() => {
        const seen = new Map<string, number>()
        for (const entry of shownGroups) {
            const reading = headerReading(entry.group.first)
            if (reading) seen.set(reading, (seen.get(reading) ?? 0) + 1)
        }
        return new Set([...seen].filter(([, count]) => count > 1).map(([reading]) => reading))
    }, [shownGroups])
    // Which rows are open is page state, not part of the URL; a row that is no longer shown comes back closed.
    const [opened, setOpened] = useState<ReadonlySet<string>>(new Set())
    const shownKeys = useMemo(() => new Set(shownGroups.flatMap((entry) => entry.tableRows.map((row) => row.first.ref))), [shownGroups])
    if ([...opened].some((key) => !shownKeys.has(key))) setOpened(new Set([...opened].filter((key) => shownKeys.has(key))))
    const flip = (key: string) => setOpened((current) => {
        const next = new Set(current)
        if (!next.delete(key)) next.add(key)
        return next
    })
    // An option the reader ticked keeps its words when another shape does not have it.
    const [names, setNames] = useState<ReadonlyMap<string, string>>(new Map())
    const offered = useMemo(() => offeredNames(shapeFacetViews(items, filters)), [items, filters])
    if (offered.some(([key, label]) => names.get(key) !== label)) setNames(new Map([...names, ...offered]))
    const known = useMemo(
        () => (otherRows.length === 0 ? [] : offeredNames(shapeFacetViews([...items, ...shapeItems(otherRows)], {}))),
        [items, otherRows],
    )
    const allNames = useMemo(() => new Map([...known, ...names]), [known, names])
    const views = useMemo(() => shapeFacetViews(items, filters, allNames), [items, filters, allNames])

    // An older link's values are rewritten to the tokens the facets list now; filters are shared across shapes, so no value is dropped.
    const { reconcileLink } = url
    useEffect(() => {
        const every = [...items, ...shapeItems(otherRows)]
        if (every.length === 0) return
        const facets = Object.fromEntries(SHAPE_FACETS.map((facet): [string, FacetCheck] => [facet.id, {
            known: new Set(every.flatMap((item) => facet.values(item))),
            legacy: facet.legacy ? (value, role) => facet.legacy?.(every, value, role) ?? [] : undefined,
        }]))
        reconcileLink({ facets, complete: false, sortable: new Set() })
    }, [items, otherRows, reconcileLink])

    const focusToolbar = () => { window.setTimeout(() => toolbarRef.current?.querySelector<HTMLElement>(".record-table-facet-button")?.focus(), 0) }
    const toggle = (facetId: string, option: FacetOption) => {
        url.setValues(facetId, (selected) => (option.tokens.some((token) => selected.includes(token))
            ? selected.filter((token) => !option.tokens.includes(token))
            : [...selected, ...option.tokens]))
    }
    const chips: FilterChip[] = views.flatMap((view: FacetView) => view.options.filter((option) => option.ticked).map((option) => ({
        key: `${view.id}:${option.id}`,
        text: `${SHAPE_FACETS.find((facet) => facet.id === view.id)?.chipLabel ?? view.label}: ${option.label}`,
        onRemove: () => {
            url.setValues(view.id, (current) => current.filter((token) => !option.tokens.includes(token)))
            focusToolbar()
        },
    })))
    const filtered = chips.length > 0
    const clear = () => { url.clearAll(); focusToolbar() }

    const wasFiltered = useRef(false)
    useEffect(() => {
        if (filtered) announce(`${shown.length} of ${items.length} calculations shown`)
        else if (wasFiltered.current) announce(`All ${items.length} calculations shown`)
        wasFiltered.current = filtered
    }, [filtered, shown.length, items.length, announce])

    return (
        <>
            <p className="note" id={introId}>Every calculation run on this geometry and the energy each gave, grouped by level of theory.</p>
            <div className="record-table-toolbar" ref={toolbarRef}>
                <FilterBar facets={views} onToggle={toggle} more={views.some((view) => view.more) ? null : undefined} moreCount={views.filter((view) => view.more).reduce((sum, view) => sum + view.selected, 0)} />
                <FilterSummary
                    shown={shown.length}
                    total={items.length}
                    chips={chips}
                    dropped={{ values: 0, sort: false }}
                    noun={CALCULATIONS}
                    empty={filtered && shown.length === 0}
                    onClear={clear}
                />
            </div>
            {/* Its own scope, so two levels of this table that read alike print what tells them apart, as the filter does. */}
            <LevelLabelScope>
                <TableScroll always label="Calculations on this geometry">
                    <table className="data-table shape-calculations-table" aria-labelledby={introId}>
                        <thead>
                            <tr>
                                <th scope="col">Kind</th>
                                <th scope="col">Energy (hartree)</th>
                                <th scope="col">Calculations</th>
                                <th scope="col">Review</th>
                            </tr>
                        </thead>
                        {filtered && shown.length === 0 && (
                            <tbody>
                                <tr>
                                    <td colSpan={COLUMNS} className="shape-empty">
                                        <div className="shape-empty-body">
                                            <p className="record-table-empty-words">No calculation matches these filters.</p>
                                            <div className="record-table-empty-chips"><FilterChips chips={chips} onClear={clear} /></div>
                                        </div>
                                    </td>
                                </tr>
                            </tbody>
                        )}
                        {shownGroups.map(({ group, inGroup, tableRows }) => (
                            <tbody key={group.key}>
                                <tr className="shape-group-header">
                                    <th scope="rowgroup" colSpan={COLUMNS}>
                                        <div className="shape-group-label">
                                            <span className="shape-group-where"><Where calculation={group.first} tellApart={readAlike.has(headerReading(group.first) ?? "")} /></span>
                                            <DepositedAs calculation={group.first} />
                                            <span className="shape-group-count">· {countOf(inGroup)}</span>
                                            {groupSpreads(inGroup).map((line) => <Spread key={`${line.kind}-${line.energyKind}`} line={line} />)}
                                        </div>
                                    </th>
                                </tr>
                                {tableRows.map((row) => (
                                    <tr key={row.first.ref}>
                                        <th scope="row"><KindWords item={row.first} /></th>
                                        <td><EnergyCell item={row.first} digits={row.digits} singlePoints={singlePoints} optimisations={optimisations} /></td>
                                        <td><CalculationLinks row={row} names={linkNames} open={opened.has(row.first.ref)} onToggle={() => flip(row.first.ref)} /></td>
                                        <td>{row.first.review ? <ReviewChip status={row.first.review} explain={false} /> : <span className="shape-energy-absent">Not recorded</span>}</td>
                                    </tr>
                                ))}
                            </tbody>
                        ))}
                    </table>
                </TableScroll>
            </LevelLabelScope>
        </>
    )
}
