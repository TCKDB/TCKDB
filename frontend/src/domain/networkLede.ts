import type { NetworkChannelBarrier, NetworkStateEnergy } from "../api/networkEntryApi"
import { energyScaleWords } from "./networkPesLayout"
import { ledeText, ledeWord, type LedeText, type LedeWord } from "./ledeText"

/** Text TCKDB composed from a number or a fixed word. */
function composed(text: string): LedeWord {
    return ledeWord("text", { text })
}

const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`

/** The one sentence under a network's title, built from counts only. */
export function networkLede(counts: { states: number; channels: number; rates: number }): LedeText {
    const states = composed(plural(counts.states, "state", "states"))
    const channels = composed(plural(counts.channels, "channel", "channels"))
    const rates = composed(plural(counts.rates, "rate record", "rate records"))
    return ledeText`${states} joined by ${channels}, with ${rates}.`
}

const MIXED_ENERGIES = "The deposited energies use more than one convention, so they are not on one scale; not free energies."

const capitalise = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

/**
 * The one sentence about the energies a network's solve carries, from the zero and correction its state-energy and
 * barrier rows declare. The diagram's axis uses the same words; null when no row is deposited.
 */
export function networkEnergySentence(
    stateEnergies: readonly NetworkStateEnergy[] | null | undefined,
    channelBarriers: readonly NetworkChannelBarrier[] | null | undefined,
): string | null {
    const scales = new Map<string, { zero: string; correction: string }>()
    for (const row of [...(stateEnergies ?? []), ...(channelBarriers ?? [])]) {
        scales.set(`${row.energy_zero_convention}\n${row.correction_convention}`, { zero: row.energy_zero_convention, correction: row.correction_convention })
    }
    if (scales.size === 0) return null
    if (scales.size > 1) return MIXED_ENERGIES
    const [{ zero, correction }] = scales.values()
    const words = energyScaleWords(zero, correction)
    return `${capitalise(words.correction)}, ${words.zero}; not free energies.`
}
