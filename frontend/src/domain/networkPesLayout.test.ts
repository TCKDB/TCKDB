import { describe, expect, it } from "vitest"
import type { NetworkChannel, NetworkChannelBarrier, NetworkState, NetworkStateEnergy } from "../api/networkEntryApi"
import {
    computeNetworkPesLayout,
    energyScaleWords,
    NETWORK_PES_BASE_WIDTH,
    NETWORK_PES_CAPTION_BOTTOM,
    NETWORK_PES_CAPTION_TOP,
    NETWORK_PES_LEVEL_GAP,
    NETWORK_PES_LEVEL_HALF_WIDTH,
    NETWORK_PES_MARGIN,
    NETWORK_PES_TS_BAR_HALF_WIDTH,
    pesLevelCaptionWidth,
    type NetworkPesPlot,
} from "./networkPesLayout"

type Point = { x: number; y: number }
const CROSS_EPS = 1e-9

function crossProduct(origin: Point, a: Point, b: Point): number {
    return (a.x - origin.x) * (b.y - origin.y) - (a.y - origin.y) * (b.x - origin.x)
}

/** A proper crossing has each segment's ends strictly on opposite sides of the other; touching at an end does not count. */
function segmentsProperlyCross(p1: Point, p2: Point, p3: Point, p4: Point): boolean {
    const opposite = (x: number, y: number) => (x > CROSS_EPS && y < -CROSS_EPS) || (x < -CROSS_EPS && y > CROSS_EPS)
    return opposite(crossProduct(p3, p4, p1), crossProduct(p3, p4, p2)) && opposite(crossProduct(p1, p2, p3), crossProduct(p1, p2, p4))
}

/** The three segments the diagram draws for one saddle. */
function saddleSegments(saddle: NetworkPesPlot["saddles"][number]): [Point, Point][] {
    const barLeftX = saddle.peakX - NETWORK_PES_TS_BAR_HALF_WIDTH
    const barRightX = saddle.peakX + NETWORK_PES_TS_BAR_HALF_WIDTH
    const sourceEdgeX = saddle.sourceX <= saddle.sinkX ? barLeftX : barRightX
    const sinkEdgeX = saddle.sourceX <= saddle.sinkX ? barRightX : barLeftX
    return [
        [{ x: saddle.sourceLegX, y: saddle.sourceY }, { x: sourceEdgeX, y: saddle.peakY }],
        [{ x: sourceEdgeX, y: saddle.peakY }, { x: sinkEdgeX, y: saddle.peakY }],
        [{ x: sinkEdgeX, y: saddle.peakY }, { x: saddle.sinkLegX, y: saddle.sinkY }],
    ]
}

function findConnectorCrossings(layout: NetworkPesPlot): string[] {
    const segments = layout.saddles.flatMap((saddle) => saddleSegments(saddle).map((segment) => ({ segment, key: saddle.channelKey ?? "unkeyed" })))
    const crossings: string[] = []
    for (let i = 0; i < segments.length; i++) {
        for (let j = i + 1; j < segments.length; j++) {
            if (segments[i].key === segments[j].key) continue
            if (segmentsProperlyCross(...segments[i].segment, ...segments[j].segment)) crossings.push(`${segments[i].key} x ${segments[j].key}`)
        }
    }
    return crossings
}

/** True when the segment passes through the rectangle: an end inside it, or a crossing of one of its sides. */
function segmentHitsBox(a: Point, b: Point, left: number, top: number, right: number, bottom: number): boolean {
    const inside = (p: Point) => p.x > left && p.x < right && p.y > top && p.y < bottom
    if (inside(a) || inside(b)) return true
    const corners: Point[] = [{ x: left, y: top }, { x: right, y: top }, { x: right, y: bottom }, { x: left, y: bottom }]
    return corners.some((corner, index) => segmentsProperlyCross(a, b, corner, corners[(index + 1) % 4]))
}

/**
 * A connector through a state's bar or caption, other than at its own two ends, hides which states its transition
 * state joins.
 */
function barsAndCaptionsCrossedByConnectors(layout: NetworkPesPlot): string[] {
    const found: string[] = []
    for (const saddle of layout.saddles) {
        for (const level of layout.levels) {
            if (level.compositionHash === saddle.sourceHash || level.compositionHash === saddle.sinkHash) continue
            const half = Math.max(NETWORK_PES_LEVEL_HALF_WIDTH, pesLevelCaptionWidth(level.label, level.energyKjMol) / 2)
            for (const [a, b] of saddleSegments(saddle)) {
                const throughBar = segmentsProperlyCross(a, b, { x: level.x - NETWORK_PES_LEVEL_HALF_WIDTH, y: level.y }, { x: level.x + NETWORK_PES_LEVEL_HALF_WIDTH, y: level.y })
                const throughCaption = segmentHitsBox(a, b, level.x - half, level.y + NETWORK_PES_CAPTION_TOP, level.x + half, level.y + NETWORK_PES_CAPTION_BOTTOM)
                if (throughBar || throughCaption) found.push(`${saddle.channelKey} through ${level.label}`)
            }
        }
    }
    return found
}

/** Pairs of states joined by a drawn transition state whose bars sit too close in x to tell apart. */
function stackedJoinedLevels(layout: NetworkPesPlot): string[] {
    const xByHash = new Map(layout.levels.map((level) => [level.compositionHash, level.x]))
    return layout.saddles
        .filter((saddle) => Math.abs(xByHash.get(saddle.sourceHash)! - xByHash.get(saddle.sinkHash)!) < NETWORK_PES_LEVEL_GAP / 2)
        .map((saddle) => `${saddle.sourceLabel} / ${saddle.sinkLabel}`)
}

/** No stacked pair and no connector through another state. Crossings between two connectors are asserted separately. */
function expectJoinedStatesReadable(layout: NetworkPesPlot): void {
    expect(stackedJoinedLevels(layout)).toEqual([])
    expect(barsAndCaptionsCrossedByConnectors(layout)).toEqual([])
    expect(layout.connectorsCross).toBe(findConnectorCrossings(layout).length > 0 || barsAndCaptionsCrossedByConnectors(layout).length > 0)
}

function state(hash: string, kind: string, label: string): NetworkState {
    return {
        composition_hash: hash,
        kind,
        label: null,
        participant_count: 1,
        composition: { participants: [], participant_count_total: 1, participants_truncated: false, state_label: label },
    }
}

function energy(hash: string, energyKjMol: number, zero = "lowest_state", correction = "electronic_only"): NetworkStateEnergy {
    return { state_composition_hash: hash, energy_kj_mol: energyKjMol, energy_zero_convention: zero, correction_convention: correction }
}

function channel(key: string, source: string, sink: string, kind = "isomerization", hasKinetics = true): NetworkChannel {
    return {
        channel_key: key,
        kind,
        mechanism: "elementary",
        source_state_composition_hash: source,
        sink_state_composition_hash: sink,
        has_kinetics: hasKinetics,
        microreactions: [],
    }
}

function barrier(channelKey: string, forward: number, reverse: number, zero = "lowest_state", correction = "electronic_only"): NetworkChannelBarrier {
    return {
        channel_key: channelKey,
        reaction_entry_ref: `rxe_${channelKey}`,
        transition_state_entry_ref: `tse_${channelKey}`,
        forward_barrier_kj_mol: forward,
        reverse_barrier_kj_mol: reverse,
        energy_zero_convention: zero,
        correction_convention: correction,
    }
}

function plot(states: NetworkState[], energies: NetworkStateEnergy[], channels: NetworkChannel[], barriers: NetworkChannelBarrier[]): NetworkPesPlot {
    const layout = computeNetworkPesLayout(states, energies, channels, barriers)
    if (layout.kind !== "plot") throw new Error(`expected a plot, got ${layout.kind}`)
    return layout
}

describe("computeNetworkPesLayout: nothing to draw", () => {
    it("says none when no state carries an energy", () => {
        const states = [state("h1", "well", "A"), state("h2", "well", "B")]
        expect(computeNetworkPesLayout(states, [], [], []).kind).toBe("none")
    })

    it("says none when the only energies belong to states the network does not have", () => {
        expect(computeNetworkPesLayout([state("h1", "well", "A")], [energy("elsewhere", 5)], [], []).kind).toBe("none")
    })
})

describe("computeNetworkPesLayout: a state with no energy is listed, never drawn", () => {
    it("names it in missingEnergyHashes in served order and gives it no level", () => {
        const states = [state("h1", "well", "A"), state("h2", "well", "B"), state("h3", "well", "C"), state("h4", "well", "D")]
        const layout = plot(states, [energy("h3", 0), energy("h1", 10)], [], [])
        expect(layout.levels.map((level) => level.compositionHash).sort()).toEqual(["h1", "h3"])
        expect(layout.missingEnergyHashes).toEqual(["h2", "h4"])
    })

    it("never gives an energy-less state the value 0: a level sits at 0 only when 0 was deposited", () => {
        const states = [state("h1", "well", "A"), state("h2", "well", "B"), state("h3", "well", "C")]
        const layout = plot(states, [energy("h1", 40), energy("h2", 90)], [], [])
        expect(layout.levels.every((level) => level.energyKjMol !== 0)).toBe(true)
        expect(layout.levels.some((level) => level.compositionHash === "h3")).toBe(false)
        expect(layout.yDomain[0]).toBeGreaterThan(0)
    })
})

describe("computeNetworkPesLayout: higher energy renders higher", () => {
    it("gives a larger energy a smaller pixel y", () => {
        const states = [state("h1", "well", "low"), state("h2", "well", "high")]
        const layout = plot(states, [energy("h1", 0), energy("h2", 400)], [], [])
        const low = layout.levels.find((level) => level.compositionHash === "h1")!
        const high = layout.levels.find((level) => level.compositionHash === "h2")!
        expect(high.y).toBeLessThan(low.y)
    })
})

describe("computeNetworkPesLayout: a saddle only for a channel with a deposited barrier", () => {
    it("draws no saddle for a channel without a barrier row", () => {
        const states = [state("h1", "well", "A"), state("h2", "well", "B")]
        const layout = plot(states, [energy("h1", 0), energy("h2", 50)], [channel("channel_1", "h1", "h2")], [])
        expect(layout.saddles).toHaveLength(0)
    })

    it("draws exactly one saddle for three channels and one barrier, keyed to that channel's served position", () => {
        const states = [state("a", "well", "A"), state("b", "well", "B"), state("c", "well", "C")]
        const channels = [channel("ch_1", "a", "b"), channel("ch_2", "b", "c"), channel("ch_3", "a", "c")]
        const layout = plot(states, [energy("a", 0), energy("b", 10), energy("c", 20)], channels, [barrier("ch_2", 30, 20)])
        expect(layout.saddles).toHaveLength(1)
        expect(layout.saddles[0].channelKey).toBe("ch_2")
        expect(layout.saddles[0].channelIndex).toBe(1)
    })

    it("computes the height from the source state plus the forward barrier, never the bare barrier", () => {
        const states = [state("src", "well", "source"), state("snk", "well", "sink")]
        const layout = plot(states, [energy("src", 50), energy("snk", 10)], [channel("ch", "src", "snk")], [barrier("ch", 20, 60)])
        expect(layout.saddles).toHaveLength(1)
        expect(layout.saddles[0].heightKjMol).toBeCloseTo(70, 6)
    })

    it("draws a state with an energy but no barrier in the unconnected group, with no saddle touching it", () => {
        const states = [state("a", "well", "A"), state("b", "well", "B"), state("lone", "well", "L")]
        const layout = plot(states, [energy("a", 0), energy("b", 30), energy("lone", 15)], [channel("ch", "a", "b")], [barrier("ch", 40, 10)])
        expect(layout.isolatedStateHashes).toEqual(["lone"])
        expect(layout.levels.find((level) => level.compositionHash === "lone")!.isUnconnected).toBe(true)
        expect(layout.saddles.every((saddle) => saddle.sourceHash !== "lone" && saddle.sinkHash !== "lone")).toBe(true)
    })
})

describe("computeNetworkPesLayout: a barrier that cannot be placed is excluded, never averaged", () => {
    const states = [state("src", "well", "source"), state("snk", "well", "sink")]
    const energies = [energy("src", 20), energy("snk", 50)]
    const channels = [channel("ch", "src", "snk")]

    it("excludes a barrier whose forward and reverse sides disagree past 0.05 kJ/mol", () => {
        const layout = plot(states, energies, channels, [barrier("ch", 100, 70.2)])
        expect(layout.saddles).toHaveLength(0)
        expect(layout.excludedSaddles).toHaveLength(1)
        expect(layout.excludedSaddles[0].sourceLabel).toBe("source")
    })

    it("accepts a barrier whose sides disagree by less than 0.05 kJ/mol, at the forward height", () => {
        const layout = plot(states, energies, channels, [barrier("ch", 100, 70.04)])
        expect(layout.saddles).toHaveLength(1)
        expect(layout.saddles[0].heightKjMol).toBeCloseTo(120, 6)
    })

    it("excludes a barrier whose channel is not on the network, without throwing", () => {
        const layout = plot(states, energies, channels, [barrier("nowhere", 10, 40)])
        expect(layout.saddles).toHaveLength(0)
        expect(layout.excludedSaddles).toHaveLength(1)
        expect(layout.excludedSaddles[0].sourceLabel).toBeNull()
    })

    it("excludes a barrier whose endpoint has no energy", () => {
        const layout = plot([...states, state("third", "well", "T")], [energy("src", 20), energy("third", 0)], [channel("ch", "src", "snk")], [barrier("ch", 10, 40)])
        expect(layout.saddles).toHaveLength(0)
        expect(layout.excludedSaddles).toHaveLength(1)
    })

    it("excludes a second barrier row for the same channel", () => {
        const layout = plot(states, energies, channels, [barrier("ch", 100, 70), barrier("ch", 90, 60)])
        expect(layout.saddles).toHaveLength(1)
        expect(layout.saddles[0].heightKjMol).toBeCloseTo(120, 6)
        expect(layout.excludedSaddles).toHaveLength(1)
    })

    it("excludes a channel that starts and ends at the same state", () => {
        const layout = plot(states, energies, [channel("loop", "src", "src")], [barrier("loop", 10, 10)])
        expect(layout.saddles).toHaveLength(0)
        expect(layout.excludedSaddles).toHaveLength(1)
    })
})

describe("computeNetworkPesLayout: the energy scale as deposited", () => {
    const states = [state("src", "well", "source"), state("snk", "well", "sink")]
    const channels = [channel("ch", "src", "snk")]

    it("carries the one scale every state energy shares", () => {
        const layout = plot(states, [energy("src", 0, "entrance_channel", "electronic_plus_zpe"), energy("snk", 5, "entrance_channel", "electronic_plus_zpe")], channels, [])
        expect(layout.scale).toEqual({ zero: "entrance_channel", correction: "electronic_plus_zpe" })
    })

    it("draws nothing when the state energies mix zeros", () => {
        const layout = computeNetworkPesLayout(states, [energy("src", 0, "lowest_state"), energy("snk", 5, "entrance_channel")], channels, [])
        expect(layout.kind).toBe("mixed")
    })

    it("draws nothing when the state energies mix corrections", () => {
        const layout = computeNetworkPesLayout(states, [energy("src", 0, "lowest_state", "electronic_only"), energy("snk", 5, "lowest_state", "electronic_plus_zpe")], channels, [])
        expect(layout.kind).toBe("mixed")
    })

    it("excludes a barrier on a different scale from the states", () => {
        const layout = plot(states, [energy("src", 0), energy("snk", 5)], channels, [barrier("ch", 30, 25, "entrance_channel", "electronic_only")])
        expect(layout.saddles).toHaveLength(0)
        expect(layout.excludedSaddles).toHaveLength(1)
        expect(layout.excludedSaddles[0].reason).toMatch(/scale/)
    })
})

describe("energyScaleWords", () => {
    const zeros = ["lowest_state", "entrance_channel", "separated_reactants", "absolute", "other"]
    const corrections = ["electronic_only", "electronic_plus_zpe", "atom_and_bond_corrected", "thermal_enthalpy_298k", "other"]

    it("has distinct words for every zero and every correction", () => {
        expect(new Set(zeros.map((zero) => energyScaleWords(zero, "electronic_only").zero)).size).toBe(zeros.length)
        expect(new Set(corrections.map((correction) => energyScaleWords("lowest_state", correction).correction)).size).toBe(corrections.length)
    })

    it("says the deposited zero in words", () => {
        expect(energyScaleWords("lowest_state", "electronic_only")).toEqual({ zero: "relative to the lowest state", correction: "electronic energies only" })
        expect(energyScaleWords("entrance_channel", "electronic_plus_zpe").zero).toBe("relative to the entrance channel")
    })

    it("never echoes a token it does not know, and never claims a scale for 'other'", () => {
        const unknown = energyScaleWords("DEPOSITOR_TOKEN", "DEPOSITOR_TOKEN")
        expect(JSON.stringify(unknown)).not.toContain("DEPOSITOR_TOKEN")
        expect(unknown).toEqual(energyScaleWords("other", "other"))
        expect(energyScaleWords("other", "other").zero).not.toMatch(/lowest|entrance|reactants/)
    })
})

describe("computeNetworkPesLayout: width", () => {
    it("stays at the base width for a small network", () => {
        const states = [state("h1", "well", "A"), state("h2", "well", "B")]
        expect(plot(states, [energy("h1", 0), energy("h2", 10)], [], []).width).toBe(NETWORK_PES_BASE_WIDTH)
    })

    it("grows by one level gap per added level once past the base width", () => {
        function widthFor(count: number): number {
            const states = Array.from({ length: count }, (_unused, i) => state(`h${i}`, "well", `s${i}`))
            return plot(states, states.map((st, i) => energy(st.composition_hash, 100 + i * 10)), [], []).width
        }
        expect(widthFor(12)).toBeGreaterThan(NETWORK_PES_BASE_WIDTH)
        expect(widthFor(13) - widthFor(12)).toBe(NETWORK_PES_LEVEL_GAP)
    })
})

const TREE_STATES: NetworkState[] = [
    state("NN", "well", "NN"),
    state("s1", "well", "[NH-][NH3+]"),
    state("s2", "bimolecular", "N=N (Z) + [H][H]"),
    state("s3", "bimolecular", "[H][H] + [N-]=[NH2+]"),
    state("s4", "bimolecular", "N=N (E) + [H][H]"),
    state("s5", "bimolecular", "2 [NH2]"),
    state("s6", "bimolecular", "[H] + [NH]N"),
]
const TREE_ENERGIES: NetworkStateEnergy[] = [
    energy("NN", 0.0), energy("s1", 180.1), energy("s2", 146.7), energy("s3", 233.3), energy("s4", 123.7), energy("s5", 281.8), energy("s6", 380.9),
]
const TREE_CHANNELS: NetworkChannel[] = [
    channel("channel_1", "s1", "NN"),
    channel("channel_3", "s3", "NN"),
    channel("channel_11", "s4", "s1"),
    channel("channel_2", "s2", "NN"),
]
const TREE_BARRIERS: NetworkChannelBarrier[] = [
    barrier("channel_1", 274.7 - 180.1, 274.7 - 0.0),
    barrier("channel_3", 347.2 - 233.3, 347.2 - 0.0),
    barrier("channel_11", 350.6 - 123.7, 350.6 - 180.1),
    barrier("channel_2", 414.4 - 146.7, 414.4 - 0.0),
]

describe("computeNetworkPesLayout: x comes from connectivity", () => {
    it("roots the one component at the most-connected state", () => {
        const layout = plot(TREE_STATES, TREE_ENERGIES, TREE_CHANNELS, TREE_BARRIERS)
        expect(layout.components).toHaveLength(1)
        expect(layout.components[0].rootHash).toBe("NN")
        expect(layout.components[0].isTree).toBe(true)
        expect(layout.isolatedStateHashes).toEqual(["s5", "s6"])
    })

    it("draws a tree with no connector through another state and at most one across another", () => {
        const layout = plot(TREE_STATES, TREE_ENERGIES, TREE_CHANNELS, TREE_BARRIERS)
        expect(layout.saddles.length).toBeGreaterThan(1)
        expect(barsAndCaptionsCrossedByConnectors(layout)).toEqual([])
        const crossings = findConnectorCrossings(layout)
        expect(crossings.length).toBeLessThanOrEqual(1)
        expect(layout.connectorsCross).toBe(crossings.length > 0)
    })

    it("heights match source plus forward on every saddle of the tree", () => {
        const layout = plot(TREE_STATES, TREE_ENERGIES, TREE_CHANNELS, TREE_BARRIERS)
        const height = new Map(layout.saddles.map((saddle) => [saddle.channelKey, saddle.heightKjMol]))
        expect(height.get("channel_1")).toBeCloseTo(274.7, 3)
        expect(height.get("channel_3")).toBeCloseTo(347.2, 3)
        expect(height.get("channel_11")).toBeCloseTo(350.6, 3)
        expect(height.get("channel_2")).toBeCloseTo(414.4, 3)
    })

    it("numbers each saddle by its channel's served position", () => {
        const layout = plot(TREE_STATES, TREE_ENERGIES, TREE_CHANNELS, TREE_BARRIERS)
        const index = new Map(layout.saddles.map((saddle) => [saddle.channelKey, saddle.channelIndex]))
        expect(index.get("channel_1")).toBe(0)
        expect(index.get("channel_11")).toBe(2)
        expect(index.get("channel_2")).toBe(3)
    })

    it("keeps a connector leg on its own level bar", () => {
        const layout = plot(TREE_STATES, TREE_ENERGIES, TREE_CHANNELS, TREE_BARRIERS)
        const xByHash = new Map(layout.levels.map((level) => [level.compositionHash, level.x]))
        for (const saddle of layout.saddles) {
            expect(Math.abs(saddle.sourceLegX - xByHash.get(saddle.sourceHash)!)).toBeLessThanOrEqual(NETWORK_PES_LEVEL_HALF_WIDTH + 0.01)
            expect(Math.abs(saddle.sinkLegX - xByHash.get(saddle.sinkHash)!)).toBeLessThanOrEqual(NETWORK_PES_LEVEL_HALF_WIDTH + 0.01)
        }
    })

    it("does not let a wide caption push a leg past the state its connector walks toward", () => {
        const states = [state("hub", "well", "hub"), state("a", "well", "a very long caption that sets the level gap itself"), state("b", "well", "b"), state("c", "well", "c")]
        const energies = [energy("hub", 0), energy("a", 50), energy("b", 100), energy("c", 150)]
        const channels = [channel("ch_a", "a", "hub"), channel("ch_b", "hub", "b"), channel("ch_c", "b", "c")]
        const barriers = [barrier("ch_a", 80, 130), barrier("ch_b", 160, 60), barrier("ch_c", 90, 40)]
        const layout = plot(states, energies, channels, barriers)
        expect(layout.saddles).toHaveLength(3)
        expect(findConnectorCrossings(layout)).toEqual([])
        const hubX = layout.levels.find((level) => level.compositionHash === "hub")!.x
        expect(layout.saddles.find((saddle) => saddle.channelKey === "ch_a")!.sourceLegX).toBeLessThan(hubX)
    })

    it("falls back to a spanning tree for a cycle and still keeps every saddle", () => {
        const states = [state("a", "well", "A"), state("b", "well", "B"), state("c", "well", "C")]
        const energies = [energy("a", 0), energy("b", 20), energy("c", 40)]
        const channels = [channel("ab", "a", "b"), channel("bc", "b", "c"), channel("ca", "c", "a")]
        const barriers = [barrier("ab", 50, 30), barrier("bc", 50, 30), barrier("ca", 70, 110)]
        const layout = plot(states, energies, channels, barriers)
        expect(layout.components).toHaveLength(1)
        expect(layout.components[0].isTree).toBe(false)
        expect(layout.components[0].usedSpanningTree).toBe(true)
        expect(layout.saddles).toHaveLength(3)
    })
})

function treeNetwork(labels: string[], edges: [number, number][]): NetworkPesPlot {
    const states = labels.map((label, i) => state(`n${i}`, "well", label))
    const energies = labels.map((_label, i) => energy(`n${i}`, i * 40))
    const channels = edges.map(([a, b], i) => channel(`ch_${i}`, `n${a}`, `n${b}`))
    const barriers = edges.map(([a, b], i) => barrier(`ch_${i}`, 150 + a * 7, 150 + a * 7 + (a - b) * 40))
    return plot(states, energies, channels, barriers)
}

describe("computeNetworkPesLayout: states a transition state joins never stack", () => {
    it("gives a hub with three children, and each child, its own x", () => {
        expectJoinedStatesReadable(treeNetwork(["H", "A", "B", "C"], [[0, 1], [0, 2], [0, 3]]))
    })

    it("gives a four-state chain four distinct x and no crossing", () => {
        const layout = treeNetwork(["A", "B", "C", "D"], [[0, 1], [1, 2], [2, 3]])
        expect(new Set(layout.levels.map((level) => level.x)).size).toBe(4)
        expectJoinedStatesReadable(layout)
        expect(findConnectorCrossings(layout)).toEqual([])
        expect(layout.connectorsCross).toBe(false)
    })

    it("gives a parent with a single child its own x", () => {
        expectJoinedStatesReadable(treeNetwork(["H", "A", "B", "C", "D"], [[0, 1], [0, 2], [0, 3], [3, 4]]))
    })
})

const DEMO_STATES: NetworkState[] = [
    state("nn", "well", "NN"),
    state("zw", "well", "[NH-][NH3+]"),
    state("zh", "bimolecular", "N=N + [H][H]"),
    state("yh", "bimolecular", "[N-]=[NH2+] + [H][H]"),
    state("eh", "bimolecular", "[NH]=[NH] + [H][H]"),
    state("am", "bimolecular", "2 [NH2]"),
    state("hn", "bimolecular", "[H] + [NH]N"),
    state("nt", "bimolecular", "N + [NH]"),
]
const DEMO_ENERGIES = [energy("nn", 0), energy("zw", 180.1), energy("zh", 146.7), energy("yh", 233.3), energy("eh", 123.7), energy("nt", 281.8)]
const DEMO_CHANNELS = [
    channel("channel_1", "zw", "nn", "isomerization"),
    channel("channel_2", "zh", "nn", "association"),
    channel("channel_3", "yh", "nn", "association"),
    channel("channel_4", "eh", "zw", "exchange", false),
    channel("channel_5", "nn", "am", "dissociation"),
    channel("channel_6", "nn", "hn", "dissociation"),
    channel("channel_7", "nt", "nn", "association"),
    channel("channel_8", "am", "hn", "exchange", false),
]
const DEMO_BARRIERS = [
    barrier("channel_1", 274.7 - 180.1, 274.7),
    barrier("channel_2", 414.4 - 146.7, 414.4),
    barrier("channel_3", 347.2 - 233.3, 347.2),
    barrier("channel_4", 350.6 - 123.7, 350.6 - 180.1),
]

const LONG_STATES: NetworkState[] = [
    state("l0", "well", "CC(C)C(=O)OO"),
    state("l1", "bimolecular", "CC(C)C(=O)O + [OH]"),
    state("l2", "bimolecular", "[CH3] + [CH]=O + O=C=O"),
    state("l3", "well", "CC(C)[C](=O)OO"),
    state("l4", "bimolecular", "CC(C)C(=O)[O] + [OH]"),
    state("l5", "bimolecular", "C=C(C)C(=O)OO + [H][H]"),
]
const LONG_ENERGIES = [energy("l0", 0), energy("l1", 96.2), energy("l2", 120.4), energy("l3", 88.1), energy("l4", 131.9), energy("l5", 99.3)]
const LONG_CHANNELS = [
    channel("channel_1", "l3", "l0", "isomerization"),
    channel("channel_2", "l0", "l1", "dissociation"),
    channel("channel_3", "l3", "l2", "dissociation", false),
    channel("channel_4", "l4", "l3", "exchange"),
    channel("channel_5", "l5", "l0", "exchange"),
]
const LONG_BARRIERS = [
    barrier("channel_1", 205.5 - 88.1, 205.5),
    barrier("channel_2", 320.2, 320.2 - 96.2),
    barrier("channel_3", 260.9 - 88.1, 260.9 - 120.4),
    barrier("channel_4", 240.0 - 131.9, 240.0 - 88.1),
    barrier("channel_5", 280.0 - 99.3, 280.0),
]

describe("computeNetworkPesLayout: realistic trees draw cleanly", () => {
    // Drawing this network with no crossing needs about 1700 px; a desktop page holds about 1100 px at full size.
    it("keeps the eight-state hydrazine-like network near desktop width, accepting one crossing", () => {
        const layout = plot(DEMO_STATES, DEMO_ENERGIES, DEMO_CHANNELS, DEMO_BARRIERS)
        expect(layout.saddles).toHaveLength(4)
        expectJoinedStatesReadable(layout)
        expect(layout.width).toBeLessThanOrEqual(1300)
        const crossings = findConnectorCrossings(layout)
        expect(crossings.length).toBeLessThanOrEqual(1)
        expect(layout.connectorsCross).toBe(crossings.length > 0)
    })

    // No order of these six states draws fewer than one crossing, and the one-crossing layout is wider than the page
    // allows, so the narrower two-crossing layout wins.
    it("separates the joined states and says connectors cross, with long SMILES captions", () => {
        const layout = plot(LONG_STATES, LONG_ENERGIES, LONG_CHANNELS, LONG_BARRIERS)
        expect(layout.saddles).toHaveLength(5)
        expectJoinedStatesReadable(layout)
        expect(layout.width).toBeLessThanOrEqual(1300)
        expect(findConnectorCrossings(layout).length).toBeLessThanOrEqual(2)
        expect(layout.connectorsCross).toBe(true)
    })
})

describe("computeNetworkPesLayout: captions fit the plot", () => {
    const LONG = "[H][H] + [N-]=[NH2+]"
    function longLabelLayout(): NetworkPesPlot {
        const states = Array.from({ length: 8 }, (_unused, i) => state(`h${i}`, i === 0 ? "well" : "bimolecular", i % 2 === 0 ? LONG : `N=N (E) + [H][H] ${i}`))
        return plot(states, states.map((st, i) => energy(st.composition_hash, i * 54.4)), [], [])
    }

    it("keeps the outermost captions inside the viewBox", () => {
        const layout = longLabelLayout()
        for (const level of layout.levels) {
            const half = pesLevelCaptionWidth(level.label, level.energyKjMol) / 2
            expect(level.x - half).toBeGreaterThanOrEqual(0)
            expect(level.x + half).toBeLessThanOrEqual(layout.width)
        }
    })

    it("leaves adjacent captions room not to overlap", () => {
        const byX = [...longLabelLayout().levels].sort((a, b) => a.x - b.x)
        for (let i = 1; i < byX.length; i++) {
            const needed = pesLevelCaptionWidth(byX[i - 1].label, byX[i - 1].energyKjMol) / 2 + pesLevelCaptionWidth(byX[i].label, byX[i].energyKjMol) / 2
            expect(byX[i].x - byX[i - 1].x).toBeGreaterThanOrEqual(needed)
        }
    })

    it("separates every pair of captions on x or on y", () => {
        const layout = plot(TREE_STATES, TREE_ENERGIES, TREE_CHANNELS, TREE_BARRIERS)
        const levels = layout.levels
        for (let i = 0; i < levels.length; i++) {
            for (let j = i + 1; j < levels.length; j++) {
                const needed = (pesLevelCaptionWidth(levels[i].label, levels[i].energyKjMol) + pesLevelCaptionWidth(levels[j].label, levels[j].energyKjMol)) / 2
                const apartInX = Math.abs(levels[i].x - levels[j].x) >= needed
                const apartInY = Math.abs(levels[i].y - levels[j].y) >= 40
                expect(apartInX || apartInY).toBe(true)
            }
        }
    })
})

describe("computeNetworkPesLayout: levels sit right of the axis", () => {
    it("keeps the leftmost caption clear of the y axis", () => {
        const layout = plot(TREE_STATES, TREE_ENERGIES, TREE_CHANNELS, TREE_BARRIERS)
        for (const level of layout.levels) {
            expect(level.x - pesLevelCaptionWidth(level.label, level.energyKjMol) / 2).toBeGreaterThanOrEqual(NETWORK_PES_MARGIN.left)
        }
    })
})

describe("computeNetworkPesLayout: captions of states close in energy do not collide", () => {
    it("keeps wide captions apart when a hub sits half a slot from a leaf", () => {
        const states = [
            state("l0", "well", "CC(C)C(=O)OO"), state("l1", "bimolecular", "CC(C)C(=O)O + [OH]"), state("l2", "bimolecular", "[CH3] + [CH]=O + O=C=O"),
            state("l3", "well", "CC(C)[C](=O)OO"), state("l4", "bimolecular", "CC(C)C(=O)[O] + [OH]"), state("l5", "bimolecular", "C=C(C)C(=O)OO + [H][H]"),
        ]
        const energies = [energy("l0", 0), energy("l1", 96.2), energy("l2", 120.4), energy("l3", 88.1), energy("l4", 131.9), energy("l5", 99.3)]
        const channels = [channel("c1", "l3", "l0"), channel("c2", "l0", "l1"), channel("c3", "l3", "l2"), channel("c4", "l4", "l3"), channel("c5", "l5", "l0")]
        const barriers = [barrier("c1", 0, 0), barrier("c2", 0, 0), barrier("c3", 0, 0), barrier("c4", 0, 0), barrier("c5", 0, 0)]
            .map((row, i) => {
                const ch = channels[i]
                const e = new Map(energies.map((r) => [r.state_composition_hash, r.energy_kj_mol]))
                const ts = Math.max(e.get(ch.source_state_composition_hash)!, e.get(ch.sink_state_composition_hash)!) + 150
                return barrier(row.channel_key, ts - e.get(ch.source_state_composition_hash)!, ts - e.get(ch.sink_state_composition_hash)!)
            })
        const layout = plot(states, energies, channels, barriers)
        expect(layout.saddles).toHaveLength(5)
        const levels = layout.levels
        for (let i = 0; i < levels.length; i++) {
            for (let j = i + 1; j < levels.length; j++) {
                const needed = (pesLevelCaptionWidth(levels[i].label, levels[i].energyKjMol) + pesLevelCaptionWidth(levels[j].label, levels[j].energyKjMol)) / 2
                const apartInX = Math.abs(levels[i].x - levels[j].x) >= needed
                const apartInY = Math.abs(levels[i].y - levels[j].y) >= 40
                expect(apartInX || apartInY, `${levels[i].label} / ${levels[j].label}`).toBe(true)
            }
        }
    })
})

describe("computeNetworkPesLayout: two states joined by one barrier", () => {
    it("sets the two levels side by side with the transition state between them", () => {
        const states = [state("a", "well", "NN"), state("b", "well", "[NH-][NH3+]")]
        const layout = plot(states, [energy("a", 0), energy("b", 180.1)], [channel("ch", "b", "a")], [barrier("ch", 94.6, 274.7)])
        const [saddle] = layout.saddles
        expect(saddle.sourceX).not.toBe(saddle.sinkX)
        expect(Math.min(saddle.sourceX, saddle.sinkX)).toBeLessThan(saddle.peakX)
        expect(Math.max(saddle.sourceX, saddle.sinkX)).toBeGreaterThan(saddle.peakX)
    })
})
