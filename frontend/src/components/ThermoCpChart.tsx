import { useMemo, useState } from "react"
import { TableScroll } from "./TableScroll"
import "../thermo-cp-chart.css"
import type { ConformerProjection } from "../api/speciesEntryApi"
import type { ThermoRecord } from "../api/thermoApi"
import { formatTicks, linearScale } from "../domain/chartScale"
import {
    CHART_MARGIN,
    CP_CHART_HEIGHT,
    CP_CHART_WIDTH,
    type CpChartMode,
    type CpChartRenderGroup,
    computeCpValueDomain,
    computeTemperatureDomain,
    groupIdenticalSeries,
    groupLegendLabel,
    niceTicks,
    seriesAbsenceNote,
    seriesColor,
} from "../domain/thermoCpChartLayout"
import {
    buildCpChartSeries,
    THERMO_QUANTITY_STORED_UNIT,
    THERMO_QUANTITY_WORDS,
    thermoDifferencePoints,
    thermoQuantityUnitLabel,
    type CpChartSeries,
    type ThermoQuantity,
} from "../domain/thermoCpSeries"
import { seriesDash } from "../domain/arrheniusChartLayout"
import { JOULES_PER_CALORIE, cpUnitLabel, type CpUnit } from "../domain/thermoNasa"
import { DifferencePanel, type DifferenceSeries, type NotDrawn } from "./compare/DifferencePanel"
import { CurveValues, type CurveColumn } from "./compare/CurveValues"
import { LetterMark } from "./compare/SelectedStrip"
import { SectionHeading } from "./PageSections"

// Visually-hidden but still in the accessible text tree — unlike a `title`
// attribute (hover-only: unreachable by keyboard and not announced by a
// screen reader without extra explicit action), this content is read by
// both. Standard clip-based hidden-but-present pattern; inline so this
// stays a one-file change with no new CSS class.
const visuallyHiddenStyle = {
    position: "absolute",
    top: 0,
    left: 0,
    width: 1,
    height: 1,
    padding: 0,
    margin: -1,
    overflow: "hidden",
    clip: "rect(0,0,0,0)",
    whiteSpace: "nowrap",
    border: 0,
} as const

// ---------------------------------------------------------------------------
// Hand-rolled SVG, no charting library: this project has no plotting
// dependency in `package.json` today and has precedent for hand-rolled SVG
// elsewhere (`GeometryViewer.tsx`), so this follows that precedent rather
// than adding a new npm dependency for one chart.
//
// Cp vs. temperature, per DEPOSITED thermo record, overlaid — never
// combined and never Boltzmann-averaged across conformers. A species entry
// can carry several thermo records (one per conformer observation); the
// chart overlays them so a reader can see whether those conformers AGREE, which a
// single averaged line would hide, and averaging would require relative
// conformer energies this archive largely does not have — this component
// would be computing science, not archiving it. Each record gets its own
// series (`buildCpChartSeries`, `domain/thermoCpSeries.ts`); the series
// tracing to the entry page's currently-selected conformer is highlighted,
// never filtered to.
//
// Colour carries series (conformer) identity; measured-vs-fitted is a
// SHAPE distinction (discrete circle markers vs. a continuous line), never
// a colour distinction — the two axes of "which record" and "measured or
// fitted" stay independently readable rather than needing 2x the series
// colours.
//
// The stored Cp value is always J/mol/K (`cp_j_mol_k` on the wire); the
// cal/mol/K toggle below is a DISPLAY conversion only (`convertCpForDisplay`,
// `domain/thermoNasa.ts`) and never feeds back into anything computed from
// the archive's own numbers — same rule `GeometryDetailPage.tsx`'s Å/bohr
// toggle follows for coordinates.
//
// There is no residuals panel: the archive's stored "measured" points
// reproduce the NASA-7 fit to four decimal places (they were evaluated FROM
// the polynomial), so a residual plot would compare a curve with itself and
// be flat by construction. A residual chart needs measured points genuinely
// INDEPENDENT of the fit; see `domain/thermoNasa.ts`'s own module comment.
// ---------------------------------------------------------------------------

/**
 * A comparison's own drawing of the chart: the records picked, each with the letter, colour and dash the page gave it.
 * Every line runs only inside its own record's range, there is no conformer highlight, and with a reference a panel
 * reads every other record against it.
 */
export type LetteredCurves = {
    /** The letters, one per record of `records`, by thermo ref. A letter's position in the alphabet is its colour and dash. */
    letters: readonly { ref: string; letter: string }[]
    /** The thermo ref of the reference record, or null for none; with none there is no difference panel. */
    reference: string | null
    /** Records that cannot be set against the reference, by thermo ref, and the one reason for each. */
    blocked?: Readonly<Record<string, string>>
    /** The id of the heading naming the chart, for the panel's accessible name. */
    headingId: string
    /** A phone: narrower plots at the same type size. */
    compact?: boolean
}

const letterIndex = (letter: string) => letter.charCodeAt(0) - 65

/** The plot's width on a phone: the whole chart still fits a 390 px page beside its axis column. */
const COMPACT_WIDTH = 320

export function ThermoCpChart({ records, conformers, selectedConformerGroupRef, partialList = false, quantity = "cp", curves }: {
    records: ThermoRecord[]
    /** The records are one page of a longer list, so the chart overlays those, not every deposited record. */
    partialList?: boolean
    conformers: ConformerProjection[]
    selectedConformerGroupRef: string | null
    /** What is drawn against temperature; heat capacity unless a comparison asks for another. */
    quantity?: ThermoQuantity
    /** Given by a comparison page: lettered lines clipped to each record's range, and the difference panel. */
    curves?: LetteredCurves
}) {
    const [unit, setUnit] = useState<CpUnit>("j_mol_k")
    const [mode, setMode] = useState<CpChartMode>("both")

    const letters = curves?.letters
    const built = useMemo(
        () => buildCpChartSeries(records, conformers, selectedConformerGroupRef, unit, { quantity, clip: letters !== undefined }),
        [records, conformers, selectedConformerGroupRef, unit, quantity, letters],
    )
    // A comparison names a line by its letter, never by a conformer or a ref.
    const series = useMemo(() => (letters
        ? built.map((item) => ({ ...item, label: letters.find((entry) => entry.ref === item.thermoRef)?.letter ?? item.label, isSelected: false }))
        : built), [built, letters])
    // One rendered line/legend chip per DISTINCT plotted curve -- several
    // records can share one conformer group and one NASA-7 fit byte-for-byte
    // (see `groupIdenticalSeries`'s own doc comment); collapsing them here
    // is what keeps the legend from reading N identically-labelled chips
    // distinguished only by colour.
    const groups = useMemo(() => groupIdenticalSeries(series), [series])

    const plottable = series.filter((item) => item.hasUsableFit || item.hasMeasuredPoints)
    const anySelected = series.some((item) => item.isSelected)

    if (curves) {
        return (
            <CompareCurves
                series={series} groups={groups} plottable={plottable.length} quantity={quantity} unit={unit} mode={mode} curves={curves}
                onUnit={setUnit} onMode={setMode}
            />
        )
    }

    return (
        <section className="ledger-section cp-chart-section" aria-labelledby="cp-chart-heading">
            <div className="ledger-heading">
                <p className="eyebrow">Derived view</p>
                <SectionHeading id="cp-chart-heading">Heat capacity vs. temperature</SectionHeading>
                <p>
                    {partialList ? "The thermo records on this page" : "Every deposited thermo record"}'s own evaluated points and NASA-7 fit, overlaid — never combined
                    or averaged across conformers. Comparing the lines is how far the conformers actually agree.
                </p>
            </div>

            {plottable.length === 0 ? (
                <p className="empty-projection">
                    No NASA-7 fit or measured points are available to plot for any thermo record deposited on
                    this entry.
                </p>
            ) : (
                <>
                    <ChartControls mode={mode} unit={unit} onModeChange={setMode} onUnitChange={setUnit} />
                    <ChartLegend groups={groups} />
                    <CpPanel groups={groups} mode={mode} unit={unit} anySelected={anySelected} />
                    <AbsenceNotes groups={groups} />
                </>
            )}
        </section>
    )
}

function ChartControls({ mode, unit, onModeChange, onUnitChange, quantity = "cp" }: {
    mode: CpChartMode
    unit: CpUnit
    onModeChange: (mode: CpChartMode) => void
    onUnitChange: (unit: CpUnit) => void
    quantity?: ThermoQuantity
}) {
    return (
        <div className="cp-chart-controls">
            {/* Only heat capacity has a fitted curve to switch off. */}
            {quantity === "cp" && (
                <fieldset className="cp-chart-toggle">
                    <legend>Show</legend>
                    <button type="button" aria-pressed={mode === "raw"} onClick={() => onModeChange("raw")}>Points</button>
                    <button type="button" aria-pressed={mode === "fit"} onClick={() => onModeChange("fit")}>Fit</button>
                    <button type="button" aria-pressed={mode === "both"} onClick={() => onModeChange("both")}>Both</button>
                </fieldset>
            )}
            <fieldset className="cp-chart-toggle">
                <legend>Units</legend>
                <button type="button" aria-pressed={unit === "j_mol_k"} onClick={() => onUnitChange("j_mol_k")}>{thermoQuantityUnitLabel(quantity, "j_mol_k")}</button>
                <button type="button" aria-pressed={unit === "cal_mol_k"} onClick={() => onUnitChange("cal_mol_k")}>{thermoQuantityUnitLabel(quantity, "cal_mol_k")}</button>
            </fieldset>
            {/* Same rule the Å/bohr note follows in geometry-detail.css: names
                the stored unit plainly rather than let the converted column
                imply that's how the archive holds it. */}
            <p className="note cp-chart-unit-note">
                Always stored in {THERMO_QUANTITY_STORED_UNIT[quantity]}; {thermoQuantityUnitLabel(quantity, "cal_mol_k")} here is a display
                conversion only, at 1 cal = {JOULES_PER_CALORIE} J exactly.
            </p>
        </div>
    )
}

function ChartLegend({ groups }: { groups: CpChartRenderGroup[] }) {
    return (
        <ul className="cp-chart-legend" aria-label="Thermo record series">
            {groups.map((group, index) => {
                const isSelected = group.members.some((member) => member.isSelected)
                // Every member's own ref, so a duplicate group's "N
                // identical records" claim is checkable on hover rather
                // than asked to be taken on faith.
                const memberRefs = group.members.map((member) => member.thermoRef).join(", ")
                return (
                    <li
                        key={group.representative.thermoRef}
                        className={isSelected ? "cp-chart-legend-item cp-chart-legend-item--selected" : "cp-chart-legend-item"}
                        data-testid={`legend-${group.representative.thermoRef}`}
                        title={group.members.length > 1 ? memberRefs : undefined}
                    >
                        <span className="cp-chart-swatch" style={{ background: seriesColor(index) }} aria-hidden="true" />
                        <span className="cp-chart-legend-label">{groupLegendLabel(group, groups)}</span>
                        {group.members.length > 1 && (
                            <span style={visuallyHiddenStyle}>{` (records: ${memberRefs})`}</span>
                        )}
                        {isSelected && <span className="cp-chart-legend-flag">selected</span>}
                    </li>
                )
            })}
        </ul>
    )
}

function AbsenceNotes({ groups }: { groups: CpChartRenderGroup[] }) {
    // One note per rendered group, not per record -- a group of identical
    // records that all lack the same thing would otherwise repeat the exact
    // same sentence once per record.
    const notes = groups.map((group) => seriesAbsenceNote(group.representative)).filter((note): note is string => !!note)
    if (notes.length === 0) return null
    return (
        <ul className="cp-chart-absence-notes">
            {notes.map((note) => <li key={note} className="note">{note}</li>)}
        </ul>
    )
}

function ChartAxes({ xTicks, yTicks, xScale, yScale, plotHeight, plotWidth, yTickSuffix = "" }: {
    xTicks: number[]
    yTicks: number[]
    xScale: (value: number) => number
    yScale: (value: number) => number
    plotHeight: number
    plotWidth: number
    yTickSuffix?: string
}) {
    const { top, left } = CHART_MARGIN
    // One decimal precision per AXIS, from that axis's own tick step -- see
    // `formatTicks`'s own docstring for the finding this fixes ("8.50, 10.0,
    // 100" on one axis). The x and y axes are formatted independently since
    // they plot unrelated quantities (temperature vs. Cp) with unrelated
    // steps.
    const yTickLabels = formatTicks(yTicks)
    const xTickLabels = formatTicks(xTicks)
    return (
        <>
            {yTicks.map((tick, index) => (
                <g key={`y-${tick}`}>
                    <line x1={left} x2={left + plotWidth} y1={yScale(tick)} y2={yScale(tick)} className="cp-chart-gridline" />
                    <text x={left - 8} y={yScale(tick)} className="cp-chart-tick-label cp-chart-tick-label--y">
                        {yTickLabels[index]}{yTickSuffix}
                    </text>
                </g>
            ))}
            {xTicks.map((tick, index) => (
                <g key={`x-${tick}`}>
                    <line x1={xScale(tick)} x2={xScale(tick)} y1={top} y2={top + plotHeight} className="cp-chart-gridline" />
                    <text x={xScale(tick)} y={top + plotHeight + 16} className="cp-chart-tick-label cp-chart-tick-label--x">
                        {xTickLabels[index]}
                    </text>
                </g>
            ))}
            <line x1={left} x2={left + plotWidth} y1={top + plotHeight} y2={top + plotHeight} className="cp-chart-axis-line" />
            <line x1={left} x2={left} y1={top} y2={top + plotHeight} className="cp-chart-axis-line" />
        </>
    )
}

function CpPanel({ groups, mode, unit, anySelected, quantity = "cp", curves }: {
    groups: CpChartRenderGroup[]
    mode: CpChartMode
    unit: CpUnit
    anySelected: boolean
    quantity?: ThermoQuantity
    curves?: LetteredCurves
}) {
    // Domains are computed from every UNDERLYING record, not one per
    // group -- collapsing duplicate lines for drawing must never change
    // what temperature/Cp range the axes cover.
    const series = groups.flatMap((group) => group.members)
    const temperatureDomain = computeTemperatureDomain(series)
    const cpDomain = computeCpValueDomain(series, curves ? 0.05 : 0)
    const { top, right, bottom, left } = CHART_MARGIN
    // A comparison draws at a fixed pixel size, so a phone gets a narrower plot and the same type size.
    const width = curves ? (curves.compact ? COMPACT_WIDTH : CP_CHART_WIDTH) : CP_CHART_WIDTH
    const plotWidth = width - left - right
    const plotHeight = CP_CHART_HEIGHT - top - bottom
    const xScale = linearScale(temperatureDomain, [left, left + plotWidth])
    const yScale = linearScale(cpDomain, [top + plotHeight, top])
    const word = THERMO_QUANTITY_WORDS[quantity]
    const unitWords = thermoQuantityUnitLabel(quantity, unit)
    const letterOfSeries = (item: CpChartSeries) => curves?.letters.find((entry) => entry.ref === item.thermoRef)?.letter ?? null

    return (
        <div className={curves ? "cp-chart-panel cp-chart-panel--lettered" : "cp-chart-panel"}>
            <svg
                {...(curves ? { width, height: CP_CHART_HEIGHT } : {})}
                viewBox={`0 0 ${width} ${CP_CHART_HEIGHT}`}
                role="img"
                aria-label={quantity === "cp" ? `Heat capacity versus temperature, in ${cpUnitLabel(unit)}` : `${word} versus temperature, in ${unitWords}`}
                className={curves ? "cp-chart-svg cp-chart-svg--fixed" : "cp-chart-svg"}
            >
                <ChartAxes
                    xTicks={niceTicks(temperatureDomain, 5)}
                    yTicks={niceTicks(cpDomain, 5)}
                    xScale={xScale}
                    yScale={yScale}
                    plotHeight={plotHeight}
                    plotWidth={plotWidth}
                />
                {groups.map((group, index) => {
                    // One line/marker set per rendered group -- a group of
                    // several identical records draws exactly once, using
                    // its representative's data (every member's data is,
                    // by construction, the same data).
                    const item = group.representative
                    const isSelected = group.members.some((member) => member.isSelected)
                    const letter = letterOfSeries(item)
                    const colourIndex = letter === null ? index : letterIndex(letter)
                    const color = seriesColor(colourIndex)
                    const dash = letter === null ? undefined : (seriesDash(colourIndex) || undefined)
                    const dimmed = anySelected && !isSelected
                    const groupClassName = dimmed ? "cp-chart-series cp-chart-series--dimmed" : "cp-chart-series"
                    const strokeWidth = isSelected ? 2.6 : 1.5
                    // With no fitted curve, a comparison joins the deposited points so the line is the record's.
                    const joined = letter !== null && !item.fitted && item.measured.length > 1
                    return (
                        <g
                            key={item.thermoRef}
                            data-testid={`series-${item.thermoRef}`}
                            data-selected={isSelected}
                            {...(letter !== null && { "data-letter": group.members.map((member) => letterOfSeries(member)).join(""), "data-stroke": color })}
                            className={groupClassName}
                        >
                            {joined && (
                                <polyline
                                    data-testid={`line-${item.thermoRef}`}
                                    points={item.measured.map((point) => `${xScale(point.temperatureK)},${yScale(point.cpDisplay)}`).join(" ")}
                                    fill="none"
                                    stroke={color}
                                    strokeWidth={strokeWidth}
                                    strokeDasharray={dash}
                                />
                            )}
                            {mode !== "raw" && item.fitted && (
                                <>
                                    <polyline
                                        data-testid={`fit-low-${item.thermoRef}`}
                                        points={item.fitted.low.map((point) => `${xScale(point.temperatureK)},${yScale(point.cpDisplay)}`).join(" ")}
                                        fill="none"
                                        stroke={color}
                                        strokeWidth={strokeWidth}
                                        strokeDasharray={dash}
                                    />
                                    <polyline
                                        data-testid={`fit-high-${item.thermoRef}`}
                                        points={item.fitted.high.map((point) => `${xScale(point.temperatureK)},${yScale(point.cpDisplay)}`).join(" ")}
                                        fill="none"
                                        stroke={color}
                                        strokeWidth={strokeWidth}
                                        strokeDasharray={dash}
                                    />
                                </>
                            )}
                            {mode !== "fit" && item.measured.map((point, pointIndex) => (
                                <circle
                                    key={`m-${pointIndex}`}
                                    data-testid={`measured-point-${item.thermoRef}-${pointIndex}`}
                                    data-temperature={point.temperatureK}
                                    data-value={point.cpDisplay}
                                    cx={xScale(point.temperatureK)}
                                    cy={yScale(point.cpDisplay)}
                                    r={isSelected ? 4.5 : 3.5}
                                    fill={color}
                                    stroke="var(--surface)"
                                    strokeWidth={1}
                                />
                            ))}
                        </g>
                    )
                })}
            </svg>
            <p className="cp-chart-axis-title cp-chart-axis-title--y">{`${word} (${unitWords})`}</p>
            <p className="cp-chart-axis-title cp-chart-axis-title--x">Temperature (K)</p>
        </div>
    )
}


// ---------------------------------------------------------------------------
// A comparison's curves
// ---------------------------------------------------------------------------

function absenceNoteFor(item: CpChartSeries, quantity: ThermoQuantity): string | null {
    if (quantity === "cp") return seriesAbsenceNote(item)
    if (item.absent) return `${item.label}: ${item.absent}.`
    if (!item.hasMeasuredPoints) return `${item.label}: no deposited ${THERMO_QUANTITY_WORDS[quantity]} points inside this record's range, so nothing is drawn.`
    return null
}

/** What the lettered lines of a comparison draw: each record's deposited points in the unit shown. */
function drawnColumns(series: readonly CpChartSeries[], letterOf: (ref: string) => string): CurveColumn[] {
    return series.map((item) => ({ letter: letterOf(item.thermoRef), points: item.measured.map((point) => ({ x: point.temperatureK, y: point.cpDisplay })) }))
}

/** Each other record minus the reference, at the temperatures where both deposit a point; records the page rules out, or with no shared temperature, are named. */
function differencesOf(series: readonly CpChartSeries[], reference: CpChartSeries, curves: LetteredCurves): { drawn: DifferenceSeries[]; notDrawn: NotDrawn[] } {
    const letterOf = (ref: string) => curves.letters.find((entry) => entry.ref === ref)?.letter ?? ref
    const referenceLetter = letterOf(reference.thermoRef)
    const base = reference.measured.map((point) => ({ temperatureK: point.temperatureK, value: point.cpDisplay }))
    const drawn: DifferenceSeries[] = []
    const notDrawn: NotDrawn[] = []
    for (const item of series) {
        if (item.thermoRef === reference.thermoRef) continue
        const letter = letterOf(item.thermoRef)
        const blocked = curves.blocked?.[item.thermoRef]
        if (blocked) { notDrawn.push({ letter, reason: blocked }); continue }
        const points = thermoDifferencePoints(item.measured.map((point) => ({ temperatureK: point.temperatureK, value: point.cpDisplay })), base)
        if (points.length === 0) { notDrawn.push({ letter, reason: `no temperature at which both ${letter} and ${referenceLetter} deposit a point` }); continue }
        drawn.push({ letter, points: points.map((point) => ({ x: point.temperatureK, y: point.value })) })
    }
    return { drawn, notDrawn }
}

function CompareCurves({ series, groups, plottable, quantity, unit, mode, curves, onUnit, onMode }: {
    series: CpChartSeries[]
    groups: CpChartRenderGroup[]
    plottable: number
    quantity: ThermoQuantity
    unit: CpUnit
    mode: CpChartMode
    curves: LetteredCurves
    onUnit: (unit: CpUnit) => void
    onMode: (mode: CpChartMode) => void
}) {
    const letterOfRef = (ref: string) => curves.letters.find((entry) => entry.ref === ref)?.letter ?? ref
    const notes = groups.map((group) => absenceNoteFor(group.representative, quantity)).filter((note): note is string => !!note)
    const reference = curves.reference === null ? null : series.find((item) => item.thermoRef === curves.reference) ?? null
    // Only heat capacity has a fitted curve to switch off; the other quantities always draw their points and joined line,
    // whatever the heat-capacity control was left on.
    const drawnMode: CpChartMode = quantity === "cp" ? mode : "both"
    const differences = reference ? differencesOf(series, reference, curves) : null
    const word = THERMO_QUANTITY_WORDS[quantity]
    return (
        <div className="cp-chart-compare">
            {plottable === 0 ? (
                <p className="empty-projection">No deposited {word} points or fit are available to draw for the selected records.</p>
            ) : (
                <>
                    <ChartControls mode={mode} unit={unit} onModeChange={onMode} onUnitChange={onUnit} quantity={quantity} />
                    <LetteredLegend groups={groups} letterOf={letterOfRef} />
                    {/* A focusable region when the chart is wider than a narrow screen, so its far end can be reached. */}
                    <TableScroll label={`Chart of ${word}`}>
                        <CpPanel groups={groups} mode={drawnMode} unit={unit} anySelected={false} quantity={quantity} curves={curves} />
                    </TableScroll>
                </>
            )}
            {notes.length > 0 && <ul className="cp-chart-absence-notes">{notes.map((note) => <li key={note} className="note">{note}</li>)}</ul>}
            {reference && differences && <ThermoDifference series={series} reference={reference} differences={differences} quantity={quantity} unit={unit} curves={curves} />}
            <CurveValues
                summary={`Values drawn: ${word}`}
                label={`${word} at each deposited temperature`}
                xHeader="Temperature (K)"
                unit={thermoQuantityUnitLabel(quantity, unit)}
                columns={drawnColumns(series, letterOfRef)}
                reference={reference ? letterOfRef(reference.thermoRef) : null}
                differences={differences?.drawn ?? []}
            />
        </div>
    )
}

function LetteredLegend({ groups, letterOf }: { groups: CpChartRenderGroup[]; letterOf: (ref: string) => string }) {
    return (
        <ul className="cp-chart-legend" aria-label="Selected records">
            {groups.map((group) => {
                const letters = group.members.map((member) => letterOf(member.thermoRef))
                return (
                    <li key={group.representative.thermoRef} className="cp-chart-legend-item" data-testid={`legend-${group.representative.thermoRef}`}>
                        {letters.map((letter) => <LetterMark key={letter} letter={letter} />)}
                        {letters.length > 1 && <span className="cp-chart-legend-label">identical values</span>}
                    </li>
                )
            })}
        </ul>
    )
}

/** The panel of each other record minus the reference, on the x axis of the curves above it. */
function ThermoDifference({ series, reference, differences, quantity, unit, curves }: {
    series: CpChartSeries[]
    reference: CpChartSeries
    differences: { drawn: DifferenceSeries[]; notDrawn: NotDrawn[] }
    quantity: ThermoQuantity
    unit: CpUnit
    curves: LetteredCurves
}) {
    const referenceLetter = curves.letters.find((entry) => entry.ref === reference.thermoRef)?.letter ?? reference.thermoRef
    const word = THERMO_QUANTITY_WORDS[quantity]
    return (
        <DifferencePanel
            heading={`${word}: each record minus ${referenceLetter}`}
            headingId={`${curves.headingId}-difference`}
            reference={referenceLetter}
            series={differences.drawn}
            notDrawn={differences.notDrawn}
            yTitle={`Δ${quantity === "dh" ? `[${word}]` : word} (${thermoQuantityUnitLabel(quantity, unit)})`}
            xTitle="Temperature (K)"
            xDomain={computeTemperatureDomain(series)}
            compact={curves.compact}
            quantity={word}
            minSpan={0.01 * Math.max(0, ...series.flatMap((item) => item.measured.map((point) => Math.abs(point.cpDisplay))))}
        />
    )
}
