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
 * connected state and walked outward; a leaf takes the next slot and a parent the mean of its children, so a tree
 * has no crossing connectors. A cycle is laid out from a spanning tree. Components sit left to right, largest
 * first. A state with an energy and no accepted barrier is placed in its own group at the right, in energy order.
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
    const labelOf = (hash: string) => stateByHash.get(hash)?.composition.state_label || "unresolved state"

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

    const { slotByHash, components, isolatedStateHashes } = assignConnectivityLayout(resolvedInServedOrder, adjacency, accepted, energyByHash, tieBreak)

    const captionWidthByHash = new Map(resolvedInServedOrder.map((hash) => [hash, pesLevelCaptionWidth(labelOf(hash), energyByHash.get(hash)!)]))
    const widestCaption = Math.max(0, ...captionWidthByHash.values())
    const levelEnergies = resolvedInServedOrder.map((hash) => energyByHash.get(hash)!)
    const yDomain = domainWithPadding([...levelEnergies, ...accepted.map((entry) => entry.heightKjMol)], Y_DOMAIN_PADDING_FRACTION)
    const plotTop = NETWORK_PES_MARGIN.top
    const plotBottom = NETWORK_PES_HEIGHT - NETWORK_PES_MARGIN.bottom
    const yScale = linearScale(yDomain, [plotBottom, plotTop])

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
    }
}

function assignConnectivityLayout(
    resolvedInServedOrder: string[],
    adjacency: Map<string, Set<string>>,
    accepted: { channel: NetworkChannel }[],
    energyByHash: Map<string, number>,
    tieBreak: (hash: string) => number,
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
        const { positions, rootHash } = layoutComponentAsTree(members, adjacency, energyByHash, tieBreak)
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

/**
 * Roots the component at its highest-degree member (ties: lowest energy, then served order) and walks outward. A leaf
 * takes the next integer slot and a parent the mean of its children's slots, so every subtree owns a contiguous slot
 * range. Only spanning-tree edges are walked.
 */
function layoutComponentAsTree(
    members: string[],
    adjacency: Map<string, Set<string>>,
    energyByHash: Map<string, number>,
    tieBreak: (hash: string) => number,
): { positions: Map<string, number>; rootHash: string } {
    let root = members[0]
    for (const hash of members) {
        const degree = adjacency.get(hash)?.size ?? 0
        const rootDegree = adjacency.get(root)?.size ?? 0
        if (degree > rootDegree) {
            root = hash
            continue
        }
        if (degree === rootDegree) {
            const energy = energyByHash.get(hash)!
            const rootEnergy = energyByHash.get(root)!
            if (energy < rootEnergy || (energy === rootEnergy && tieBreak(hash) < tieBreak(root))) root = hash
        }
    }

    const positions = new Map<string, number>()
    const visited = new Set<string>([root])
    let leafCounter = 0

    function assign(hash: string): number {
        const children = [...(adjacency.get(hash) ?? [])]
            .filter((neighbor) => !visited.has(neighbor))
            .sort((a, b) => tieBreak(a) - tieBreak(b))
        for (const child of children) visited.add(child)
        if (children.length === 0) {
            const slot = leafCounter
            leafCounter += 1
            positions.set(hash, slot)
            return slot
        }
        const childSlots = children.map(assign)
        const slot = childSlots.reduce((sum, value) => sum + value, 0) / childSlots.length
        positions.set(hash, slot)
        return slot
    }
    assign(root)
    // A lone pair would otherwise share one x and draw as a vertical sliver.
    if (members.length === 2) positions.set(root, positions.get(members.find((hash) => hash !== root)!)! - 1)
    return { positions, rootHash: root }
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
