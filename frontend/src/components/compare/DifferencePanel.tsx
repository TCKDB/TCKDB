import "../../compare.css"
import { formatTicks, linearScale, domainWithPadding } from "../../domain/chartScale"
import { seriesDash } from "../../domain/arrheniusChartLayout"
import { niceTicks, seriesColor } from "../../domain/thermoCpChartLayout"
import { TableScroll } from "../TableScroll"
import { LetterMark } from "./SelectedStrip"

/** One record's line in a difference panel: its letter and the points, x already in the axis' own unit. */
export type DifferenceSeries = { letter: string; points: { x: number; y: number }[] }

/** A record the panel does not draw, and the one reason. */
export type NotDrawn = { letter: string; reason: string }

const WIDTH = 720
const PHONE_WIDTH = 320
const HEIGHT = 220
const MARGIN = { top: 12, right: 20, bottom: 36, left: 58 } as const

const indexOf = (letter: string) => letter.charCodeAt(0) - 65

/**
 * What the other records are against the reference the reader chose, on the same x axis as the curves above it: one
 * lettered line per record, a line at zero, and the records it cannot draw named with their reason. It exists only
 * when there is a reference. Each line runs only where both records have a value; nothing is carried past either range.
 * The size is fixed in pixels so the tick text never shrinks.
 */
export function DifferencePanel({ heading, headingId, reference, series, notDrawn, yTitle, xTitle, xDomain, compact = false, quantity, minSpan = 1e-6 }: {
    heading: string
    headingId: string
    /** The letter of the reference record. */
    reference: string
    series: readonly DifferenceSeries[]
    notDrawn: readonly NotDrawn[]
    yTitle: string
    /** The least span of the y axis, so a difference of round-off is not drawn as a trend. */
    minSpan?: number
    xTitle: string
    xDomain: readonly [number, number]
    /** A phone: a narrower plot, not a shrunken one. */
    compact?: boolean
    /** What the lines are, for the accessible name: "heat capacity", "k". */
    quantity: string
}) {
    const width = compact ? PHONE_WIDTH : WIDTH
    const plotWidth = width - MARGIN.left - MARGIN.right
    const plotHeight = HEIGHT - MARGIN.top - MARGIN.bottom
    const values = [0, ...series.flatMap((entry) => entry.points.map((point) => point.y))]
    const yDomain = domainWithPadding(values, 0.15, minSpan)
    const x = linearScale([xDomain[0], xDomain[1]], [MARGIN.left, MARGIN.left + plotWidth])
    const y = linearScale(yDomain, [MARGIN.top + plotHeight, MARGIN.top])
    const xTicks = niceTicks([xDomain[0], xDomain[1]], compact ? 3 : 5)
    const yTicks = niceTicks(yDomain, 4)
    const xLabels = formatTicks(xTicks)
    const yLabels = formatTicks(yTicks)
    return (
        <section className="compare-curve-panel" aria-labelledby={headingId}>
            <h3 id={headingId} className="t-heading-3">{heading}</h3>
            {series.length > 0 ? (
                <TableScroll label={heading} className="compare-curve-scroll">
                    <p className="compare-curve-axis-title t-preserve-case">{yTitle}</p>
                    <svg
                        width={width} height={HEIGHT} viewBox={`0 0 ${width} ${HEIGHT}`} role="img" className="compare-curve-svg"
                        aria-label={`${yTitle}: ${quantity} of ${series.map((entry) => entry.letter).join(", ")} against the reference ${reference}`}
                    >
                        {yTicks.map((tick, index) => (
                            <g key={`y-${tick}`}>
                                <line x1={MARGIN.left} x2={MARGIN.left + plotWidth} y1={y(tick)} y2={y(tick)} className="compare-curve-grid" />
                                <text x={MARGIN.left - 8} y={y(tick)} className="compare-curve-tick compare-curve-tick--y">{yLabels[index]}</text>
                            </g>
                        ))}
                        {xTicks.map((tick, index) => (
                            <g key={`x-${tick}`}>
                                <line x1={x(tick)} x2={x(tick)} y1={MARGIN.top} y2={MARGIN.top + plotHeight} className="compare-curve-grid" />
                                <text x={x(tick)} y={MARGIN.top + plotHeight + 16} className="compare-curve-tick compare-curve-tick--x">{xLabels[index]}</text>
                            </g>
                        ))}
                        <line x1={MARGIN.left} x2={MARGIN.left + plotWidth} y1={MARGIN.top + plotHeight} y2={MARGIN.top + plotHeight} className="compare-curve-axis" />
                        <line x1={MARGIN.left} x2={MARGIN.left} y1={MARGIN.top} y2={MARGIN.top + plotHeight} className="compare-curve-axis" />
                        <line x1={MARGIN.left} x2={MARGIN.left + plotWidth} y1={y(0)} y2={y(0)} className="compare-curve-zero" data-testid="difference-zero" />
                        {series.map((entry) => (
                            <g key={entry.letter} data-testid={`difference-${entry.letter}`}>
                                <polyline
                                    data-points={entry.points.map((point) => `${point.x}:${point.y}`).join(" ")}
                                    points={entry.points.map((point) => `${x(point.x)},${y(point.y)}`).join(" ")}
                                    fill="none" stroke={seriesColor(indexOf(entry.letter))} strokeWidth={1.75} strokeDasharray={seriesDash(indexOf(entry.letter)) || undefined}
                                />
                                {entry.points.length <= 24 && entry.points.map((point, at) => (
                                    <circle key={at} cx={x(point.x)} cy={y(point.y)} r={3} fill={seriesColor(indexOf(entry.letter))} stroke="var(--surface)" strokeWidth={1} data-x={point.x} data-y={point.y} />
                                ))}
                            </g>
                        ))}
                    </svg>
                    <p className="compare-curve-axis-title">{xTitle}</p>
                </TableScroll>
            ) : <p className="note">Nothing to draw against the reference {reference}.</p>}
            <ul className="compare-curve-legend" aria-label={`Lines in ${heading}`}>
                {series.map((entry) => <li key={entry.letter} className="compare-curve-legend-item"><LetterMark letter={entry.letter} /> against {reference}</li>)}
                {notDrawn.map((entry) => <li key={entry.letter} className="compare-curve-legend-item"><LetterMark letter={entry.letter} drawn={false} /> not drawn: {entry.reason}</li>)}
            </ul>
        </section>
    )
}
