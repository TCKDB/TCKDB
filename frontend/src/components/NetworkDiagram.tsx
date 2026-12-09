import { useId, useRef } from "react"
import "../network-diagram.css"
import type { NetworkChannel, NetworkChannelBarrier, NetworkState, NetworkStateEnergy } from "../api/networkEntryApi"
import { formatTicks, linearScale } from "../domain/chartScale"
import { CHANNELS_TABLE_ID, channelRowId, STATES_TABLE_ID, stateKindWords, stateRowId } from "../domain/networkMap"
import {
    computeNetworkPesLayout,
    energyScaleWords,
    NETWORK_PES_CAPTION_CHAR_WIDTH,
    NETWORK_PES_LEVEL_HALF_WIDTH,
    NETWORK_PES_MARGIN,
    NETWORK_PES_TS_BAR_HALF_WIDTH,
    type NetworkPesPlot,
} from "../domain/networkPesLayout"
import { channelHandle } from "../domain/publicText"
import { niceTicks } from "../domain/thermoCpChartLayout"
import { useOverflows } from "../hooks/useOverflows"

const KIND_CLASS: Record<string, string> = {
    isomerization: "net-pes-kind-isomerization",
    association: "net-pes-kind-association",
    dissociation: "net-pes-kind-dissociation",
    exchange: "net-pes-kind-exchange",
}
const KINDS = Object.keys(KIND_CLASS)

function kindClass(kind: string): string {
    return Object.hasOwn(KIND_CLASS, kind) ? KIND_CLASS[kind] : "net-pes-kind-other"
}

function plural(count: number, one: string, many: string): string {
    return `${count} ${count === 1 ? one : many}`
}

function Legend({ plot }: { plot: NetworkPesPlot }) {
    const wells = plot.levels.filter((level) => level.isWell).length
    const apart = plot.levels.length - wells
    const kindCounts = new Map<string, number>()
    for (const saddle of plot.saddles) kindCounts.set(saddle.kind, (kindCounts.get(saddle.kind) ?? 0) + 1)
    const kinds = [...KINDS, ...[...kindCounts.keys()].filter((kind) => !KINDS.includes(kind))].filter((kind) => kindCounts.has(kind))
    const dashed = plot.saddles.filter((saddle) => !saddle.hasKinetics).length
    return (
        <ul className="net-pes-legend" aria-label="What the marks mean">
            {wells > 0 && (
                <li>
                    <svg width="22" height="10" viewBox="0 0 22 10" aria-hidden="true"><line x1="2" y1="5" x2="20" y2="5" className="net-pes-level net-pes-level--well" /></svg>
                    {plural(wells, "state", "states")}: a stable molecule
                </li>
            )}
            {apart > 0 && (
                <li>
                    <svg width="22" height="10" viewBox="0 0 22 10" aria-hidden="true"><line x1="2" y1="5" x2="20" y2="5" className="net-pes-level net-pes-level--apart" /></svg>
                    {plural(apart, "state", "states")}: molecules apart
                </li>
            )}
            {plot.saddles.length > 0 && (
                <li>
                    <svg width="22" height="10" viewBox="0 0 22 10" aria-hidden="true"><line x1="4" y1="5" x2="18" y2="5" className="net-pes-ts-bar net-pes-kind-isomerization" /></svg>
                    {plural(plot.saddles.length, "transition state", "transition states")} with a deposited barrier
                </li>
            )}
            {kinds.map((kind) => (
                <li key={kind}>
                    <span className={`net-pes-swatch ${kindClass(kind)}`} aria-hidden="true" />
                    {kind}: {plural(kindCounts.get(kind)!, "channel", "channels")}
                </li>
            ))}
            {dashed > 0 && (
                <li>
                    <svg width="22" height="10" viewBox="0 0 22 10" aria-hidden="true"><line x1="4" y1="5" x2="18" y2="5" className="net-pes-ts-bar net-pes-ts-bar--dashed net-pes-kind-other" /></svg>
                    {dashed} dashed: no rate deposited
                </li>
            )}
        </ul>
    )
}

/**
 * The network's energies as a level diagram: a bar per state at its deposited energy, and a short bar for a channel's
 * transition state only where a barrier is deposited. Left-to-right position carries no meaning. The states and
 * channels tables carry the same facts as text. It draws what the page already read; it requests nothing.
 */
export function NetworkDiagram({ states, channels, stateEnergies, channelBarriers, solveRefs, unavailable }: {
    states: NetworkState[]
    channels: NetworkChannel[]
    stateEnergies: NetworkStateEnergy[] | null
    channelBarriers: NetworkChannelBarrier[] | null
    solveRefs: readonly string[]
    /** The solve exists but its energies could not be read. */
    unavailable: boolean
}) {
    const captionId = useId()
    const boxRef = useRef<HTMLDivElement | null>(null)
    const overflows = useOverflows(boxRef)

    if (unavailable) return <p className="empty-projection">The energies of this network&apos;s solve could not be read here, so no energy diagram is drawn.</p>
    const barriers = channelBarriers ?? []
    const layout = computeNetworkPesLayout(states, stateEnergies ?? [], channels, barriers)
    if (layout.kind === "none") return <p className="empty-projection">No energies are deposited for this network, so no energy diagram is drawn.</p>
    if (layout.kind === "mixed") {
        return <p className="empty-projection">The deposited energies are not on one scale, so they are not drawn together. See the energy tables.</p>
    }

    const stateLabel = new Map(states.map((state) => [state.composition_hash, state.composition.state_label || "unnamed state"]))
    const words = energyScaleWords(layout.scale.zero, layout.scale.correction)
    const axisTitle = `kJ/mol, ${words.zero}, ${words.correction}`
    const barrierKeys = new Set(barriers.map((row) => row.channel_key))
    const withoutBarrier = channels.filter((channel) => channel.channel_key == null || !barrierKeys.has(channel.channel_key)).length
    const connectedCount = layout.levels.length - layout.isolatedStateHashes.length
    const solveSource = solveRefs.length > 1
        ? `Drawn from solve 1 of ${solveRefs.length}, the first in the archive's order. The other solves' energies are not drawn.`
        : null

    const yScale = linearScale(layout.yDomain, [layout.plotBottom, layout.plotTop])
    const yTicks = niceTicks(layout.yDomain, 5)
    const yTickLabels = formatTicks(yTicks)
    const plotLeft = NETWORK_PES_MARGIN.left
    const plotRight = layout.width - NETWORK_PES_MARGIN.right

    const connected = layout.levels.filter((level) => !level.isUnconnected)
    const unconnected = layout.levels.filter((level) => level.isUnconnected)
    const dividerX = connected.length > 0 && unconnected.length > 0
        ? (Math.max(...connected.map((level) => level.x)) + Math.min(...unconnected.map((level) => level.x))) / 2
        : null

    return (
        <figure className="net-pes" aria-describedby={`${captionId} ${STATES_TABLE_ID} ${CHANNELS_TABLE_ID}`}>
            <div
                className="net-pes-box"
                ref={boxRef}
                {...(overflows ? { tabIndex: 0, role: "region", "aria-label": "Energy diagram, scrolls sideways" } : {})}
            >
                <svg
                    className="net-pes-svg"
                    width={layout.width}
                    height={layout.height}
                    viewBox={`0 0 ${layout.width} ${layout.height}`}
                    role="group"
                    aria-labelledby={captionId}
                >
                    <g aria-hidden="true">
                        {yTicks.map((tick, index) => (
                            <g key={`y-${tick}`}>
                                <line x1={plotLeft} x2={plotRight} y1={yScale(tick)} y2={yScale(tick)} className="net-pes-gridline" />
                                <text x={plotLeft - 10} y={yScale(tick)} className="net-pes-tick-label">{yTickLabels[index]}</text>
                            </g>
                        ))}
                        <line x1={plotLeft} x2={plotLeft} y1={layout.plotTop} y2={layout.plotBottom} className="net-pes-axis-line" />
                        <text x={plotLeft} y={20} className="net-pes-axis-title">{axisTitle}</text>
                        {dividerX != null && <line x1={dividerX} x2={dividerX} y1={layout.plotTop} y2={layout.plotBottom} className="net-pes-divider" />}
                    </g>

                    <g>
                        {layout.saddles.map((saddle) => {
                            const barLeftX = saddle.peakX - NETWORK_PES_TS_BAR_HALF_WIDTH
                            const barRightX = saddle.peakX + NETWORK_PES_TS_BAR_HALF_WIDTH
                            const sourceEdgeX = saddle.sourceX <= saddle.sinkX ? barLeftX : barRightX
                            const sinkEdgeX = saddle.sourceX <= saddle.sinkX ? barRightX : barLeftX
                            const handle = channelHandle(saddle.channelKey)
                            const dashed = saddle.hasKinetics ? "" : " net-pes-ts-bar--dashed"
                            const dashedConnector = saddle.hasKinetics ? "" : " net-pes-connector--dashed"
                            return (
                                <a
                                    key={saddle.channelIndex}
                                    href={`#${channelRowId(saddle.channelIndex)}`}
                                    className="net-pes-link"
                                    aria-label={`Transition state of channel ${saddle.channelIndex + 1}, ${saddle.kind}, at ${saddle.heightKjMol.toFixed(1)} kJ/mol, `
                                        + `between ${saddle.sourceLabel} and ${saddle.sinkLabel}${saddle.hasKinetics ? "" : ", no rate deposited"}`}
                                >
                                    <polyline
                                        points={`${saddle.sourceLegX},${saddle.sourceY} ${sourceEdgeX},${saddle.peakY}`}
                                        data-channel-key={handle}
                                        className={`net-pes-connector ${kindClass(saddle.kind)}${dashedConnector}`}
                                    />
                                    <line
                                        x1={barLeftX}
                                        x2={barRightX}
                                        y1={saddle.peakY}
                                        y2={saddle.peakY}
                                        data-channel-key={handle}
                                        className={`net-pes-ts-bar ${kindClass(saddle.kind)}${dashed}`}
                                    />
                                    <polyline
                                        points={`${sinkEdgeX},${saddle.peakY} ${saddle.sinkLegX},${saddle.sinkY}`}
                                        data-channel-key={handle}
                                        className={`net-pes-connector ${kindClass(saddle.kind)}${dashedConnector}`}
                                    />
                                    <text x={saddle.peakX} y={saddle.peakY - 10} textAnchor="middle" className="net-pes-peak-label">{saddle.heightKjMol.toFixed(1)}</text>
                                </a>
                            )
                        })}
                    </g>

                    <g>
                        {layout.levels.map((level) => {
                            const energyCaption = `${level.energyKjMol.toFixed(1)} kJ/mol`
                            const energyHalf = (energyCaption.length * NETWORK_PES_CAPTION_CHAR_WIDTH) / 2
                            const labelHalf = (level.label.length * NETWORK_PES_CAPTION_CHAR_WIDTH) / 2
                            return (
                                <a
                                    key={level.compositionHash}
                                    href={`#${stateRowId(level.compositionHash)}`}
                                    className="net-pes-link"
                                    aria-label={`State ${level.label}, ${energyCaption}, ${stateKindWords(level.isWell ? "well" : "bimolecular")}`}
                                >
                                    <line
                                        x1={level.x - NETWORK_PES_LEVEL_HALF_WIDTH}
                                        x2={level.x + NETWORK_PES_LEVEL_HALF_WIDTH}
                                        y1={level.y}
                                        y2={level.y}
                                        className={`net-pes-level ${level.isWell ? "net-pes-level--well" : "net-pes-level--apart"}`}
                                    />
                                    <rect aria-hidden="true" x={level.x - energyHalf - 2} y={level.y - 23} width={energyHalf * 2 + 4} height={14} className="net-pes-backing" />
                                    <rect aria-hidden="true" x={level.x - labelHalf - 2} y={level.y + 10} width={labelHalf * 2 + 4} height={14} className="net-pes-backing" />
                                    <text x={level.x} y={level.y - 12} textAnchor="middle" className="net-pes-level-value">{energyCaption}</text>
                                    <text x={level.x} y={level.y + 20} textAnchor="middle" className="net-pes-level-label t-preserve-case">{level.label}</text>
                                </a>
                            )
                        })}
                    </g>
                </svg>
            </div>
            <figcaption id={captionId} className="net-pes-caption">
                <p>Left to right position carries no meaning; it is not a reaction coordinate.</p>
                <p>{`Energies are in ${axisTitle}.`}</p>
                {solveSource && <p>{solveSource}</p>}
                {layout.missingEnergyHashes.length > 0 && (
                    <p>{`No energy deposited for: ${layout.missingEnergyHashes.map((hash) => stateLabel.get(hash)).join(", ")}; not drawn.`}</p>
                )}
                {withoutBarrier > 0 && (
                    <p>{`${plural(withoutBarrier, "channel has", "channels have")} no deposited barrier and ${withoutBarrier === 1 ? "is" : "are"} not drawn as a transition state.`}</p>
                )}
                {dividerX != null && (
                    <p>
                        {`${layout.isolatedStateHashes.length} of ${layout.levels.length} plotted state${layout.levels.length === 1 ? "" : "s"} `
                            + `${layout.isolatedStateHashes.length === 1 ? "is" : "are"} not connected by any deposited barrier to another plotted state and `
                            + `${layout.isolatedStateHashes.length === 1 ? "is" : "are"} shown right of the dashed divider.`}
                    </p>
                )}
                {connectedCount > 0 && layout.components.some((component) => component.usedSpanningTree) && (
                    <p>Deposited barriers join some states in a cycle, so their left to right order is arbitrary and a connector may cross another.</p>
                )}
            </figcaption>
            {overflows && <p className="net-pes-hint">Scroll sideways inside the box to see the whole diagram.</p>}
            <Legend plot={layout} />
            {layout.excludedSaddles.length > 0 && (
                <ul className="net-pes-excluded">
                    {layout.excludedSaddles.map((item, index) => (
                        <li key={index}>
                            {item.sourceLabel && item.sinkLabel
                                ? `Not drawn, ${item.sourceLabel} and ${item.sinkLabel}: ${item.reason}.`
                                : `A deposited barrier is not drawn: ${item.reason}.`}
                        </li>
                    ))}
                </ul>
            )}
        </figure>
    )
}
