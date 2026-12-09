import { describe, expect, it } from "vitest"
import { networkEnergySentence } from "./networkLede"
import { computeNetworkPesLayout, energyScaleWords } from "./networkPesLayout"
import type { NetworkChannel, NetworkChannelBarrier, NetworkState, NetworkStateEnergy } from "../api/networkEntryApi"

const row = (hash: string, zero: string, correction: string): NetworkStateEnergy =>
    ({ state_composition_hash: hash, energy_kj_mol: 0, energy_zero_convention: zero, correction_convention: correction }) as NetworkStateEnergy
const barrier = (zero: string, correction: string): NetworkChannelBarrier =>
    ({ channel_key: "c1", forward_barrier_kj_mol: 1, reverse_barrier_kj_mol: 2, energy_zero_convention: zero, correction_convention: correction }) as NetworkChannelBarrier

const MIXED = "The deposited energies use more than one convention, so they are not on one scale; not free energies."

describe("networkEnergySentence", () => {
    it("keeps the default sentence for the default pair", () => {
        expect(networkEnergySentence([row("a", "lowest_state", "electronic_only")], [])).toBe(
            "Electronic energies only, relative to the lowest state; not free energies.",
        )
    })

    it("follows a non-default pair", () => {
        expect(networkEnergySentence([row("a", "entrance_channel", "electronic_plus_zpe")], [])).toBe(
            "Electronic plus zero-point energy, relative to the entrance channel; not free energies.",
        )
    })

    it("reads barrier rows when there are no state rows", () => {
        expect(networkEnergySentence([], [barrier("separated_reactants", "thermal_enthalpy_298k")])).toBe(
            "Enthalpy at 298.15 K, relative to the separated reactants; not free energies.",
        )
    })

    it("says the conventions mix when state rows differ", () => {
        expect(networkEnergySentence([row("a", "lowest_state", "electronic_only"), row("b", "entrance_channel", "electronic_only")], [])).toBe(MIXED)
    })

    it("says the conventions mix when a barrier differs from the states", () => {
        expect(networkEnergySentence([row("a", "lowest_state", "electronic_only")], [barrier("lowest_state", "electronic_plus_zpe")])).toBe(MIXED)
    })

    it("uses the other words for a token it does not know", () => {
        const words = energyScaleWords("zzz", "yyy")
        const sentence = networkEnergySentence([row("a", "zzz", "yyy")], [])
        expect(sentence).toContain(words.zero)
        expect(sentence?.toLowerCase()).toContain(words.correction)
    })

    it("is null with no rows", () => {
        expect(networkEnergySentence([], [])).toBeNull()
        expect(networkEnergySentence(null, null)).toBeNull()
    })

    it("never claims one scale where the diagram says the energies are mixed, and uses the diagram's words otherwise", () => {
        const states = ["a", "b"].map((hash) => ({ composition_hash: hash, kind: "well", composition: { state_label: hash, participants: [] } }) as unknown as NetworkState)
        const channels: NetworkChannel[] = []
        const cases: [string, string][][] = [
            [["lowest_state", "electronic_only"], ["lowest_state", "electronic_only"]],
            [["lowest_state", "electronic_only"], ["entrance_channel", "electronic_only"]],
            [["absolute", "electronic_plus_zpe"], ["absolute", "electronic_plus_zpe"]],
            [["lowest_state", "electronic_only"], ["lowest_state", "thermal_enthalpy_298k"]],
        ]
        for (const [first, second] of cases) {
            const rows = [row("a", first[0], first[1]), row("b", second[0], second[1])]
            const layout = computeNetworkPesLayout(states, rows, channels, [])
            const sentence = networkEnergySentence(rows, [])
            if (layout.kind === "mixed") expect(sentence).toBe(MIXED)
            else if (layout.kind !== "none") {
                const words = energyScaleWords(layout.scale.zero, layout.scale.correction)
                expect(sentence).toContain(words.zero)
                expect(sentence?.toLowerCase()).toContain(words.correction)
            }
        }
    })
})
