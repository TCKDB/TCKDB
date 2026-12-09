import type { NetworkChannel, NetworkChannelBarrier, NetworkState, NetworkStateEnergy } from "../api/networkEntryApi"
import { domainWithPadding, linearScale } from "./chartScale"

/**
 * Layout for the network energy-level diagram. A state is a level bar at its deposited energy. A channel is a
 * transition-state bar only when a barrier row is deposited for it, at the source energy plus the forward barrier.
 * Horizontal position comes from which states the accepted barriers connect; it is never a reaction coordinate.
 *
 * A barrier is left out, with a reason, when its channel is not on the network, its channel already has a barrier,
 * its channel starts and ends at one state, it is on a different energy scale from the states, an end state has no
 * energy, or its forward and reverse sides disagree by more than the tolerance below.
 *
 * Connectivity layout: the states joined by accepted barriers form components. Each component is rooted at its most
 * connected state and walked outward, each state on its own slot between its children's subtrees. A cycle is laid out
 * from a spanning tree. Where that leaves a connector crossing another or an unrelated state, child orders, and for a
 * small component every left to right order with the gaps between neighbours opened wider where that helps, are
 * scored on the drawn geometry and the fewest defects win. Width counts too: a component wider than a desktop page
 * costs more than two crossings, so some networks are drawn with a crossing, and the plot says so. Components sit left
 * to right, largest first. A state with an energy and no accepted barrier is placed in its own group at the right, in
 * energy order.
 */

export const NETWORK_PES_HEIGHT = 460
export const NETWORK_PES_MARGIN = { top: 40, right: 40, bottom: 72, left: 72 } as const
export const NETWORK_PES_BASE_WIDTH = 760
/** Pixels per x slot, and the least gap between two adjacent captions. */
export const NETWORK_PES_LEVEL_GAP = 130
export const NETWORK_PES_LEVEL_HALF_WIDTH = 34
export const NETWORK_PES_TS_BAR_HALF_WIDTH = 24
const COMPONENT_GAP_SLOTS = 1
/** Advance width of one character of the 13px monospace the captions use. */
export const NETWORK_PES_CAPTION_CHAR_WIDTH = 7.8
export const NETWORK_PES_CAPTION_PAD = 14
const Y_DOMAIN_PADDING_FRACTION = 0.14
/** A barrier is consistent when source + forward equals sink + reverse to within this many kJ/mol. */
export const NETWORK_PES_BARRIER_TOLERANCE_KJ_MOL = 0.05
const LEVEL_VERTICAL_BAND_PX = 40
const LEVEL_NUDGE_STEP_PX = 26
const LEVEL_DECLUTTER_MAX_ATTEMPTS = 20
const PEAK_COLLISION_PX = 34
const PEAK_NUDGE_STEP_PX = 22

const UNRESOLVED_STATE_LABEL = "unresolved state"

/** The words a state is called on the diagram: its SMILES label, or one fixed phrase when it has none. */
export function pesStateLabel(state: NetworkState): string {
    return state.composition.state_label || UNRESOLVED_STATE_LABEL
}

/** Widest string under a level: its label or its energy caption. */
export function pesLevelCaptionWidth(label: string, energyKjMol: number): number {
    return Math.max(label.length, `${energyKjMol.toFixed(1)} kJ/mol`.length) * NETWORK_PES_CAPTION_CHAR_WIDTH
}

const ZERO_WORDS: Record<string, string> = {
    lowest_state: "relative to the lowest state",
    entrance_channel: "relative to the entrance channel",
    separated_reactants: "relative to the separated reactants",
    absolute: "absolute, not shifted",
    other: "on a zero the deposit describes, not shown here",
}

const CORRECTION_WORDS: Record<string, string> = {
    electronic_only: "electronic energies only",
    electronic_plus_zpe: "electronic plus zero-point energy",
    atom_and_bond_corrected: "zero-point energy plus atom and bond corrections",
    thermal_enthalpy_298k: "enthalpy at 298.15 K",
    other: "with corrections the deposit describes, not shown here",
}

/** TCKDB's words for a deposited zero and correction. A token it does not know reads as `other`; a note is never used. */
export function energyScaleWords(zero: string, correction: string): { zero: string; correction: string } {
    return {
        zero: Object.hasOwn(ZERO_WORDS, zero) ? ZERO_WORDS[zero] : ZERO_WORDS.other,
        correction: Object.hasOwn(CORRECTION_WORDS, correction) ? CORRECTION_WORDS[correction] : CORRECTION_WORDS.other,
    }
}

export interface NetworkPesLevel {
    compositionHash: string
    label: string
    kind: string
    isWell: boolean
    energyKjMol: number
    x: number
    y: number
    /** True when no accepted barrier ends at this state. */
    isUnconnected: boolean
}

export interface NetworkPesSaddle {
    /** Never rendered as text; only an opaque handle of it reaches the page. */
    channelKey: string | null
    /** 0-based position in the served channel list, the number the map and the channels table use. */
    channelIndex: number
    kind: string
    hasKinetics: boolean
    sourceHash: string
    sinkHash: string
    sourceLabel: string
    sinkLabel: string
    heightKjMol: number
    sourceX: number
    sourceY: number
    sinkX: number
    sinkY: number
    /** Where each connector touches its state: the near end of that state's bar, kept short of the next state. */
    sourceLegX: number
    sinkLegX: number
    /** Centre of the transition-state bar. */
    peakX: number
    peakY: number
}

/** A deposited barrier left off the diagram, and why. */
export interface NetworkPesExclusion {
    sourceLabel: string | null
    sinkLabel: string | null
    reason: string
}

export interface NetworkPesComponent {
    rootHash: string
    hashes: string[]
    isTree: boolean
    usedSpanningTree: boolean
}

export interface NetworkPesPlot {
    kind: "plot"
    width: number
    height: number
    yDomain: [number, number]
    plotTop: number
    plotBottom: number
    /** The one zero and correction every plotted energy is deposited on. */
    scale: { zero: string; correction: string }
    levels: NetworkPesLevel[]
    saddles: NetworkPesSaddle[]
    excludedSaddles: NetworkPesExclusion[]
    /** States with no deposited energy, in served order. They have no level. */
    missingEnergyHashes: string[]
    components: NetworkPesComponent[]
    isolatedStateHashes: string[]
    /** True when one drawn connector crosses another, or a state's bar or caption that is not its own end. */
    connectorsCross: boolean
}

/** `none`: no state has an energy. `mixed`: the state energies are on more than one scale, so no one axis fits. */
export type NetworkPesLayout = NetworkPesPlot | { kind: "none" } | { kind: "mixed" }

export function computeNetworkPesLayout(
    states: readonly NetworkState[],
    stateEnergies: readonly NetworkStateEnergy[],
    channels: readonly NetworkChannel[],
    channelBarriers: readonly NetworkChannelBarrier[],
): NetworkPesLayout {
    const stateByHash = new Map(states.map((state) => [state.composition_hash, state]))
    const labelOf = (hash: string) => (stateByHash.get(hash) ? pesStateLabel(stateByHash.get(hash)!) : UNRESOLVED_STATE_LABEL)

    // The first row for a state wins.
    const energyRowByHash = new Map<string, NetworkStateEnergy>()
    for (const row of stateEnergies) {
        if (stateByHash.has(row.state_composition_hash) && !energyRowByHash.has(row.state_composition_hash)) {
            energyRowByHash.set(row.state_composition_hash, row)
        }
    }
    const energyByHash = new Map([...energyRowByHash].map(([hash, row]) => [hash, row.energy_kj_mol]))

    const resolvedInServedOrder = states.map((state) => state.composition_hash).filter((hash) => energyByHash.has(hash))
    if (resolvedInServedOrder.length === 0) return { kind: "none" }

    const scales = new Set([...energyRowByHash.values()].map((row) => `${row.energy_zero_convention}\n${row.correction_convention}`))
    if (scales.size > 1) return { kind: "mixed" }
    const firstRow = energyRowByHash.values().next().value!
    const scale = { zero: firstRow.energy_zero_convention, correction: firstRow.correction_convention }

    const servedIndex = new Map(resolvedInServedOrder.map((hash, index) => [hash, index]))
    const tieBreak = (hash: string): number => servedIndex.get(hash) ?? Number.MAX_SAFE_INTEGER

    const channelIndexByKey = new Map<string, number>()
    channels.forEach((channel, index) => {
        if (channel.channel_key != null && !channelIndexByKey.has(channel.channel_key)) channelIndexByKey.set(channel.channel_key, index)
    })

    const excludedSaddles: NetworkPesExclusion[] = []
    const accepted: { barrier: NetworkChannelBarrier; channel: NetworkChannel; channelIndex: number; heightKjMol: number }[] = []
    const seenChannels = new Set<number>()

    for (const barrier of channelBarriers) {
        const channelIndex = channelIndexByKey.get(barrier.channel_key)
        if (channelIndex === undefined) {
            excludedSaddles.push({ sourceLabel: null, sinkLabel: null, reason: "this deposited barrier's channel is not one of this network's channels" })
            continue
        }
        const channel = channels[channelIndex]
        const sourceHash = channel.source_state_composition_hash
        const sinkHash = channel.sink_state_composition_hash
        const sourceLabel = labelOf(sourceHash)
        const sinkLabel = labelOf(sinkHash)
        const exclude = (reason: string) => excludedSaddles.push({ sourceLabel, sinkLabel, reason })
        if (seenChannels.has(channelIndex)) {
            exclude("a second barrier is deposited for this channel, and only the first is drawn")
            continue
        }
        seenChannels.add(channelIndex)
        if (sourceHash === sinkHash) {
            exclude("this channel starts and ends at the same state, so it has no transition-state bar to draw")
            continue
        }
        if (barrier.energy_zero_convention !== scale.zero || barrier.correction_convention !== scale.correction) {
            exclude("this barrier is deposited on a different energy scale from the state energies")
            continue
        }
        const sourceEnergy = energyByHash.get(sourceHash)
        const sinkEnergy = energyByHash.get(sinkHash)
        if (sourceEnergy == null || sinkEnergy == null) {
            exclude("an end state has no deposited energy, so this transition state cannot be placed")
            continue
        }
        const forwardHeight = sourceEnergy + barrier.forward_barrier_kj_mol
        const reverseHeight = sinkEnergy + barrier.reverse_barrier_kj_mol
        const disagreement = Math.abs(forwardHeight - reverseHeight)
        if (disagreement > NETWORK_PES_BARRIER_TOLERANCE_KJ_MOL) {
            exclude(`the forward and reverse barriers differ in transition-state height by ${disagreement.toFixed(3)} kJ/mol, past the ${NETWORK_PES_BARRIER_TOLERANCE_KJ_MOL} kJ/mol tolerance`)
            continue
        }
        accepted.push({ barrier, channel, channelIndex, heightKjMol: forwardHeight })
    }

    const adjacency = new Map<string, Set<string>>()
    for (const hash of resolvedInServedOrder) adjacency.set(hash, new Set())
    for (const { channel } of accepted) {
        const a = channel.source_state_composition_hash
        const b = channel.sink_state_composition_hash
        if (!adjacency.has(a) || !adjacency.has(b)) continue
        adjacency.get(a)!.add(b)
        adjacency.get(b)!.add(a)
    }

    const levelEnergies = resolvedInServedOrder.map((hash) => energyByHash.get(hash)!)
    const yDomain = domainWithPadding([...levelEnergies, ...accepted.map((entry) => entry.heightKjMol)], Y_DOMAIN_PADDING_FRACTION)
    const plotTop = NETWORK_PES_MARGIN.top
    const plotBottom = NETWORK_PES_HEIGHT - NETWORK_PES_MARGIN.bottom
    const yScale = linearScale(yDomain, [plotBottom, plotTop])

    const widestLabelCaption = Math.max(0, ...resolvedInServedOrder.map((hash) => pesLevelCaptionWidth(labelOf(hash), energyByHash.get(hash)!)))
    const geometry: LayoutGeometry = {
        slotPx: Math.max(NETWORK_PES_LEVEL_GAP, Math.ceil(widestLabelCaption) + NETWORK_PES_CAPTION_PAD),
        yOf: (hash) => yScale(energyByHash.get(hash)!),
        captionHalfOf: (hash) => pesLevelCaptionWidth(labelOf(hash), energyByHash.get(hash)!) / 2,
        edges: accepted.map(({ channel, heightKjMol }) => ({
            a: channel.source_state_composition_hash,
            b: channel.sink_state_composition_hash,
            peakY: yScale(heightKjMol),
        })),
    }
    const { slotByHash, components, isolatedStateHashes } = assignConnectivityLayout(resolvedInServedOrder, adjacency, accepted, energyByHash, tieBreak, geometry)

    const captionWidthByHash = new Map(resolvedInServedOrder.map((hash) => [hash, pesLevelCaptionWidth(labelOf(hash), energyByHash.get(hash)!)]))
    const widestCaption = Math.max(0, ...captionWidthByHash.values())

    // The slot unit: wide enough that two captions close in height never overlap, even half a slot apart.
    const pixelYFor = (hash: string): number => yScale(energyByHash.get(hash)!)
    let levelGap = Math.max(NETWORK_PES_LEVEL_GAP, Math.ceil(widestCaption) + NETWORK_PES_CAPTION_PAD)
    for (let i = 0; i < resolvedInServedOrder.length; i++) {
        for (let j = i + 1; j < resolvedInServedOrder.length; j++) {
            const a = resolvedInServedOrder[i]
            const b = resolvedInServedOrder[j]
            const slotApart = Math.abs(slotByHash.get(a)! - slotByHash.get(b)!)
            if (slotApart === 0 || Math.abs(pixelYFor(a) - pixelYFor(b)) >= LEVEL_VERTICAL_BAND_PX) continue
            const needed = (captionWidthByHash.get(a)! + captionWidthByHash.get(b)!) / 2 + NETWORK_PES_CAPTION_PAD
            levelGap = Math.max(levelGap, Math.ceil(needed / slotApart))
        }
    }

    const minSlot = Math.min(...slotByHash.values())
    const edgeHalf = Math.max(0, ...resolvedInServedOrder.filter((hash) => slotByHash.get(hash) === minSlot).map((hash) => captionWidthByHash.get(hash)! / 2))
    const marginLeft = NETWORK_PES_MARGIN.left + edgeHalf + NETWORK_PES_CAPTION_PAD
    const pixelXForSlot = (slot: number): number => marginLeft + (slot - minSlot) * levelGap

    const isolatedSet = new Set(isolatedStateHashes)
    const levels: NetworkPesLevel[] = resolvedInServedOrder.map((hash) => {
        const state = stateByHash.get(hash)!
        const energyKjMol = energyByHash.get(hash)!
        return {
            compositionHash: hash,
            label: labelOf(hash),
            kind: state.kind,
            isWell: state.kind === "well",
            energyKjMol,
            x: pixelXForSlot(slotByHash.get(hash)!),
            y: Math.round(yScale(energyKjMol) * 100) / 100,
            isUnconnected: isolatedSet.has(hash),
        }
    })

    declutterLevelX(levels, captionWidthByHash)

    // Shift right if decluttering pushed a caption onto the axis, then size the width to the rightmost caption.
    let minEdge = Infinity
    let maxEdge = -Infinity
    for (const level of levels) {
        const half = captionWidthByHash.get(level.compositionHash)! / 2
        minEdge = Math.min(minEdge, level.x - half)
        maxEdge = Math.max(maxEdge, level.x + half)
    }
    const shift = minEdge < NETWORK_PES_MARGIN.left ? NETWORK_PES_MARGIN.left - minEdge : 0
    for (const level of levels) level.x = Math.round((level.x + shift) * 100) / 100
    maxEdge += shift
    const width = Math.max(NETWORK_PES_BASE_WIDTH, Math.ceil(maxEdge + NETWORK_PES_CAPTION_PAD))

    const xByHash = new Map(levels.map((level) => [level.compositionHash, level.x]))
    const yByHash = new Map(levels.map((level) => [level.compositionHash, level.y]))

    const distinctLevelX = [...new Set(xByHash.values())].sort((a, b) => a - b)
    function legClearanceCap(x: number): { leftCap: number; rightCap: number } {
        const index = distinctLevelX.indexOf(x)
        return {
            leftCap: index > 0 ? (x - distinctLevelX[index - 1]) / 2 : Infinity,
            rightCap: index < distinctLevelX.length - 1 ? (distinctLevelX[index + 1] - x) / 2 : Infinity,
        }
    }
    // A connector leaves a level at the end of its bar nearest the peak, never past the midpoint to the next state.
    function connectorLegX(stateX: number, peakX: number): number {
        if (Math.abs(peakX - stateX) < NETWORK_PES_TS_BAR_HALF_WIDTH) return stateX
        const direction = Math.sign(peakX - stateX)
        const { leftCap, rightCap } = legClearanceCap(stateX)
        const clearance = Math.min(NETWORK_PES_LEVEL_HALF_WIDTH, direction > 0 ? rightCap : leftCap)
        return Math.round((stateX + direction * clearance) * 100) / 100
    }

    const saddles: NetworkPesSaddle[] = accepted.map(({ barrier, channel, channelIndex, heightKjMol }) => {
        const sourceHash = channel.source_state_composition_hash
        const sinkHash = channel.sink_state_composition_hash
        const sourceX = xByHash.get(sourceHash)!
        const sinkX = xByHash.get(sinkHash)!
        const peakX = Math.round(((sourceX + sinkX) / 2) * 100) / 100
        return {
            channelKey: barrier.channel_key,
            channelIndex,
            kind: channel.kind,
            hasKinetics: channel.has_kinetics,
            sourceHash,
            sinkHash,
            sourceLabel: labelOf(sourceHash),
            sinkLabel: labelOf(sinkHash),
            heightKjMol: Math.round(heightKjMol * 1000) / 1000,
            sourceX,
            sourceY: yByHash.get(sourceHash)!,
            sinkX,
            sinkY: yByHash.get(sinkHash)!,
            sourceLegX: connectorLegX(sourceX, peakX),
            sinkLegX: connectorLegX(sinkX, peakX),
            peakX,
            peakY: Math.round(yScale(heightKjMol) * 100) / 100,
        }
    })
    declutterPeakX(saddles)

    return {
        kind: "plot",
        width,
        height: NETWORK_PES_HEIGHT,
        yDomain,
        plotTop,
        plotBottom,
        scale,
        levels,
        saddles,
        excludedSaddles,
        missingEnergyHashes: states.map((state) => state.composition_hash).filter((hash) => !energyByHash.has(hash)),
        components,
        isolatedStateHashes,
        connectorsCross: drawnConnectorsCross(saddles, levels, captionWidthByHash),
    }
}

function drawnConnectorsCross(saddles: NetworkPesSaddle[], levels: NetworkPesLevel[], captionWidthByHash: Map<string, number>): boolean {
    const drawn = saddles.map((saddle) => {
        const left = saddle.peakX - NETWORK_PES_TS_BAR_HALF_WIDTH
        const right = saddle.peakX + NETWORK_PES_TS_BAR_HALF_WIDTH
        const sourceEdge = saddle.sourceX <= saddle.sinkX ? left : right
        const sinkEdge = saddle.sourceX <= saddle.sinkX ? right : left
        const segments: [Point, Point][] = [
            [[saddle.sourceLegX, saddle.sourceY], [sourceEdge, saddle.peakY]],
            [[sourceEdge, saddle.peakY], [sinkEdge, saddle.peakY]],
            [[sinkEdge, saddle.peakY], [saddle.sinkLegX, saddle.sinkY]],
        ]
        return { saddle, segments }
    })
    return drawn.some(({ saddle, segments }, i) =>
        drawn.slice(i + 1).some((other) => segments.some(([p1, p2]) => other.segments.some(([p3, p4]) => segmentsCross(p1, p2, p3, p4))))
        || levels.some((level) => {
            if (level.compositionHash === saddle.sourceHash || level.compositionHash === saddle.sinkHash) return false
            const half = Math.max(NETWORK_PES_LEVEL_HALF_WIDTH, captionWidthByHash.get(level.compositionHash)! / 2)
            return segments.some(([p1, p2]) =>
                segmentsCross(p1, p2, [level.x - NETWORK_PES_LEVEL_HALF_WIDTH, level.y], [level.x + NETWORK_PES_LEVEL_HALF_WIDTH, level.y])
                || segmentHitsRect(p1, p2, level.x - half, level.y + NETWORK_PES_CAPTION_TOP, level.x + half, level.y + NETWORK_PES_CAPTION_BOTTOM))
        }))
}

function assignConnectivityLayout(
    resolvedInServedOrder: string[],
    adjacency: Map<string, Set<string>>,
    accepted: { channel: NetworkChannel }[],
    energyByHash: Map<string, number>,
    tieBreak: (hash: string) => number,
    geometry: LayoutGeometry,
): { slotByHash: Map<string, number>; components: NetworkPesComponent[]; isolatedStateHashes: string[] } {
    const isolatedStateHashes = resolvedInServedOrder.filter((hash) => (adjacency.get(hash)?.size ?? 0) === 0)

    const visitedGlobal = new Set<string>()
    const rawComponents: string[][] = []
    for (const hash of resolvedInServedOrder) {
        if (visitedGlobal.has(hash) || (adjacency.get(hash)?.size ?? 0) === 0) continue
        const members: string[] = []
        const queue = [hash]
        visitedGlobal.add(hash)
        while (queue.length > 0) {
            const current = queue.shift()!
            members.push(current)
            for (const neighbor of adjacency.get(current)!) {
                if (!visitedGlobal.has(neighbor)) {
                    visitedGlobal.add(neighbor)
                    queue.push(neighbor)
                }
            }
        }
        rawComponents.push(members)
    }

    // Largest first; ties by the earliest served member.
    rawComponents.sort((a, b) => {
        if (b.length !== a.length) return b.length - a.length
        return Math.min(...a.map(tieBreak)) - Math.min(...b.map(tieBreak))
    })

    const edgeCountWithin = (members: string[]): number => {
        const memberSet = new Set(members)
        return accepted.filter(({ channel }) => memberSet.has(channel.source_state_composition_hash) && memberSet.has(channel.sink_state_composition_hash)).length
    }

    const slotByHash = new Map<string, number>()
    const components: NetworkPesComponent[] = []
    let cursor = 0
    for (const members of rawComponents) {
        const isTree = edgeCountWithin(members) === members.length - 1
        const { positions, rootHash } = layoutComponentAsTree(members, adjacency, energyByHash, tieBreak, geometry)
        const localValues = [...positions.values()]
        const localMin = Math.min(...localValues)
        const localMax = Math.max(...localValues)
        for (const [hash, value] of positions) slotByHash.set(hash, cursor + (value - localMin))
        components.push({ rootHash, hashes: members, isTree, usedSpanningTree: !isTree })
        cursor += (localMax - localMin) + COMPONENT_GAP_SLOTS
    }

    if (isolatedStateHashes.length > 0 && components.length > 0) cursor += COMPONENT_GAP_SLOTS
    const isolatedSorted = [...isolatedStateHashes].sort((a, b) => {
        const diff = energyByHash.get(a)! - energyByHash.get(b)!
        return diff !== 0 ? diff : tieBreak(a) - tieBreak(b)
    })
    isolatedSorted.forEach((hash, index) => slotByHash.set(hash, cursor + index))

    return { slotByHash, components, isolatedStateHashes }
}

/** The drawn geometry the layout search scores against: each level's pixel y and caption half width, and each accepted barrier's peak y. */
interface LayoutGeometry {
    /** Pixels per slot the search scores at: the least the final layout gives a slot. */
    slotPx: number
    yOf: (hash: string) => number
    captionHalfOf: (hash: string) => number
    edges: { a: string; b: string; peakY: number }[]
}

/** Per state: its children in drawn order, and how many are drawn before the state itself. */
interface TreeShape {
    children: Map<string, string[]>
    before: Map<string, number>
}

type Point = [number, number]

/** Scoring work the layout search may spend on one component, for the tree search and, separately, for trying every order. */
const SEARCH_WORK_BUDGET = 4_000_000
const SEARCH_MAX_ROOTS = 12
const SEARCH_MAX_PERMUTED_CHILDREN = 4
/** Gap widths, in slots, the layout may open between two neighbouring states, and the scoring work that search may spend. */
const SEARCH_GAP_CHOICES = [1, 1.25, 1.5, 2, 3, 4, 5, 6]
const SEARCH_STRETCH_BUDGET = 3_000_000
/** The best few orders also try two neighbouring gaps at once. */
const SEARCH_PAIR_ORDERS = 8
const SEARCH_PAIR_BUDGET = 3_000_000
const CROSSING_PENALTY = 1
/**
 * A component drawn wider than this many pixels between its outer states costs more than two crossings. With the
 * diagram's 0.8 minimum scale, this keeps a one-component network inside a desktop page.
 */
const WIDE_EXTENT_PX = 1100
const WIDE_PENALTY = 3
const THROUGH_PENALTY = 10
const PENALTY_UNIT = 10000

/** A level's caption block sits under its bar, so a connector rising from the bar never meets its own caption. */
export const NETWORK_PES_CAPTION_TOP = 6
export const NETWORK_PES_CAPTION_BOTTOM = 38

const CROSS_EPSILON = 1e-9

function opposite(x: number, y: number): boolean {
    return (x > CROSS_EPSILON && y < -CROSS_EPSILON) || (x < -CROSS_EPSILON && y > CROSS_EPSILON)
}

/** A proper crossing: each segment's ends lie strictly on opposite sides of the other. Touching at an end does not count. */
function crossesXY(x1: number, y1: number, x2: number, y2: number, x3: number, y3: number, x4: number, y4: number): boolean {
    const side = (ox: number, oy: number, ax: number, ay: number, bx: number, by: number) => (ax - ox) * (by - oy) - (ay - oy) * (bx - ox)
    return opposite(side(x3, y3, x4, y4, x1, y1), side(x3, y3, x4, y4, x2, y2)) && opposite(side(x1, y1, x2, y2, x3, y3), side(x1, y1, x2, y2, x4, y4))
}

/** True when the segment has an end inside the rectangle or crosses one of its sides. */
function hitsRectXY(x1: number, y1: number, x2: number, y2: number, left: number, top: number, right: number, bottom: number): boolean {
    if ((x1 > left && x1 < right && y1 > top && y1 < bottom) || (x2 > left && x2 < right && y2 > top && y2 < bottom)) return true
    return crossesXY(x1, y1, x2, y2, left, top, right, top) || crossesXY(x1, y1, x2, y2, right, top, right, bottom)
        || crossesXY(x1, y1, x2, y2, right, bottom, left, bottom) || crossesXY(x1, y1, x2, y2, left, bottom, left, top)
}

function segmentsCross(p1: Point, p2: Point, p3: Point, p4: Point): boolean {
    return crossesXY(p1[0], p1[1], p2[0], p2[1], p3[0], p3[1], p4[0], p4[1])
}

function segmentHitsRect(p1: Point, p2: Point, left: number, top: number, right: number, bottom: number): boolean {
    return hitsRectXY(p1[0], p1[1], p2[0], p2[1], left, top, right, bottom)
}

/** A layout geometry indexed over the states of one component, so a score reads arrays, not maps. */
interface ScoringGeometry {
    slotPx: number
    count: number
    y: number[]
    captionHalf: number[]
    /** Per accepted barrier: the indices of its two states, and its peak y. */
    edgeA: number[]
    edgeB: number[]
    peakY: number[]
}

function scoringGeometry(hashes: string[], geometry: LayoutGeometry): ScoringGeometry {
    const index = new Map(hashes.map((hash, position) => [hash, position]))
    return {
        slotPx: geometry.slotPx,
        count: hashes.length,
        y: hashes.map((hash) => geometry.yOf(hash)),
        captionHalf: hashes.map((hash) => Math.max(NETWORK_PES_LEVEL_HALF_WIDTH, geometry.captionHalfOf(hash))),
        edgeA: geometry.edges.map((edge) => index.get(edge.a)!),
        edgeB: geometry.edges.map((edge) => index.get(edge.b)!),
        peakY: geometry.edges.map((edge) => edge.peakY),
    }
}

/**
 * How badly a slot assignment draws: connectors crossing one another, connectors crossing a state's bar or caption
 * other than their own ends' (weighted more), and a component wider than a desktop page; then the total span of the
 * connectors, so a tie picks the compact drawing. It scores on a uniform slot width; the final pixel x only stretches
 * that. `slots` is indexed like the geometry's states. A connector is three segments: up from its first state, across
 * the transition-state bar, down.
 */
function scoreSlots(slots: ArrayLike<number>, g: ScoringGeometry): number {
    const edges = g.edgeA.length
    const seg = new Float64Array(edges * 12)
    for (let i = 0; i < edges; i++) {
        const a = g.edgeA[i]
        const b = g.edgeB[i]
        const ax = slots[a] * g.slotPx
        const bx = slots[b] * g.slotPx
        const direction = Math.sign(bx - ax)
        const peakX = (ax + bx) / 2
        const firstX = peakX - NETWORK_PES_TS_BAR_HALF_WIDTH * direction
        const secondX = peakX + NETWORK_PES_TS_BAR_HALF_WIDTH * direction
        const o = i * 12
        seg[o] = ax + NETWORK_PES_LEVEL_HALF_WIDTH * direction
        seg[o + 1] = g.y[a]
        seg[o + 2] = firstX
        seg[o + 3] = g.peakY[i]
        seg[o + 4] = firstX
        seg[o + 5] = g.peakY[i]
        seg[o + 6] = secondX
        seg[o + 7] = g.peakY[i]
        seg[o + 8] = secondX
        seg[o + 9] = g.peakY[i]
        seg[o + 10] = bx - NETWORK_PES_LEVEL_HALF_WIDTH * direction
        seg[o + 11] = g.y[b]
    }
    // The segments' ends are consecutive: segment k of an edge runs from point k to point k + 1.
    let penalty = 0
    for (let i = 0; i < edges; i++) {
        for (let j = i + 1; j < edges; j++) {
            for (let k = 0; k < 3; k++) {
                const p = i * 12 + k * 4
                for (let m = 0; m < 3; m++) {
                    const q = j * 12 + m * 4
                    if (crossesXY(seg[p], seg[p + 1], seg[p + 2], seg[p + 3], seg[q], seg[q + 1], seg[q + 2], seg[q + 3])) penalty += CROSSING_PENALTY
                }
            }
        }
        for (let state = 0; state < g.count; state++) {
            if (state === g.edgeA[i] || state === g.edgeB[i]) continue
            const x = slots[state] * g.slotPx
            const y = g.y[state]
            const half = g.captionHalf[state]
            for (let k = 0; k < 3; k++) {
                const p = i * 12 + k * 4
                if (crossesXY(seg[p], seg[p + 1], seg[p + 2], seg[p + 3], x - NETWORK_PES_LEVEL_HALF_WIDTH, y, x + NETWORK_PES_LEVEL_HALF_WIDTH, y)
                    || hitsRectXY(seg[p], seg[p + 1], seg[p + 2], seg[p + 3], x - half, y + NETWORK_PES_CAPTION_TOP, x + half, y + NETWORK_PES_CAPTION_BOTTOM)) penalty += THROUGH_PENALTY
            }
        }
    }
    let low = Infinity
    let high = -Infinity
    for (let state = 0; state < g.count; state++) {
        low = Math.min(low, slots[state])
        high = Math.max(high, slots[state])
    }
    if ((high - low) * g.slotPx > WIDE_EXTENT_PX) penalty += WIDE_PENALTY
    let span = 0
    for (let i = 0; i < edges; i++) span += Math.abs(slots[g.edgeA[i]] - slots[g.edgeB[i]])
    return penalty * PENALTY_UNIT + span
}

function layoutCost(slots: Map<string, number>, geometry: LayoutGeometry): number {
    const hashes = [...slots.keys()]
    return scoreSlots(hashes.map((hash) => slots.get(hash)!), scoringGeometry(hashes, geometry))
}

/** Rough operation count of one score. */
function evaluationWork(geometry: LayoutGeometry, stateCount: number): number {
    const edges = geometry.edges.length
    return edges * edges * 9 + edges * stateCount * 12 + 1
}

function slotsFromShape(root: string, shape: TreeShape): Map<string, number> {
    const slots = new Map<string, number>()
    let counter = 0
    const place = (hash: string): void => {
        const children = shape.children.get(hash) ?? []
        const before = shape.before.get(hash) ?? 0
        children.slice(0, before).forEach(place)
        slots.set(hash, counter)
        counter += 1
        children.slice(before).forEach(place)
    }
    place(root)
    return slots
}

/** Slot of each state for states in left to right `order` (indices into the scoring geometry) and the gaps between neighbours. */
function slotsOfOrder(order: number[], gaps: number[]): number[] {
    const slots = new Array<number>(order.length)
    let position = 0
    order.forEach((state, index) => {
        if (index > 0) position += gaps[index - 1]
        slots[state] = position
    })
    return slots
}

interface Stretched {
    order: number[]
    gaps: number[]
    cost: number
}

/**
 * Opens the gaps between neighbouring states of a fixed left to right order, one gap at a time (and, when asked, two
 * neighbouring gaps together), keeping a change only when it scores strictly better: fewer defects first, then the
 * shorter connectors. A wider gap lets a connector clear a state or another connector that no even spacing clears.
 * Stops when nothing improves or the budget is spent.
 */
function stretchGaps(start: Stretched, g: ScoringGeometry, budget: { left: number }, work: number, pairs: boolean): Stretched {
    const { order } = start
    const gaps = start.gaps.slice()
    let cost = start.cost
    const trial = (candidate: number[]): number => {
        budget.left -= work
        return scoreSlots(slotsOfOrder(order, candidate), g)
    }
    let improved = true
    while (improved && budget.left > 0) {
        improved = false
        for (let index = 0; index < gaps.length && budget.left > 0; index++) {
            for (const choice of SEARCH_GAP_CHOICES) {
                if (choice === gaps[index]) continue
                const candidate = gaps.slice()
                candidate[index] = choice
                const candidateCost = trial(candidate)
                if (candidateCost < cost) {
                    cost = candidateCost
                    gaps[index] = choice
                    improved = true
                }
            }
        }
        for (let index = 0; pairs && index + 1 < gaps.length && budget.left > 0; index++) {
            for (const first of SEARCH_GAP_CHOICES) {
                for (const second of SEARCH_GAP_CHOICES) {
                    if (first === gaps[index] && second === gaps[index + 1]) continue
                    const candidate = gaps.slice()
                    candidate[index] = first
                    candidate[index + 1] = second
                    const candidateCost = trial(candidate)
                    if (candidateCost < cost) {
                        cost = candidateCost
                        gaps[index] = first
                        gaps[index + 1] = second
                        improved = true
                    }
                }
            }
        }
    }
    return { order, gaps, cost }
}

function factorial(n: number): number {
    return n <= 1 ? 1 : n * factorial(n - 1)
}

function permutations<T>(items: T[]): T[][] {
    if (items.length <= 1) return [items]
    return items.flatMap((item, index) => permutations([...items.slice(0, index), ...items.slice(index + 1)]).map((rest) => [item, ...rest]))
}

/**
 * Improves a tree's drawing by trying, state by state, each order of its children and each place for the state among
 * them, keeping a change only when it scores strictly better. Stops when nothing improves or the budget is spent.
 */
function improveShape(root: string, shape: TreeShape, geometry: LayoutGeometry, budget: { left: number }, work: number): { shape: TreeShape; cost: number } {
    let best = shape
    let bestCost = layoutCost(slotsFromShape(root, best), geometry)
    let improved = true
    while (improved && budget.left > 0 && bestCost >= PENALTY_UNIT) {
        improved = false
        for (const hash of [...best.children.keys()]) {
            const children = best.children.get(hash)!
            if (children.length === 0) continue
            const orders = children.length <= SEARCH_MAX_PERMUTED_CHILDREN ? permutations(children) : [children]
            for (const order of orders) {
                for (let before = 0; before <= order.length; before++) {
                    if (budget.left <= 0) break
                    if (order === children && before === best.before.get(hash)) continue
                    budget.left -= work
                    const candidate: TreeShape = { children: new Map(best.children).set(hash, order), before: new Map(best.before).set(hash, before) }
                    const cost = layoutCost(slotsFromShape(root, candidate), geometry)
                    if (cost < bestCost) {
                        best = candidate
                        bestCost = cost
                        improved = true
                    }
                }
            }
        }
    }
    return { shape: best, cost: bestCost }
}

/**
 * Roots the component at its highest-degree member (ties: lowest energy, then served order) and walks outward. Each
 * state takes its own integer slot between its children's subtrees, so every subtree owns a contiguous slot range and
 * no two joined states share one. Where that default still draws a connector across another or across an unrelated bar
 * or caption, the child orders, the place of each state among its children, the root and, last, (for a small component)
 * the whole order with its gaps are searched for the drawing with the fewest. Only spanning-tree edges are walked.
 */
function layoutComponentAsTree(
    members: string[],
    adjacency: Map<string, Set<string>>,
    energyByHash: Map<string, number>,
    tieBreak: (hash: string) => number,
    geometry: LayoutGeometry,
): { positions: Map<string, number>; rootHash: string } {
    let defaultRoot = members[0]
    for (const hash of members) {
        const degree = adjacency.get(hash)?.size ?? 0
        const rootDegree = adjacency.get(defaultRoot)?.size ?? 0
        if (degree > rootDegree) {
            defaultRoot = hash
            continue
        }
        if (degree === rootDegree) {
            const energy = energyByHash.get(hash)!
            const rootEnergy = energyByHash.get(defaultRoot)!
            if (energy < rootEnergy || (energy === rootEnergy && tieBreak(hash) < tieBreak(defaultRoot))) defaultRoot = hash
        }
    }

    function treeFrom(root: string): TreeShape {
        const children = new Map<string, string[]>()
        const visited = new Set<string>([root])
        const walk = (hash: string): void => {
            const kids = [...(adjacency.get(hash) ?? [])].filter((neighbor) => !visited.has(neighbor)).sort((a, b) => tieBreak(a) - tieBreak(b))
            for (const kid of kids) visited.add(kid)
            children.set(hash, kids)
            kids.forEach(walk)
        }
        walk(root)
        return { children, before: new Map([...children].map(([hash, kids]) => [hash, Math.floor(kids.length / 2)])) }
    }

    const memberSet = new Set(members)
    const local: LayoutGeometry = { ...geometry, edges: geometry.edges.filter((edge) => memberSet.has(edge.a) && memberSet.has(edge.b)) }
    const work = evaluationWork(local, members.length)
    const budget = { left: SEARCH_WORK_BUDGET }
    let bestRoot = defaultRoot
    let found = improveShape(defaultRoot, treeFrom(defaultRoot), local, budget, work)
    if (found.cost >= PENALTY_UNIT) {
        const otherRoots = [...members].sort((a, b) => tieBreak(a) - tieBreak(b)).filter((hash) => hash !== defaultRoot).slice(0, SEARCH_MAX_ROOTS)
        for (const root of otherRoots) {
            if (budget.left <= 0) break
            const candidate = improveShape(root, treeFrom(root), local, budget, work)
            if (candidate.cost < found.cost) {
                found = candidate
                bestRoot = root
            }
            if (found.cost < PENALTY_UNIT) break
        }
    }
    let positions = slotsFromShape(bestRoot, found.shape)
    let bestCost = found.cost
    if (bestCost >= PENALTY_UNIT && factorial(members.length) * work <= SEARCH_WORK_BUDGET) {
        // Every left to right order, each with the gaps between neighbours opened where that scores better. An order
        // and its mirror draw alike, so only one of the two is tried.
        const hashes = [...members].sort((a, b) => tieBreak(a) - tieBreak(b))
        const g = scoringGeometry(hashes, local)
        const unit = hashes.slice(1).map(() => 1)
        const tried = permutations(hashes.map((_hash, index) => index))
            .filter((order) => order[0] < order[order.length - 1])
            .map((order) => ({ order, gaps: unit, cost: scoreSlots(slotsOfOrder(order, unit), g) }))
            .sort((a, b) => a.cost - b.cost)
        const budget = { left: SEARCH_STRETCH_BUDGET }
        const results: Stretched[] = []
        for (const candidate of tried) {
            if (budget.left <= 0) break
            results.push(stretchGaps(candidate, g, budget, work, false))
        }
        results.sort((a, b) => a.cost - b.cost)
        const pairBudget = { left: SEARCH_PAIR_BUDGET }
        const widened = results.slice(0, SEARCH_PAIR_ORDERS).map((candidate) => stretchGaps(candidate, g, pairBudget, work, true))
        results.splice(0, widened.length, ...widened)
        results.sort((a, b) => a.cost - b.cost)
        if (results[0].cost < bestCost) {
            bestCost = results[0].cost
            const slots = slotsOfOrder(results[0].order, results[0].gaps)
            positions = new Map(hashes.map((hash, index) => [hash, slots[index]]))
        }
    }
    return { positions, rootHash: bestRoot }
}

/**
 * Nudges a level sideways when its caption would overlap another's in both x and y. A nudge never passes the
 * midpoint to the nearest state at a different natural x, so slot order, and with it the lack of crossings, holds.
 */
function declutterLevelX(levels: NetworkPesLevel[], captionWidthByHash: Map<string, number>): void {
    const naturalXByHash = new Map(levels.map((level) => [level.compositionHash, level.x]))
    const distinctNaturalX = [...new Set(naturalXByHash.values())].sort((a, b) => a - b)

    function capFor(naturalX: number): { leftCap: number; rightCap: number } {
        const index = distinctNaturalX.indexOf(naturalX)
        return {
            leftCap: index > 0 ? (naturalX - distinctNaturalX[index - 1]) / 2 : Infinity,
            rightCap: index < distinctNaturalX.length - 1 ? (distinctNaturalX[index + 1] - naturalX) / 2 : Infinity,
        }
    }

    const placed: { x: number; y: number; half: number }[] = []
    const ordered = [...levels].sort((a, b) => (a.x - b.x) || a.compositionHash.localeCompare(b.compositionHash))
    for (const level of ordered) {
        const half = captionWidthByHash.get(level.compositionHash)! / 2
        const naturalX = naturalXByHash.get(level.compositionHash)!
        const { leftCap, rightCap } = capFor(naturalX)
        let x = naturalX
        let attempt = 0
        const collides = (candidateX: number): boolean => placed.some((p) =>
            Math.abs(candidateX - p.x) < half + p.half + NETWORK_PES_CAPTION_PAD && Math.abs(level.y - p.y) < LEVEL_VERTICAL_BAND_PX)
        while (collides(x) && attempt < LEVEL_DECLUTTER_MAX_ATTEMPTS) {
            attempt += 1
            const direction = attempt % 2 === 1 ? 1 : -1
            const magnitude = Math.ceil(attempt / 2) * LEVEL_NUDGE_STEP_PX
            const cap = direction > 0 ? rightCap : leftCap
            x = naturalX + direction * Math.min(magnitude, cap)
        }
        level.x = x
        placed.push({ x, y: level.y, half })
    }
}

function peaksCollide(ax: number, ay: number, bx: number, by: number): boolean {
    return Math.abs(ax - bx) < PEAK_COLLISION_PX && Math.abs(ay - by) < PEAK_COLLISION_PX
}

/** Nudges only `peakX` apart; a peak's height is never moved. */
function declutterPeakX(saddles: NetworkPesSaddle[]): void {
    const placed: { x: number; y: number }[] = []
    for (const saddle of saddles) {
        let x = saddle.peakX
        let attempt = 0
        while (placed.some((p) => peaksCollide(x, saddle.peakY, p.x, p.y)) && attempt < 8) {
            attempt += 1
            const direction = attempt % 2 === 1 ? 1 : -1
            const magnitude = Math.ceil(attempt / 2) * PEAK_NUDGE_STEP_PX
            x = Math.round((saddle.peakX + direction * magnitude) * 100) / 100
        }
        saddle.peakX = x
        placed.push({ x, y: saddle.peakY })
    }
}
