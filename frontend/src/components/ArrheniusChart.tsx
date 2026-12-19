import { useId, useState, type ReactNode } from "react"
import { DifferencePanel, type DifferenceSeries, type NotDrawn } from "./compare/DifferencePanel"
import { LetterMark } from "./compare/SelectedStrip"
import { recordWords } from "../domain/recordWords"
import "../arrhenius-chart.css"
import type { ReactionKineticsRecord } from "../api/reactionEntryApi"
import {
    ARRHENIUS_CHART_HEIGHT,
    ARRHENIUS_CHART_MARGIN,
    ARRHENIUS_CHART_WIDTH,
    arrheniusRatioPoints,
    pressureNeedWords,
    referenceNeedSentence,
    type ArrheniusPanel as ArrheniusPanelData,
    type ArrheniusXAxisMode,
    arrheniusLog10AxisTitle,
    arrheniusPanelKey,
    arrheniusPointX,
    arrheniusUnitLabel,
    buildArrheniusChartData,
    convertArrheniusSeriesUnits,
    panelLog10KDomain,
    panelXDomain,
    seriesDash,
} from "../domain/arrheniusChartLayout"
import { arrheniusUnitConversionFactor, FAMILY_NAME } from "../domain/arrheniusUnits"
import { formatTicks, linearScale } from "../domain/chartScale"
import { computeKineticsTable, convertKineticsTableRows, log10Text } from "../domain/kineticsTable"
import { niceTicks, seriesColor } from "../domain/thermoCpChartLayout"
import { Disclosure } from "./Disclosure"
import { QuantityValue, EVALUATED_NOTE } from "./QuantityValue"
import { evaluated } from "../domain/quantityFormat"
import { TableScroll } from "./TableScroll"

// ---------------------------------------------------------------------------
// Hand-rolled SVG, no charting library -- same precedent `ThermoCpChart.tsx`
// follows (see that file's own header comment). One panel per ORDER FAMILY
// (unimolecular/`per_s`, bimolecular, termolecular): unlike Cp records,
// which all share one unit family, kinetics records on one reaction entry
// can legitimately report rate constants in physically different order
// families (a unimolecular record in s⁻¹ beside a bimolecular one in
// cm³ mol⁻¹ s⁻¹), and overlaying those on one y-axis would silently compare
// two different quantities on the same scale. Two records that merely
// differ in WHICH unit of the same family they were deposited in
// (`cm3_mol_s` vs `m3_mol_s`) share ONE panel -- that's the whole point
// of the per-panel unit selector below; grouping them by the raw `A_units`
// token would make them uncomparable on a
// page whose job is comparing deposits.
//
// x = temperature (K) by default, or 1000/T (K⁻¹, high T on the left) when
// the top-level axis-mode control is switched -- one control governs every
// panel at once, since which axis a reader wants is a reading-convention
// choice, not a per-record fact. Either way the x-domain is the UNION of
// every plotted series' own fitted range for that panel; each curve is
// drawn only within ITS OWN `record_min_k..record_max_k`
// (`arrheniusPointX` only re-projects an already-sampled point, it never
// resamples). y = log10(k) -- the Arrhenius equation's own log-linear axis.
//
// Each convertible panel (order family known, more than one unit in it)
// carries its own unit `<select>`, defaulted to the unit most of that
// panel's OWN records were deposited in
// (`arrheniusChartLayout.ts`'s `modalDepositedUnit`). Selecting a different
// unit re-converts every series in the panel via `convertArrheniusSeriesUnits`
// (`domain/arrheniusUnits.ts`'s conversion factor -- NEVER offered across
// order families) and, since the k(T) table must follow the
// same selection, the SAME selection also re-converts that panel's
// records' own k(T) tables (`convertKineticsTableRows`) -- one piece of
// state (`selectedUnitsByPanel` below) feeds both surfaces, so they cannot
// drift apart. A record's OWN deposited unit stays visible regardless of
// the current selection: the legend chip below states it explicitly
// (`series N — ref (deposited: …)`).
//
// PLOG/Chebyshev/falloff-fitted records have no single k(T) curve without a
// stated pressure, and a third-body record's rate depends on a bath-gas
// concentration this page does not plot against -- all four are EXCLUDED
// from every panel and listed by ref and reason instead of silently
// dropped or plotted against an unstated variable (`domain/arrheniusChartLayout.ts`'s
// `buildArrheniusChartData`).
//
// The k(T) TABLE is the chart's own accessible/text equivalent (each panel's
// `role="img"` `aria-label` is a summary sentence, not a substitute for the
// underlying numbers) -- built with the exact same `computeKineticsTable`/
// `arrheniusTermK` maths, reused rather than forked, and shown
// directly beneath the panels in a `Disclosure` per record.
//
// CONTROLS: with only ONE panel (the common case), "applies to every
// panel below" and "this panel only" disambiguate nothing, so a scope
// caption there would be noise.
//
// `onlyPanel` (below) is that common case: when there is EXACTLY one
// panel, the page-wide X-axis control and that one panel's own Y-axis
// control render together as ONE compact row (`ArrheniusControlsRow`, no
// heading, no scope caption -- nothing on the page to disambiguate FROM).
// Two or more panels keep the X-axis control in its own single,
// still-page-wide row (`ArrheniusChart -- the x-axis mode is a SINGLE
// control governing every panel at once` stays true regardless of this
// change: exactly one instance either way, never duplicated per panel),
// with each panel's own compact Y-axis row below it -- NOW naming its
// scope in two words ("all panels" / "this panel"), not a sentence, and
// only rendered at all because a second panel genuinely exists to
// disambiguate against.
//
// The no-alternative-unit reason (`yAxisUnitNote`) is never a sentence
// sitting in the page layout any more: the disabled `<select>` still
// shows the one unit (`ArrheniusYAxisSelect`'s own `hasUnitChoice` --
// "never silently omit the y control" stands unchanged, present but
// compact is the target), and a small, real `<button>` next to it carries
// the full reason via `title` (mouse hover) AND `aria-describedby`
// pointing at a visually-hidden paragraph (screen reader, and a REAL
// interactive element -- unlike the disabled select itself, which native
// HTML excludes from the tab order entirely -- so a sighted keyboard-only
// user can still reach it, not just a mouse or a screen reader).
//
// STYLING: `.arrhenius-chart-
// control` (arrhenius-chart.css) wraps label+select in the SAME
// rounded-chip treatment this chart's own legend already uses
// (`.arrhenius-chart-legend-item`, right above it in the DOM) -- a
// deliberate echo, not a coincidence: the controls should read as another
// piece of this chart's own visual language, not a form control dropped
// on top of it. The `<select>` itself keeps native semantics (no custom
// dropdown widget -- see this component's own accessibility notes above)
// and its own OS-drawn arrow; only its border/background are stripped so
// the surrounding chip reads as the control's boundary. A disabled Y-axis
// control (no alternative unit) gets `.arrhenius-chart-control--disabled`
// -- a quieter fill and hairline, not a dashed/greyed-out look that would
// read as broken -- and keeps the exact same shape and position an
// enabled control has, so "there is a Y control here, it simply has
// nothing to switch to" reads at a glance, per the standing "never
// silently omit the y control" rule above.
// ---------------------------------------------------------------------------

/**
 * A comparison's own drawing of the chart: the records picked, each with the letter, colour and dash the page gave it,
 * the records it cannot draw named in the legend with their reason, and, with a reference, a panel of every other
 * record's k against the reference's.
 */
export type LetteredRates = {
    /** The letters, one per record, by kinetics ref. A letter's position in the alphabet is its colour and dash. */
    letters: readonly { ref: string; letter: string }[]
    /** The kinetics ref of the reference record, or null for none; with none there is no ratio panel. */
    reference: string | null
    /** Records that cannot be set against the reference, by kinetics ref, and the one reason for each. */
    blocked?: Readonly<Record<string, string>>
    /** Temperatures marked on every curve where it has them, so a table of k at those temperatures reads off the curve. */
    fixedTemperatures?: readonly number[]
    /** The id of the heading naming the chart, for the ratio panel's accessible name. */
    headingId: string
    /** A phone: narrower plots at the same type size. */
    compact?: boolean
}

const COMPACT_WIDTH = 320
const letterIndex = (letter: string) => letter.charCodeAt(0) - 65

export function ArrheniusChart({ kinetics, recordNumbers, curves }: { kinetics: ReactionKineticsRecord[]; recordNumbers?: ReadonlyMap<string, number>; curves?: LetteredRates }) {
    const { panels, excluded } = buildArrheniusChartData(kinetics, curves?.fixedTemperatures)
    const letterOfRef = (ref: string) => curves?.letters.find((entry) => entry.ref === ref)?.letter ?? null
    const numbers = recordNumbers ?? new Map(kinetics.map((record, index) => [record.kinetics_ref, index + 1] as const))
    const recordText = (ref: string) => recordWords(numbers.get(ref) ?? 1)

    // ONE control for the whole section (see header comment above) --
    // defaults to temperature in K.
    const [xAxisMode, setXAxisMode] = useState<ArrheniusXAxisMode>("temperature")
    // Per-panel unit selection, keyed by `arrheniusPanelKey` -- lifted to
    // THIS component (not local to a panel's own sub-component) because the
    // k(T) table below, keyed by kinetics_ref rather than by panel, needs
    // to read the very same selection the chart is currently showing.
    const [selectedUnitsByPanel, setSelectedUnitsByPanel] = useState<Record<string, string>>({})

    // The unit each panel is CURRENTLY displaying -- the user's own choice
    // if they've made one for that panel, else the panel's own modal
    // deposited unit, else (unrecorded/unrecognised units) `undefined`.
    // Built once here and handed to both the chart panels and the table
    // below, so neither can read a stale or differently-derived value.
    const displayUnitsByPanelKey = new Map<string, string | undefined>()
    for (const panel of panels) {
        const key = arrheniusPanelKey(panel)
        displayUnitsByPanelKey.set(key, selectedUnitsByPanel[key] ?? panel.defaultUnits)
    }
    const displayUnitsByRef = new Map<string, string | undefined>()
    for (const panel of panels) {
        const displayUnits = displayUnitsByPanelKey.get(arrheniusPanelKey(panel))
        for (const series of panel.series) displayUnitsByRef.set(series.kinetics_ref, displayUnits)
    }

    // Every record whose OWN k(T) table is computable -- the chart's text
    // equivalent set. `computeKineticsTable` (`domain/kineticsTable.ts`)
    // gates on the SAME four conditions `exclusionReasons` below does --
    // plog/chebyshev/falloff/`is_third_body` -- so a record excluded from
    // the CHART for one of those reasons is refused a table too, rather
    // than handing out the same T-only numbers one surface lower on the
    // page (a third-body record excluded from the plot is not tabulated either).
    const tableRecords = kinetics
        .map((record) => ({ record, table: computeKineticsTable(record) }))
        .filter((entry): entry is { record: ReactionKineticsRecord; table: NonNullable<ReturnType<typeof computeKineticsTable>> } => entry.table !== null)

    // See the header comment's own "CONTROLS" section for the reasoning.
    // `onlyPanel` is non-null exactly when there is nothing on the page a
    // scope caption could disambiguate FROM.
    const onlyPanel = panels.length === 1 ? panels[0] : null
    const xAxisSelectId = useId()

    // A comparison names a record it cannot draw in the legend beside the drawn ones, with the one reason.
    const notDrawn = curves ? excluded.map((item) => {
        const record = kinetics.find((candidate) => candidate.kinetics_ref === item.kinetics_ref)
        return { ref: item.kinetics_ref, letter: letterOfRef(item.kinetics_ref) ?? item.kinetics_ref, reason: (record && pressureNeedWords(record)) ?? item.reasons.join("; ") }
    }) : []
    const referenceRecord = curves?.reference ? kinetics.find((record) => record.kinetics_ref === curves.reference) : undefined
    const referenceUndrawn = curves?.reference != null && !panels.some((panel) => panel.series.some((series) => series.kinetics_ref === curves.reference))

    return (
        <div className="arrhenius-chart-section">
            {onlyPanel && (
                <ArrheniusControlsRow>
                    <ArrheniusXAxisSelect id={xAxisSelectId} xAxisMode={xAxisMode} onSelectXAxisMode={setXAxisMode} />
                    <ArrheniusYAxisSelect
                        panel={onlyPanel}
                        selectedUnits={displayUnitsByPanelKey.get(arrheniusPanelKey(onlyPanel))}
                        onSelectUnits={(units) => setSelectedUnitsByPanel((prev) => ({ ...prev, [arrheniusPanelKey(onlyPanel)]: units }))}
                    />
                </ArrheniusControlsRow>
            )}
            {panels.length > 1 && (
                <ArrheniusControlsRow scope="all panels">
                    <ArrheniusXAxisSelect id={xAxisSelectId} xAxisMode={xAxisMode} onSelectXAxisMode={setXAxisMode} />
                </ArrheniusControlsRow>
            )}

            {panels.length === 0 ? (
                <>
                    <p className="empty-projection">
                        No rate coefficient among this reaction entry's kinetics records can be rendered as a single
                        k(T) curve.
                    </p>
                    {notDrawn.length > 0 && <ul className="arrhenius-chart-legend" aria-label="Records not drawn"><NotDrawnItems items={notDrawn} /></ul>}
                </>
            ) : (
                panels.map((panel, panelIndex) => {
                    const key = arrheniusPanelKey(panel)
                    return (
                        <ArrheniusPanelChart
                            key={key}
                            panel={panel}
                            recordText={recordText}
                            xAxisMode={xAxisMode}
                            selectedUnits={displayUnitsByPanelKey.get(key)}
                            onSelectUnits={(units) => setSelectedUnitsByPanel((prev) => ({ ...prev, [key]: units }))}
                            // The single panel's own Y-axis control already
                            // rendered above, combined with X-axis -- never
                            // render it a second time here.
                            ownControls={panel !== onlyPanel}
                            curves={curves}
                            kinetics={kinetics}
                            excluded={excluded}
                            notDrawn={panelIndex === 0 ? notDrawn : []}
                        />
                    )
                })
            )}

            {referenceUndrawn && curves?.reference && referenceRecord && (
                <p className="note" data-testid="arrhenius-reference-not-drawn">{referenceNeedSentence(letterOfRef(curves.reference) ?? curves.reference, referenceRecord) ?? `${letterOfRef(curves.reference) ?? curves.reference}, the reference, is not drawn, so no ratios or differences are formed against it.`}</p>
            )}

            {!curves && excluded.length > 0 && (
                // The `kin_` ref is folded into ONE text run here (a single
                // template string, not a separate leaf element wrapping
                // just the ref) -- `ReactionEntryPage.test.tsx`'s own "every
                // kin_/spe_/net_ ref appears exactly once outside
                // References" convention keys `screen.findByText(ref)` on
                // there being exactly one DOM node whose OWN text is the
                // bare ref; splitting it into its own `<code>` node here
                // would silently create a second such node and break every
                // test in that file using `findByText("kin_test1")` as its
                // "wait for the page" signal.
                <ul className="arrhenius-chart-excluded-notes">
                    {excluded.map((item) => (
                        <li key={item.kinetics_ref} className="note">
                            {`${recordText(item.kinetics_ref)} is not plotted: ${item.reasons.join("; ")}.`}
                        </li>
                    ))}
                </ul>
            )}

            {!curves && tableRecords.length > 0 && (
                <div className="arrhenius-chart-tables">
                    {tableRecords.map(({ record, table }) => {
                        const depositedUnits = record.parameters.A_units ?? null
                        // Falls back to the record's OWN deposited unit
                        // (never to some other unit) when it isn't part of
                        // any panel's selection map for some reason -- this
                        // table must never show a unit the chart never
                        // offered for this exact record.
                        const displayUnits = displayUnitsByRef.get(record.kinetics_ref) ?? depositedUnits
                        const factor = depositedUnits != null && displayUnits != null
                            ? arrheniusUnitConversionFactor(depositedUnits, displayUnits) ?? 1
                            : 1
                        const displayRows = convertKineticsTableRows(table, factor)
                        const unitLabel = displayUnits ? arrheniusUnitLabel(displayUnits) : ""
                        return (
                            <Disclosure
                                key={record.kinetics_ref}
                                // Same one-text-run rule as the excluded-note
                                // above: a bare `<code>{record.kinetics_ref}</code>`
                                // here would be a SECOND leaf node with the
                                // exact text "kin_test1" (the first is the
                                // record card's own "Kinetics ref" fact),
                                // breaking `findByText`'s exact-match
                                // uniqueness assumption used throughout
                                // `ReactionEntryPage.test.tsx`.
                                summary={<code className="data">{`k(T) table — ${recordText(record.kinetics_ref)}`}</code>}
                                count={displayRows.length}
                            >
                                <TableScroll label={`k(T) for ${recordText(record.kinetics_ref)}`}>
                                    <table className="data-table kinetics-k-table" aria-label={`k(T) for ${recordText(record.kinetics_ref)}`}>
                                        <caption>k(T) = A·T^n·exp(−Ea/(R·T)){unitLabel ? `, in ${unitLabel}` : ""}</caption>
                                        <thead>
                                            <tr>
                                                <th scope="col">T (K)</th>
                                                <th scope="col">{unitLabel ? `k (${unitLabel})` : "k"}</th>
                                                <th scope="col">log₁₀ k</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {displayRows.map((row) => (
                                                <tr key={row.temperatureK}>
                                                    <td className="num" data-label="T (K)">{row.temperatureK.toFixed(2)}</td>
                                                    <td className="num" data-label="k"><QuantityValue value={evaluated(row.k)} /></td>
                                                    <td className="num" data-label="log10 k">{log10Text(row.k)}</td>
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </TableScroll>
                                <p className="note">{EVALUATED_NOTE}</p>
                            </Disclosure>
                        )
                    })}
                </div>
            )}
        </div>
    )
}

type NotDrawnItem = { ref: string; letter: string; reason: string }

/** The records a comparison cannot draw, as items of the legend row beside the drawn records' chips. */
function NotDrawnItems({ items }: { items: readonly NotDrawnItem[] }) {
    return (
        <>
            {items.map((item) => (
                <li key={item.ref} className="arrhenius-chart-legend-item arrhenius-chart-not-drawn" data-testid={`arrhenius-not-drawn-${item.ref}`}>
                    <LetterMark letter={item.letter} drawn={false} />
                    {` not drawn: ${item.reason}`}
                </li>
            ))}
        </>
    )
}

function ArrheniusLegend({ panel, recordText, displaySeriesDepositedUnits, letterOf, notDrawn = [] }: {
    notDrawn?: readonly NotDrawnItem[]
    panel: ArrheniusPanelData
    recordText: (ref: string) => string
    displaySeriesDepositedUnits: (ref: string) => string | null
    /** A comparison's letter for a record; null on a page that numbers its records. */
    letterOf?: (ref: string) => string | null
}) {
    return (
        <ul className="arrhenius-chart-legend" aria-label="Kinetics record series">
            {panel.series.map((series, index) => {
                const letter = letterOf?.(series.kinetics_ref) ?? null
                if (letter !== null) {
                    return (
                        <li key={series.kinetics_ref} className="arrhenius-chart-legend-item" data-testid={`arrhenius-legend-${series.kinetics_ref}`}>
                            <LetterMark letter={letter} />
                            <code className="data">{`(deposited: ${arrheniusUnitLabel(displaySeriesDepositedUnits(series.kinetics_ref))})`}</code>
                        </li>
                    )
                }
                return (
                <li key={series.kinetics_ref} className="arrhenius-chart-legend-item" data-testid={`arrhenius-legend-${series.kinetics_ref}`}>
                    <svg className="arrhenius-chart-swatch" viewBox="0 0 28 8" width="28" height="8" aria-hidden="true" data-dash={seriesDash(index) || "solid"}>
                        <line x1="0" y1="4" x2="28" y2="4" stroke={seriesColor(index)} strokeWidth="2.5" strokeDasharray={seriesDash(index) || undefined} />
                    </svg>
                    {/* The ref is folded into ONE text run with the record's
                        OWN deposited unit ("series N — ref (deposited: …)"),
                        never a bare `<code>{series.kinetics_ref}</code>` leaf
                        on its own -- see the excluded-notes comment above
                        for why a second isolated leaf node with the exact
                        ref text breaks `ReactionEntryPage.test.tsx`'s
                        `findByText(ref)` uniqueness assumption. Stating the
                        DEPOSITED unit here (not the panel's currently
                        SELECTED one) keeps an invariant: a record's
                        deposited units must remain visible somewhere on its
                        own surface regardless of what the panel is
                        currently displaying. */}
                    <code className="data">
                        {`series ${index + 1} — ${recordText(series.kinetics_ref)} (deposited: ${arrheniusUnitLabel(displaySeriesDepositedUnits(series.kinetics_ref))})`}
                    </code>
                </li>
                )
            })}
            <NotDrawnItems items={notDrawn} />
        </ul>
    )
}

/**
 * Why this panel's y-axis (unit) control offers no alternative to switch
 * to -- shown NEXT TO a control that is always rendered, never in place of
 * one, so a `per_s` panel does not leave an x-axis control and nothing for y
 * with no explanation. `null` whenever the panel genuinely offers a choice
 * (`availableUnits.length > 1`) -- the control is enabled and no note is
 * shown. The two `null`-`availableUnits`-but-still-rendered cases below are
 * physically different facts and get different, chemist-legible wording:
 * order family 1 (`per_s`) has exactly one unit BY DEFINITION (a
 * unimolecular rate coefficient is s⁻¹, full stop -- there is nothing to
 * convert to, not an oversight), whereas `orderFamily === null` means this
 * file could not place the record's units in any family at all (unrecorded,
 * or a token `arrheniusUnits.ts` doesn't recognise) -- a DIFFERENT kind of
 * "nothing to offer", and conflating the two wordings would overstate one
 * of them as a settled physical fact when it might just be a missing value.
 */
function yAxisUnitNote(panel: ArrheniusPanelData): string | null {
    if (panel.availableUnits.length > 1) return null
    if (panel.orderFamily === 1) {
        return "A unimolecular rate coefficient is reported in s⁻¹ only — there is no other unit it could be converted to."
    }
    return panel.defaultUnits != null
        ? "This record's units aren't recognised, so no alternative unit can be offered."
        : "This record's units weren't recorded, so no alternative unit can be offered."
}

/** The compact controls row -- X-axis alone (2+ panels) or X+Y together
 * (exactly one panel, the common case). No heading, no bordered "section"
 * feel: `.arrhenius-chart-controls` is one thin inline-flex strip. `scope`,
 * when given, is the two/three-word disambiguator a row genuinely needs
 * because something ELSE on the page could be confused with it -- omitted
 * entirely for the single-panel combined row, which has nothing else to
 * be confused with ("applies to every panel below" /
 * "this panel only" distinguish nothing when there is only one panel). */
function ArrheniusControlsRow({ children, scope }: { children: ReactNode; scope?: string }) {
    return (
        <div className="arrhenius-chart-controls">
            {children}
            {scope && <span className="arrhenius-chart-controls-scope">{scope}</span>}
        </div>
    )
}

function ArrheniusXAxisSelect({ id, xAxisMode, onSelectXAxisMode }: {
    id: string
    xAxisMode: ArrheniusXAxisMode
    onSelectXAxisMode: (mode: ArrheniusXAxisMode) => void
}) {
    return (
        <label className="arrhenius-chart-control" htmlFor={id}>
            <span className="arrhenius-chart-control-label">X-axis</span>
            <select
                id={id}
                className="arrhenius-chart-control-select"
                value={xAxisMode}
                onChange={(event) => onSelectXAxisMode(event.target.value as ArrheniusXAxisMode)}
            >
                <option value="temperature">Temperature (K)</option>
                <option value="inverse_temperature">1000 / T (K⁻¹)</option>
            </select>
        </label>
    )
}

/**
 * The Y-axis (unit) control, always rendered, never silently omitted;
 * present-but-compact, not hidden. A panel with a single option
 * (`per_s`'s own family, or an unrecorded/unrecognised panel's empty
 * `availableUnits`) shows the control DISABLED with the one unit it's
 * stuck at, and the reason (`yAxisUnitNote`'s sentence) is
 * on demand rather than printed in the layout: a small, real `<button>` (not just a `title` on the
 * disabled select, which native HTML excludes from the tab order and so
 * a sighted keyboard-only user could never reach) carries the reason via
 * BOTH `title` (mouse hover) and `aria-describedby` pointing at a
 * visually-hidden paragraph (screen reader, and Chrome/Firefox also show
 * a focused element's own `title` as a tooltip, so keyboard focus reveals
 * it too). */
function ArrheniusYAxisSelect({ panel, selectedUnits, onSelectUnits }: {
    panel: ArrheniusPanelData
    selectedUnits: string | undefined
    onSelectUnits: (units: string) => void
}) {
    const selectId = useId()
    const noteId = `${selectId}-note`
    const displayUnits = selectedUnits ?? panel.defaultUnits
    const unitLabel = arrheniusUnitLabel(displayUnits ?? null)
    const hasUnitChoice = panel.availableUnits.length > 1
    const unitNote = yAxisUnitNote(panel)

    return (
        <span className="arrhenius-chart-y-control">
            <label
                className={`arrhenius-chart-control arrhenius-chart-panel-unit-control${hasUnitChoice ? "" : " arrhenius-chart-control--disabled"}`}
                htmlFor={selectId}
            >
                <span className="arrhenius-chart-control-label">Y-axis</span>
                <select
                    id={selectId}
                    className="arrhenius-chart-control-select"
                    aria-label={panel.orderFamily != null ? `Y-axis (${FAMILY_NAME[panel.orderFamily]})` : "Y-axis"}
                    aria-describedby={unitNote ? noteId : undefined}
                    disabled={!hasUnitChoice}
                    value={displayUnits ?? panel.availableUnits[0] ?? ""}
                    onChange={(event) => onSelectUnits(event.target.value)}
                >
                    {hasUnitChoice
                        ? panel.availableUnits.map((units) => (
                            <option key={units} value={units}>{arrheniusUnitLabel(units)}</option>
                        ))
                        : <option value={displayUnits ?? ""}>{unitLabel}</option>}
                </select>
            </label>
            {unitNote && (
                <button type="button" className="arrhenius-chart-unit-reason" title={unitNote} aria-describedby={noteId}>
                    <span aria-hidden="true">?</span>
                    <span className="arrhenius-chart-visually-hidden">Why this unit can't be changed</span>
                </button>
            )}
            {unitNote && <span id={noteId} className="arrhenius-chart-visually-hidden">{unitNote}</span>}
        </span>
    )
}

function ArrheniusPanelChart({ panel, recordText, xAxisMode, selectedUnits, onSelectUnits, ownControls, curves, kinetics, excluded, notDrawn }: {
    notDrawn: readonly NotDrawnItem[]
    curves?: LetteredRates
    kinetics: readonly ReactionKineticsRecord[]
    excluded: readonly { kinetics_ref: string; reasons: string[] }[]
    panel: ArrheniusPanelData
    recordText: (ref: string) => string
    xAxisMode: ArrheniusXAxisMode
    selectedUnits: string | undefined
    onSelectUnits: (units: string) => void
    /** `false` for the one panel already given its own Y-axis control in
     * the combined single-panel row above (`ArrheniusChart`'s `onlyPanel`)
     * -- rendering it again here would duplicate the control. */
    ownControls: boolean
}) {
    const displayUnits = selectedUnits ?? panel.defaultUnits
    // `panel.series` itself, UNCONVERTED, in every place only the
    // temperature range matters (unit conversion never touches
    // `minK`/`maxK`) -- conversion is only applied where log10(k) is
    // actually read (`displaySeries` below).
    const displaySeries = displayUnits != null
        ? panel.series.map((series) => convertArrheniusSeriesUnits(series, displayUnits))
        : panel.series
    const unitLabel = arrheniusUnitLabel(displayUnits ?? null)

    const xDomain = panelXDomain(panel.series, xAxisMode)
    const kDomain = panelLog10KDomain(displaySeries)
    const { top, right, bottom, left } = ARRHENIUS_CHART_MARGIN
    const chartWidth = curves?.compact ? COMPACT_WIDTH : ARRHENIUS_CHART_WIDTH
    const letterOf = (ref: string) => curves?.letters.find((entry) => entry.ref === ref)?.letter ?? null
    const plotWidth = chartWidth - left - right
    const plotHeight = ARRHENIUS_CHART_HEIGHT - top - bottom
    const xScale = linearScale(xDomain, [left, left + plotWidth])
    const yScale = linearScale(kDomain, [top + plotHeight, top])
    const xTicks = niceTicks(xDomain, 5)
    const yTicks = niceTicks(kDomain, 5)
    const xTickLabels = formatTicks(xTicks)
    const yTickLabels = formatTicks(yTicks)

    // A comparison names a record by its letter everywhere, so the plot's name does too.
    const refList = panel.series.map((series) => (curves ? (letterOf(series.kinetics_ref) ?? recordText(series.kinetics_ref)) : recordText(series.kinetics_ref))).join(", ")
    // The axis clause names what x actually is, and -- in the inverse mode
    // -- states BOTH the reading convention (high T at the left) and the
    // straight-line fact, since the
    // `aria-label` is this panel's own accessible substitute for seeing
    // the axis drawn.
    const axisDescription = xAxisMode === "temperature"
        ? "temperature in kelvin"
        : "1000 divided by temperature in inverse kelvin, high temperature at the left; a simple Arrhenius record draws as a straight line on this axis"
    const ariaLabel = `Arrhenius plot, log10 k versus ${axisDescription}, in ${unitLabel}: `
        + `${panel.series.length} record${panel.series.length === 1 ? "" : "s"} (${refList})`

    return (
        <div className="arrhenius-chart-panel-wrap">
            {/* Rendered only when this panel does NOT already have its own
                Y-axis control from the combined single-panel row above
                (`ArrheniusChart`'s `onlyPanel`). "this panel" only means
                something once a second panel exists to tell it apart
                from -- which is exactly the case `ownControls` is true
                for. */}
            {ownControls && (
                <ArrheniusControlsRow scope="this panel">
                    <ArrheniusYAxisSelect panel={panel} selectedUnits={selectedUnits} onSelectUnits={onSelectUnits} />
                </ArrheniusControlsRow>
            )}
            <ArrheniusLegend
                panel={panel}
                recordText={recordText}
                displaySeriesDepositedUnits={(ref) => panel.series.find((series) => series.kinetics_ref === ref)?.depositedUnits ?? null}
                letterOf={curves ? letterOf : undefined}
                notDrawn={notDrawn}
            />
            <div className="arrhenius-chart-panel">
                {/* The y-axis title names the plotted unit.
                    `arrheniusLog10AxisTitle` renders the dimensionally
                    correct ratio form (`log₁₀ [k / <unit>]`, never `log₁₀ k
                    (<unit>)` -- a log cannot itself carry units) and READS
                    `displayUnits`, the same selection state the k(T) table
                    below reads via `displayUnitsByRef`, so the two can never
                    disagree about which unit is shown. There is no separate
                    panel heading restating the unit. */}
                <p className="arrhenius-chart-axis-title arrhenius-chart-axis-title--y">{arrheniusLog10AxisTitle(displayUnits ?? null)}</p>
                {/* A focusable region while the fixed-width chart overflows a narrow panel, so a keyboard can reach its far end. */}
                <TableScroll label="Rate constant against temperature" className="arrhenius-chart-scroll">
                    <svg
                        width={chartWidth}
                        height={ARRHENIUS_CHART_HEIGHT}
                        viewBox={`0 0 ${chartWidth} ${ARRHENIUS_CHART_HEIGHT}`}
                        role="img"
                        aria-label={ariaLabel}
                        className="arrhenius-chart-svg"
                    >
                        {yTicks.map((tick, index) => (
                            <g key={`y-${tick}`}>
                                <line x1={left} x2={left + plotWidth} y1={yScale(tick)} y2={yScale(tick)} className="arrhenius-chart-gridline" />
                                <text x={left - 8} y={yScale(tick)} className="arrhenius-chart-tick-label arrhenius-chart-tick-label--y">
                                    {yTickLabels[index]}
                                </text>
                            </g>
                        ))}
                        {xTicks.map((tick, index) => (
                            <g key={`x-${tick}`}>
                                <line x1={xScale(tick)} x2={xScale(tick)} y1={top} y2={top + plotHeight} className="arrhenius-chart-gridline" />
                                <text x={xScale(tick)} y={top + plotHeight + 16} className="arrhenius-chart-tick-label arrhenius-chart-tick-label--x">
                                    {xTickLabels[index]}
                                </text>
                            </g>
                        ))}
                        <line x1={left} x2={left + plotWidth} y1={top + plotHeight} y2={top + plotHeight} className="arrhenius-chart-axis-line" />
                        <line x1={left} x2={left} y1={top} y2={top + plotHeight} className="arrhenius-chart-axis-line" />
                        {displaySeries.map((series, index) => {
                            const letter = letterOf(series.kinetics_ref)
                            const at = letter === null ? index : letterIndex(letter)
                            return (
                                <g key={series.kinetics_ref}>
                                    <polyline
                                        data-testid={`arrhenius-line-${series.kinetics_ref}`}
                                        {...(letter !== null && { "data-letter": letter })}
                                        points={series.points.map((point) => `${xScale(arrheniusPointX(point, xAxisMode))},${yScale(point.log10k)}`).join(" ")}
                                        fill="none"
                                        stroke={seriesColor(at)}
                                        strokeWidth={1.75}
                                        strokeDasharray={seriesDash(at) || undefined}
                                    />
                                    {letter !== null && (curves?.fixedTemperatures ?? []).map((temperature) => {
                                        const point = series.points.find((candidate) => candidate.temperatureK === temperature)
                                        return point ? (
                                            <circle
                                                key={temperature} data-testid={`arrhenius-mark-${series.kinetics_ref}-${temperature}`} data-temperature={temperature} data-k={point.k}
                                                cx={xScale(arrheniusPointX(point, xAxisMode))} cy={yScale(point.log10k)} r={3.5} fill={seriesColor(at)} stroke="var(--surface)" strokeWidth={1}
                                            />
                                        ) : null
                                    })}
                                </g>
                            )
                        })}
                    </svg>
                    {/* Centred on the PLOT box (left..left+plotWidth), not
                        the full SVG box -- the SVG's own margins are NOT
                        symmetric (left=58 for the y-axis tick labels,
                        right=20), so centring on the full 720px width sits
                        the title ~19px off from the plotted curve's own
                        centre. `marginLeft: left` +
                        `width: plotWidth` gives this paragraph the SAME
                        horizontal box the ticks/curve are drawn in, still
                        inside `.arrhenius-chart-scroll` so it keeps
                        scrolling in lockstep with the SVG. */}
                    <p
                        className="arrhenius-chart-axis-title arrhenius-chart-axis-title--x"
                        style={{ marginLeft: left, width: plotWidth }}
                    >
                        {xAxisMode === "temperature" ? "Temperature (K)" : "1000 / T (K⁻¹)"}
                    </p>
                </TableScroll>
            </div>
            {curves && curves.reference !== null && (
                <RatioPanel
                    curves={curves} reference={curves.reference} panel={panel} kinetics={kinetics} excluded={excluded}
                    xAxisMode={xAxisMode} xDomain={xDomain}
                />
            )}
        </div>
    )
}

/**
 * log10 of each other record's k over the reference's, on the x axis of the curves above. Drawn only in the panel that
 * holds the reference, over each pair's overlapping range. A record the page rules out, in another order family, with
 * no single k(T) or with no overlap is named with its one reason and not drawn.
 */
function RatioPanel({ curves, reference, panel, kinetics, excluded, xAxisMode, xDomain }: {
    curves: LetteredRates
    reference: string
    panel: ArrheniusPanelData
    kinetics: readonly ReactionKineticsRecord[]
    excluded: readonly { kinetics_ref: string; reasons: string[] }[]
    xAxisMode: ArrheniusXAxisMode
    xDomain: readonly [number, number]
}) {
    const referenceSeries = panel.series.find((series) => series.kinetics_ref === reference)
    const recordOf = (ref: string) => kinetics.find((record) => record.kinetics_ref === ref)
    const referenceRecord = recordOf(reference)
    if (!referenceSeries || !referenceRecord) return null
    const letterOf = (ref: string) => curves.letters.find((entry) => entry.ref === ref)?.letter ?? ref
    const referenceLetter = letterOf(reference)
    const drawn: DifferenceSeries[] = []
    const notDrawn: NotDrawn[] = []
    for (const { ref, letter } of curves.letters) {
        if (ref === reference) continue
        const record = recordOf(ref)
        if (!record) continue
        const blocked = curves.blocked?.[ref]
        if (blocked) { notDrawn.push({ letter, reason: blocked }); continue }
        // A record the chart does not draw is already named, with its reason, in the legend above.
        if (excluded.some((item) => item.kinetics_ref === ref)) continue
        const own = panel.series.find((series) => series.kinetics_ref === ref)
        if (!own) { notDrawn.push({ letter, reason: "no rate coefficient curve for this record in this panel" }); continue }
        const factor = own.depositedUnits === null || referenceSeries.depositedUnits === null ? null : arrheniusUnitConversionFactor(own.depositedUnits, referenceSeries.depositedUnits)
        if (factor === null) { notDrawn.push({ letter, reason: "the unit of A is not recorded or not comparable with the reference's" }); continue }
        const points = arrheniusRatioPoints(record, referenceRecord, factor, curves.fixedTemperatures)
        if (points.length === 0) { notDrawn.push({ letter, reason: `no temperature at which both ${letter} and ${referenceLetter} have a fitted rate` }); continue }
        drawn.push({ letter, points: points.map((point) => ({ x: arrheniusPointX(point, xAxisMode), y: point.log10Ratio })) })
    }
    return (
        <DifferencePanel
            heading={`k ratio: each record to ${referenceLetter}`}
            headingId={`${curves.headingId}-ratio-${panel.series[0]?.kinetics_ref ?? "panel"}`}
            reference={referenceLetter}
            series={drawn}
            notDrawn={notDrawn}
            yTitle={`log₁₀(k / k of ${referenceLetter})`}
            xTitle={xAxisMode === "temperature" ? "Temperature (K)" : "1000 / T (K⁻¹)"}
            xDomain={xDomain}
            compact={curves.compact}
            quantity="the rate coefficient"
            minSpan={0.1}
        />
    )
}
