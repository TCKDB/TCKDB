import type {
    EnergyProfileCitedCalculation,
    EnergyProfileRead,
    EnergyProfileRecord,
} from "../api/reactionEnergyProfileApi"
import { baseLabel, inlineQualifiers, inlineText, levelKey } from "./levelLabel"
import { transitionStateWords } from "./recordWords"
import { hiddenByDefaultNote } from "./paging"
import { words } from "./provenanceFormat"

const MINUS = "−"

/** Why a transition-state entry has no profile, in TCKDB's own words. A code with no wording is shown as the code. */
export const UNAVAILABLE_WORDS: Readonly<Record<string, string>> = {
    no_reactant_energy_at_level: "Not every reactant has an energy at this level of theory from this program.",
    no_product_energy_at_level: "Not every product has an energy at this level of theory from this program.",
    points_from_different_programs: "The energies come from different programs, so they are not combined.",
    no_ts_energy: "This transition state has no single-point or optimisation energy that can be used.",
    no_program_recorded: "The only energies come from calculations with no recorded program, so no program can be named.",
}

const ENERGY_TYPE_WORDS: Readonly<Record<string, string>> = {
    single_point: "single-point energy",
    optimization: "optimisation final energy",
}

const ROLE_WORDS: Readonly<Record<string, string>> = {
    reactant_energy: "Reactant energy",
    product_energy: "Product energy",
    ts_energy: "Transition-state energy",
}

/** The kind of energy in words; a kind this build does not know is spelled out from its code. */
export function energyTypeWord(code: string | null | undefined): string {
    if (!code) return "not recorded"
    return ENERGY_TYPE_WORDS[code] ?? code.replaceAll("_", " ")
}

/** The kinds of energy in the plural, joined: "optimisation final energies", "single-point energies and optimisation final energies". */
export function energyTypesWords(codes: readonly string[]): string {
    const plural = (word: string) => (word.endsWith("energy") ? `${word.slice(0, -"energy".length)}energies` : `${word}s`)
    return codes.map((code) => plural(energyTypeWord(code))).join(" and ")
}

/** How closely two profiles' energies agree, from the largest point difference in hartree. */
export function sameEnergiesAgreement(largestDifferenceHartree: number): string {
    if (largestDifferenceHartree === 0) return "to every recorded digit"
    const text = largestDifferenceHartree.toFixed(12).replace(/0+$/, "")
    return `with every point within ${text} hartree`
}

export function roleWord(code: string): string {
    return ROLE_WORDS[code] ?? code.replaceAll("_", " ")
}

/** A program with its version, or the program alone with "version not recorded". */
export function programText(software: { program: string; version?: string | null } | null | undefined): string {
    if (!software) return "not recorded"
    return software.version ? `${software.program} ${software.version}` : `${software.program} (version not recorded)`
}

/** Hartree as stored to 6 decimals, with a true minus sign. */
export function hartreeText(value: number): string {
    return value.toFixed(6).replace("-", MINUS)
}

/** kJ/mol relative to the reactants: one decimal, always signed except zero. */
export function relativeKjText(value: number): string {
    const rounded = Number(value.toFixed(1))
    if (rounded === 0) return "0.0"
    return `${rounded > 0 ? "+" : MINUS}${Math.abs(rounded).toFixed(1)}`
}

/** The transition-state entries a read names, in the order it names them: profiles first, then reasons. */
export function transitionStateOrder(read: { profiles: readonly { transition_state_entry_ref: string }[]; unavailable?: readonly { transition_state_entry_ref: string }[] }): string[] {
    return [...new Set([...read.profiles, ...(read.unavailable ?? [])].map((item) => item.transition_state_entry_ref))]
}

/** "Transition state 2" by position among the entries the read names; plain "Transition state" when there is one. */
export function transitionStateNamer(read: Parameters<typeof transitionStateOrder>[0]): (ref: string) => string {
    const order = transitionStateOrder(read)
    return (ref) => transitionStateWords(order.length > 1 ? order.indexOf(ref) + 1 : undefined)
}

const pointSpins = (profile: EnergyProfileRecord): Set<string> =>
    new Set([...profile.reactants, ...profile.products].flatMap((point) => (point.level_of_theory?.spin_treatment ? [point.level_of_theory.spin_treatment] : [])))

/**
 * For profiles that share a transition-state entry, level and program (one per open-shell spin reference), the spin
 * treatments of each one's points that the others in its group do not all share; empty for every other profile.
 */
function spinReferences(profiles: readonly EnergyProfileRecord[]): string[][] {
    const groupOf = (profile: EnergyProfileRecord) => [profile.transition_state_entry_ref, levelKey(profile.level_of_theory), profile.program].join("\u0000")
    const groups = new Map<string, Set<string>[]>()
    const spins = profiles.map(pointSpins)
    profiles.forEach((profile, index) => groups.set(groupOf(profile), [...(groups.get(groupOf(profile)) ?? []), spins[index]]))
    return profiles.map((profile, index) => {
        const group = groups.get(groupOf(profile)) ?? []
        if (group.length < 2) return []
        return [...spins[index]].filter((spin) => !group.every((other) => other.has(spin))).sort()
    })
}

/**
 * Picker labels for every profile: the transition state (by position) only when there is more than one, then
 * level and program. Two levels that share a label but differ in a qualifier carry that qualifier, and profiles at
 * one transition state, level and program name the spin treatment their radicals ran with.
 */
export function profileLabels(profiles: readonly EnergyProfileRecord[], read: Parameters<typeof transitionStateOrder>[0] = { profiles }): string[] {
    const name = transitionStateNamer(read)
    const withEntry = new Set(profiles.map((profile) => profile.transition_state_entry_ref)).size > 1
    const inline = inlineQualifiers(profiles.map((profile) => profile.level_of_theory))
    const references = spinReferences(profiles)
    return profiles.map((profile, index) => {
        const level = [baseLabel(profile.level_of_theory), ...(inline.get(levelKey(profile.level_of_theory)) ?? []).map(inlineText)].join(" · ")
        const spin = references[index].length > 0 ? `, ${references[index].map((value) => words(value)).join(" and ")} radicals` : ""
        return `${withEntry ? `${name(profile.transition_state_entry_ref)}, ` : ""}${level}, ${profile.program}${spin}`
    })
}

export const MIN_SPAN_KJ_MOL = 50

export type ProfileScale = { min: number; max: number; ticks: number[] }

function niceStep(raw: number): number {
    const power = 10 ** Math.floor(Math.log10(raw))
    const fraction = raw / power
    return (fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 5 ? 5 : 10) * power
}

/**
 * A linear axis for one profile: at least MIN_SPAN_KJ_MOL tall, so a small difference is not drawn as a big one,
 * padded out to round tick values (at most five).
 */
export function profileScale(values: readonly number[]): ProfileScale {
    const low = Math.min(...values)
    const high = Math.max(...values)
    const span = Math.max(high - low, MIN_SPAN_KJ_MOL)
    const extra = (span - (high - low)) / 2
    const step = niceStep(span / 4)
    const min = Math.floor((low - extra - span * 0.05) / step) * step
    const max = Math.ceil((high + extra + span * 0.05) / step) * step
    const ticks: number[] = []
    for (let tick = min; tick <= max + step / 1000; tick += step) ticks.push(Number(tick.toFixed(6)))
    return { min, max, ticks }
}

export function hasSeveralTransitionStates(read: EnergyProfileRead): boolean {
    return new Set(read.profiles.map((profile) => profile.transition_state_entry_ref)).size > 1
}

/** True when the profile's points differ in the kind of energy or in program version. */
export function isMixed(profile: EnergyProfileRecord): boolean {
    return profile.energy_types.length > 1 || profile.versions.length > 1
}

/** True when the profile's points ran with more than one spin treatment (a closed-shell point restricted, the rest unrestricted). */
export function mixesSpin(profile: EnergyProfileRecord): boolean {
    return profile.spin_treatments.length > 1
}

/** Which points used which spin treatment, in the order the profile lists them; empty unless the profile mixes spin. */
export function spinGroups(
    profile: EnergyProfileRecord,
    labelOf: (speciesEntryRef: string) => string,
    transitionStateLabel: string,
): { spin: string; points: string[] }[] {
    if (!mixesSpin(profile)) return []
    const points = [
        ...profile.reactants.map((point) => ({ spin: point.level_of_theory?.spin_treatment, label: labelOf(point.species_entry_ref) })),
        { spin: profile.transition_state.level_of_theory?.spin_treatment, label: transitionStateLabel },
        ...profile.products.map((point) => ({ spin: point.level_of_theory?.spin_treatment, label: labelOf(point.species_entry_ref) })),
    ]
    return profile.spin_treatments.map((spin) => ({
        spin: spin ?? "not recorded",
        points: points.filter((point) => (point.spin ?? null) === spin).map((point) => point.label),
    }))
}

/** The profile's points as drawn: three levels, each with its kJ/mol relative to the reactants. */
export function levelsOf(profile: EnergyProfileRecord): { key: "reactants" | "transition_state" | "products"; label: string; kj: number }[] {
    return [
        { key: "reactants", label: "Reactants", kj: profile.relative_kj_mol.reactants },
        { key: "transition_state", label: "Transition state", kj: profile.relative_kj_mol.transition_state },
        { key: "products", label: "Products", kj: profile.relative_kj_mol.products },
    ]
}

const SCOPE_NOUNS: Readonly<Record<string, [string, string]>> = {
    transition_state_entries: ["transition-state entries", "transition-state entry"],
    kinetics_records: ["kinetics records", "kinetics record"],
}

/** Notes for what the default view left out, split by kind when the read says how. */
export function hiddenNotes(read: EnergyProfileRead): string[] {
    const byScope = read.request.hidden_by_default_by_scope
    const notes = Object.entries(byScope).flatMap(([scope, counts]) => {
        const [plural, singular] = SCOPE_NOUNS[scope] ?? [scope.replaceAll("_", " "), scope.replaceAll("_", " ")]
        const note = hiddenByDefaultNote({ counts }, plural, singular)
        return note ? [note] : []
    })
    if (notes.length > 0) return notes
    const total = hiddenByDefaultNote(read.request.hidden_by_default, "records", "record")
    return total ? [total] : []
}

/** A cited calculation's energy line parts: what it is the energy of, by the refs the read carries. */
export function citedSubjectRef(calculation: EnergyProfileCitedCalculation): string | null {
    return calculation.species_entry_ref ?? calculation.transition_state_entry_ref ?? null
}
