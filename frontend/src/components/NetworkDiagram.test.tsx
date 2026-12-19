import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import "../design-system.css"
import type { NetworkChannel, NetworkChannelBarrier, NetworkState, NetworkStateEnergy } from "../api/networkEntryApi"
import { NetworkDiagram } from "./NetworkDiagram"
import { NetworkMap } from "./NetworkMap"
import { NetworkChannelsTable, NetworkStatesTable } from "./NetworkTables"
import { channelHandle } from "../domain/publicText"
import { installAxeCanvasStub, labelContentMismatches } from "../test/axeCanvas"
import { DEPOSITOR_SENTINEL, expectNoDepositorText } from "../test/depositorSentinel"

afterEach(() => cleanup())

function state(hash: string, kind: string, label: string): NetworkState {
    return {
        composition_hash: hash,
        kind,
        label: null,
        participant_count: 1,
        composition: {
            participants: [{ species_entry_ref: `spe_${hash}`, species_ref: `sp_${hash}`, canonical_smiles: label, stoichiometry: 1 }],
            participant_count_total: 1,
            participants_truncated: false,
            state_label: label,
        },
    }
}

function energy(hash: string, value: number, zero = "lowest_state", correction = "electronic_only", note?: string): NetworkStateEnergy {
    return { state_composition_hash: hash, energy_kj_mol: value, energy_zero_convention: zero, correction_convention: correction, convention_note: note }
}

function channel(key: string, kind: string, source: string, sink: string, hasKinetics = true): NetworkChannel {
    return { channel_key: key, kind, mechanism: "elementary", source_state_composition_hash: source, sink_state_composition_hash: sink, has_kinetics: hasKinetics, microreactions: [] }
}

function barrier(key: string, forward: number, reverse: number, zero = "lowest_state", correction = "electronic_only", note?: string): NetworkChannelBarrier {
    return {
        channel_key: key,
        reaction_entry_ref: `rxe_${key}`,
        transition_state_entry_ref: `tse_${key}`,
        forward_barrier_kj_mol: forward,
        reverse_barrier_kj_mol: reverse,
        energy_zero_convention: zero,
        correction_convention: correction,
        convention_note: note,
    }
}

// Four states; D has no energy. Channel 1 has a barrier, channel 2 has none, channel 3 has none and no rate.
const STATES = [state("hA", "well", "NN"), state("hB", "well", "[NH-][NH3+]"), state("hC", "bimolecular", "N=N + [H][H]"), state("hD", "bimolecular", "2 [NH2]")]
const ENERGIES = [energy("hA", 0), energy("hB", 50), energy("hC", 120)]
const CHANNELS = [channel("channel_1", "isomerization", "hB", "hA"), channel("channel_2", "association", "hC", "hA"), channel("channel_3", "association", "hD", "hA", false)]
const BARRIERS = [barrier("channel_1", 20, 70)]

type Props = {
    states?: NetworkState[]
    channels?: NetworkChannel[]
    stateEnergies?: NetworkStateEnergy[] | null
    channelBarriers?: NetworkChannelBarrier[] | null
    solveRefs?: string[]
    unavailable?: boolean
}

function renderDiagram(props: Props = {}, withMap = false) {
    const states = props.states ?? STATES
    const channels = props.channels ?? CHANNELS
    const channelBarriers = props.channelBarriers === undefined ? BARRIERS : props.channelBarriers
    return render(
        <MemoryRouter>
            {withMap && <NetworkMap states={states} channels={channels} channelBarriers={channelBarriers} />}
            <NetworkDiagram
                states={states}
                channels={channels}
                stateEnergies={props.stateEnergies === undefined ? ENERGIES : props.stateEnergies}
                channelBarriers={channelBarriers}
                solveRefs={props.solveRefs ?? ["nsolve_1"]}
                unavailable={props.unavailable ?? false}
            />
            <NetworkStatesTable states={states} />
            <NetworkChannelsTable channels={channels} states={states} />
        </MemoryRouter>,
    )
}

describe("NetworkDiagram: one bar per state with an energy", () => {
    it("draws a level bar for each state that has an energy and none for a state without one", () => {
        const { container } = renderDiagram()
        expect(container.querySelectorAll("svg.net-pes-svg .net-pes-level")).toHaveLength(ENERGIES.length)
        expect(screen.queryByRole("link", { name: /^State 2 \[NH2\]/ })).toBeNull()
    })

    it("puts the energy above the bar and the SMILES label below it, as deposited", () => {
        const { container } = renderDiagram()
        const texts = Array.from(container.querySelectorAll("svg.net-pes-svg text")).map((t) => t.textContent)
        expect(texts).toContain("50.0 kJ/mol")
        expect(texts).toContain("[NH-][NH3+]")
        expect(texts).not.toContain("2 [NH2]")
    })
})

describe("NetworkDiagram: a transition-state bar only for a deposited barrier", () => {
    it("draws one TS bar for three channels and one barrier, at source plus forward", () => {
        const { container } = renderDiagram()
        expect(container.querySelectorAll("svg.net-pes-svg .net-pes-ts-bar")).toHaveLength(1)
        const texts = Array.from(container.querySelectorAll("svg.net-pes-svg text")).map((t) => t.textContent)
        expect(texts).toContain("70.0")
    })

    it("draws none without barriers, and none when the barrier list is absent", () => {
        expect(renderDiagram({ channelBarriers: [] }).container.querySelectorAll("svg.net-pes-svg .net-pes-ts-bar")).toHaveLength(0)
        cleanup()
        expect(renderDiagram({ channelBarriers: null }).container.querySelectorAll("svg.net-pes-svg .net-pes-ts-bar")).toHaveLength(0)
    })

    it("draws two connectors and a bar under one opaque channel handle, and dashes a channel with no rate", () => {
        const channels = [channel("channel_1", "isomerization", "hB", "hA", false)]
        const { container } = renderDiagram({ channels })
        const marks = container.querySelectorAll(`svg.net-pes-svg [data-channel-key="${channelHandle("channel_1")}"]`)
        expect(marks).toHaveLength(3)
        expect(container.querySelectorAll("svg.net-pes-svg .net-pes-ts-bar--dashed")).toHaveLength(1)
    })

    it("does not dash a channel that has a rate", () => {
        const { container } = renderDiagram()
        expect(container.querySelectorAll("svg.net-pes-svg .net-pes-ts-bar--dashed")).toHaveLength(0)
    })

    it("draws nothing for a barrier that disagrees with itself, and says why in words", () => {
        const { container } = renderDiagram({ channelBarriers: [barrier("channel_1", 20, 90)] })
        expect(container.querySelectorAll("svg.net-pes-svg .net-pes-ts-bar")).toHaveLength(0)
        expect(container.querySelector(".net-pes-excluded")!.textContent).toMatch(/\[NH-\]\[NH3\+\] and NN/)
    })
})

describe("NetworkDiagram: the caption", () => {
    it("says left-to-right position carries no meaning", () => {
        renderDiagram()
        expect(screen.getByText(/Left to right position carries no meaning; it is not a reaction coordinate\./)).toBeInTheDocument()
    })

    it("names a state with no energy by its SMILES label", () => {
        renderDiagram()
        expect(screen.getByText(/No energy deposited for: 2 \[NH2\]; not drawn\./)).toBeInTheDocument()
    })

    it("names every such state when several have no energy", () => {
        renderDiagram({ stateEnergies: [energy("hA", 0), energy("hB", 50)] })
        expect(screen.getByText(/No energy deposited for: N=N \+ \[H\]\[H\], 2 \[NH2\]; not drawn\./)).toBeInTheDocument()
    })

    it("says nothing about missing energies when every state has one", () => {
        renderDiagram({ stateEnergies: STATES.map((s, i) => energy(s.composition_hash, i * 10)) })
        expect(screen.queryByText(/No energy deposited for/)).toBeNull()
    })

    it("counts the channels that are not drawn as a transition state", () => {
        renderDiagram()
        expect(screen.getByText(/2 channels have no deposited barrier and are not drawn as a transition state\./)).toBeInTheDocument()
    })

    it("says which solve the energies come from when there are several", () => {
        renderDiagram({ solveRefs: ["nsolve_1", "nsolve_2"] })
        expect(screen.getByText("These energies are drawn from solve 1, the first of 2 deposited solves in the archive's order. The other solves' energies are not drawn on this page.")).toBeInTheDocument()
    })

    it("explains the unconnected group when a state with an energy has no deposited barrier", () => {
        renderDiagram()
        expect(screen.getByText(/not connected by any deposited barrier/)).toBeInTheDocument()
    })
})

describe("NetworkDiagram: the energy scale as deposited", () => {
    it("labels the axis with the deposited zero and correction", () => {
        const { container } = renderDiagram()
        const texts = Array.from(container.querySelectorAll("svg.net-pes-svg text")).map((t) => t.textContent)
        expect(texts).toContain("kJ/mol, relative to the lowest state, electronic energies only")
    })

    it("follows another deposited scale and never claims the lowest state or electronic only", () => {
        const { container } = renderDiagram({
            stateEnergies: ENERGIES.map((row) => ({ ...row, energy_zero_convention: "entrance_channel", correction_convention: "electronic_plus_zpe" })),
            channelBarriers: [barrier("channel_1", 20, 70, "entrance_channel", "electronic_plus_zpe")],
        })
        const texts = Array.from(container.querySelectorAll("svg.net-pes-svg text")).map((t) => t.textContent)
        expect(texts).toContain("kJ/mol, relative to the entrance channel, electronic plus zero-point energy")
        expect(container.textContent).not.toMatch(/lowest state/)
        expect(container.textContent).not.toMatch(/electronic energies only/)
        expect(container.querySelectorAll("svg.net-pes-svg .net-pes-ts-bar")).toHaveLength(1)
    })
})

describe("NetworkDiagram: nothing to draw", () => {
    it("says no energies are deposited, and draws no figure", () => {
        const { container } = renderDiagram({ stateEnergies: [] })
        expect(screen.getByText(/No energies are deposited for this network/)).toBeInTheDocument()
        expect(container.querySelector("svg.net-pes-svg")).toBeNull()
        expect(container.querySelector("figure.net-pes")).toBeNull()
    })

    it("treats an absent energy list the same way", () => {
        const { container } = renderDiagram({ stateEnergies: null })
        expect(screen.getByText(/No energies are deposited for this network/)).toBeInTheDocument()
        expect(container.querySelector("svg.net-pes-svg")).toBeNull()
    })

    it("says the energies could not be read when the solve was unreadable, which is not the same as none", () => {
        const { container } = renderDiagram({ stateEnergies: null, channelBarriers: null, unavailable: true })
        expect(screen.getByText(/could not be read here/)).toBeInTheDocument()
        expect(screen.queryByText(/No energies are deposited/)).toBeNull()
        expect(container.querySelector("svg.net-pes-svg")).toBeNull()
    })

    it("says the energies are not on one scale and draws no figure when the deposit mixes scales", () => {
        const { container } = renderDiagram({ stateEnergies: [energy("hA", 0, "lowest_state"), energy("hB", 50, "entrance_channel")] })
        expect(screen.getByText(/not on one scale/)).toBeInTheDocument()
        expect(container.querySelector("svg.net-pes-svg")).toBeNull()
    })

    it("draws no bars and no states when the network has no states", () => {
        const { container } = renderDiagram({ states: [], channels: [], stateEnergies: [energy("hA", 0)] })
        expect(container.querySelector("svg.net-pes-svg")).toBeNull()
    })
})

describe("NetworkDiagram: links go where the map goes", () => {
    it("links a level to its row in the states table", () => {
        renderDiagram()
        expect(screen.getByRole("link", { name: "0.0 kJ/mol NN, state, a stable molecule" })).toHaveAttribute("href", "#state-row-hA")
        expect(screen.getByRole("link", { name: "120.0 kJ/mol N=N + [H][H], state, two molecules apart" })).toHaveAttribute("href", "#state-row-hC")
    })

    it("links a transition state to its row in the channels table", () => {
        renderDiagram()
        expect(screen.getByRole("link", { name: "Transition state of channel 1, isomerization, at 70.0 kJ/mol, between [NH-][NH3+] and NN" })).toHaveAttribute("href", "#channel-row-0")
    })

    it("says so in the name when no rate is deposited for that channel", () => {
        renderDiagram({ channels: [channel("channel_1", "isomerization", "hB", "hA", false)] })
        expect(screen.getByRole("link", { name: /^Transition state of channel 1.*, no rate deposited$/ })).toBeInTheDocument()
    })

    it("points each transition state at the same row as the map's link for that channel, and both rows exist", () => {
        const { container } = renderDiagram({}, true)
        const mapHref = screen.getByRole("link", { name: /^Channel 1, isomerization/ }).getAttribute("href")!
        const diagramHref = screen.getByRole("link", { name: /^Transition state of channel 1/ }).getAttribute("href")!
        expect(diagramHref).toBe(mapHref)
        expect(container.querySelector(diagramHref)).not.toBeNull()
        for (const link of container.querySelectorAll("svg.net-pes-svg a")) {
            expect(container.querySelector(link.getAttribute("href")!)).not.toBeNull()
        }
    })

    it("numbers a transition state by its channel's served position, not its place among barriers", () => {
        renderDiagram({ channelBarriers: [barrier("channel_2", 100, 220)], stateEnergies: [energy("hA", 0), energy("hB", 50), energy("hC", 120)] })
        expect(screen.getByRole("link", { name: /^Transition state of channel 2/ })).toHaveAttribute("href", "#channel-row-1")
    })
})

describe("NetworkDiagram: structure and keyboard", () => {
    it("is a figure named by its caption and described by both tables, all of which exist", () => {
        const { container } = renderDiagram()
        const figure = container.querySelector("figure.net-pes")!
        const ids = figure.getAttribute("aria-describedby")!.split(" ")
        expect(ids).toHaveLength(2)
        for (const id of ids) expect(document.getElementById(id)!.tagName).toBe("TABLE")
        expect(figure.querySelector("figcaption")!.textContent).toMatch(/Left to right position carries no meaning/)
    })

    it("is a group with a short label of its own, so the caption is not read again as its name", () => {
        const { container } = renderDiagram()
        const svg = container.querySelector("svg.net-pes-svg")!
        expect(svg.getAttribute("role")).toBe("group")
        expect(svg.getAttribute("aria-label")).toBe("Energy levels")
        expect(svg.getAttribute("aria-labelledby")).toBeNull()
    })

    it("brings a link that takes keyboard focus into view inside the scrolling box", async () => {
        const scrolled: unknown[] = []
        const original = Element.prototype.scrollIntoView
        Element.prototype.scrollIntoView = function (options?: boolean | ScrollIntoViewOptions) { scrolled.push(options) }
        try {
            renderDiagram()
            const user = userEvent.setup()
            await user.tab()
            await user.tab()
            expect(scrolled).toEqual([{ inline: "nearest", block: "nearest" }, { inline: "nearest", block: "nearest" }])
        } finally {
            Element.prototype.scrollIntoView = original
        }
    })

    it("lets a keyboard user Tab onto a level link", async () => {
        renderDiagram()
        const user = userEvent.setup()
        await user.tab()
        expect(document.activeElement).toBe(screen.getAllByRole("link")[0])
        expect(document.activeElement!.getAttribute("href")).toMatch(/^#(state|channel)-row-/)
        expect(document.activeElement!.closest("svg.net-pes-svg")).not.toBeNull()
    })

    it("has a legend that counts what is drawn", () => {
        renderDiagram()
        const legend = screen.getByRole("list", { name: "What the marks mean" })
        expect(legend.textContent).toContain("2 states: a stable molecule")
        expect(legend.textContent).toContain("1 state: two molecules apart")
        expect(legend.textContent).toContain("1 transition state with a deposited barrier")
    })

    it("draws the two generic legend samples in a neutral colour, not in a channel kind's", () => {
        renderDiagram({ channels: [channel("channel_1", "exchange", "hB", "hA", false), ...CHANNELS.slice(1)] })
        const legend = screen.getByRole("list", { name: "What the marks mean" })
        const samples = Array.from(legend.querySelectorAll("svg line.net-pes-ts-bar"))
        expect(samples).toHaveLength(2)
        for (const sample of samples) {
            expect(sample.classList.contains("net-pes-ts-bar--neutral")).toBe(true)
            expect(Array.from(sample.classList).some((name) => name.startsWith("net-pes-kind-"))).toBe(false)
        }
    })

    it("counts a state of three molecules apart as its own row and names it so on its link", () => {
        const termolecular = state("hT", "termolecular", "[CH3] + [CH]=O + O=C=O")
        renderDiagram({
            states: [...STATES, termolecular],
            stateEnergies: [...ENERGIES, energy("hT", 200)],
        })
        expect(screen.getByRole("link", { name: "200.0 kJ/mol [CH3] + [CH]=O + O=C=O, state, three molecules apart" })).toBeInTheDocument()
        const legend = screen.getByRole("list", { name: "What the marks mean" })
        expect(legend.textContent).toContain("1 state: three molecules apart")
        expect(legend.textContent).toContain("1 state: two molecules apart")
    })
})

describe("NetworkDiagram: connectors that cross", () => {
    // Two hubs joined to each other, each with two more states: no left to right order draws it without a crossing.
    const states = [
        state("l0", "well", "CC(C)C(=O)OO"), state("l1", "bimolecular", "CC(C)C(=O)O + [OH]"), state("l2", "bimolecular", "[CH3] + [CH]=O + O=C=O"),
        state("l3", "well", "CC(C)[C](=O)OO"), state("l4", "bimolecular", "CC(C)C(=O)[O] + [OH]"), state("l5", "bimolecular", "C=C(C)C(=O)OO + [H][H]"),
    ]
    const energies = [energy("l0", 0), energy("l1", 96.2), energy("l2", 120.4), energy("l3", 88.1), energy("l4", 131.9), energy("l5", 99.3)]
    const channels = [
        channel("c1", "isomerization", "l3", "l0"), channel("c2", "dissociation", "l0", "l1"), channel("c3", "dissociation", "l3", "l2", false),
        channel("c4", "exchange", "l4", "l3"), channel("c5", "exchange", "l5", "l0"),
    ]
    const barriers = [
        barrier("c1", 205.5 - 88.1, 205.5), barrier("c2", 320.2, 320.2 - 96.2), barrier("c3", 260.9 - 88.1, 260.9 - 120.4),
        barrier("c4", 240.0 - 131.9, 240.0 - 88.1), barrier("c5", 280.0 - 99.3, 280.0),
    ]

    it("says so when connectors cross, and the links still name the two states each joins", () => {
        renderDiagram({ states, stateEnergies: energies, channels, channelBarriers: barriers })
        expect(screen.getByText(/Some connectors cross another or pass a state they do not join/)).toBeInTheDocument()
        expect(screen.getByRole("link", { name: /^Transition state of channel 2, dissociation, at 320\.2 kJ\/mol, between CC\(C\)C\(=O\)OO and CC\(C\)C\(=O\)O \+ \[OH\]/ })).toBeInTheDocument()
    })

    it("says nothing about crossings for a hub whose connectors can all be kept apart", () => {
        const hub = [state("hH", "well", "NN"), state("hX", "well", "[NH-][NH3+]"), state("hY", "bimolecular", "N=N + [H][H]"), state("hZ", "bimolecular", "[N-]=[NH2+] + [H][H]")]
        const hubEnergies = [energy("hH", 0), energy("hX", 180.1), energy("hY", 146.7), energy("hZ", 233.3)]
        const hubChannels = [channel("c1", "isomerization", "hX", "hH"), channel("c2", "association", "hY", "hH"), channel("c3", "association", "hZ", "hH")]
        const hubBarriers = [barrier("c1", 274.7 - 180.1, 274.7), barrier("c2", 414.4 - 146.7, 414.4), barrier("c3", 347.2 - 233.3, 347.2)]
        renderDiagram({ states: hub, stateEnergies: hubEnergies, channels: hubChannels, channelBarriers: hubBarriers })
        expect(screen.queryByText(/Some connectors cross/)).toBeNull()
    })

    it("says nothing about crossings for a pair", () => {
        renderDiagram()
        expect(screen.queryByText(/Some connectors cross/)).toBeNull()
    })
})

describe("NetworkDiagram: no depositor-typed text", () => {
    it("keeps typed channel keys, state labels and convention notes out of every text, id and attribute", () => {
        const typed = (value: unknown) => JSON.parse(JSON.stringify(value).replaceAll('"channel_1"', `"${DEPOSITOR_SENTINEL}_channel_key_a"`).replaceAll('"channel_2"', `"${DEPOSITOR_SENTINEL}_channel_key_b"`))
        const states = STATES.map((s, i) => ({ ...s, label: `${DEPOSITOR_SENTINEL}_state_label_${i}` }))
        const stateEnergies = ENERGIES.map((row) => ({ ...row, convention_note: `${DEPOSITOR_SENTINEL}_convention_note` }))
        const channelBarriers = (typed(BARRIERS) as NetworkChannelBarrier[]).map((row) => ({ ...row, convention_note: `${DEPOSITOR_SENTINEL}_convention_note` }))
        const { container } = renderDiagram({ states, channels: typed(CHANNELS), stateEnergies, channelBarriers })
        expect(container.querySelectorAll("svg.net-pes-svg .net-pes-ts-bar").length).toBeGreaterThan(0)
        expect(container.querySelectorAll("svg.net-pes-svg .net-pes-level").length).toBeGreaterThan(0)
        expectNoDepositorText()
    })

    it("does not turn an 'other' convention note into words", () => {
        const { container } = renderDiagram({ stateEnergies: ENERGIES.map((row) => ({ ...row, energy_zero_convention: "other", convention_note: "zero at the TS of reaction 7" })), channelBarriers: [] })
        expect(container.textContent).not.toContain("reaction 7")
        expect(container.querySelectorAll("svg.net-pes-svg .net-pes-level")).toHaveLength(ENERGIES.length)
    })
})

describe("NetworkDiagram: link names", () => {
    it("starts each level link's name with the energy and label it shows, then names the kind of state", () => {
        const { container } = renderDiagram()
        const links = Array.from(container.querySelectorAll("svg.net-pes-svg a.net-pes-link")).filter((link) => link.querySelector(".net-pes-level-value"))
        expect(links).toHaveLength(ENERGIES.length)
        for (const link of links) {
            const shown = Array.from(link.querySelectorAll("text")).map((node) => node.textContent).join(" ")
            expect(link.getAttribute("aria-label")?.startsWith(`${shown}, `), `${shown} / ${link.getAttribute("aria-label")}`).toBe(true)
        }
        expect(screen.getByRole("link", { name: "0.0 kJ/mol NN, state, a stable molecule" })).toHaveAttribute("href", "#state-row-hA")
    })

    it("has no label-content-name-mismatch finding on the diagram", async () => {
        const restore = installAxeCanvasStub()
        try {
            const { container } = renderDiagram()
            expect(await labelContentMismatches(container.querySelector("figure.net-pes") as HTMLElement)).toEqual([])
        } finally {
            restore()
        }
    })
})
