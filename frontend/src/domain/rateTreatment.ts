import type { BarrierlessTreatment } from "../api/reactionEntryApi"
import { lotLabel } from "../api/scientificSchemas"
import { captureModelWord, prefactorSourceWord, pstTstLevelWord, rateTreatmentWord } from "./kineticsWords"

/** What the wording needs of a kinetics record: its `barrierless` block, absent for a rate through a transition state. */
export type RateTreatmentSource = { barrierless?: BarrierlessTreatment | null }

export type RateTreatmentDetail = { label: string; value: string; /** The value is an identifier, shown as code. */ code?: boolean }

export type RateTreatmentPathPoint = {
    ordinal: number
    /** The coordinate at the point, in Å, as written. */
    distance: string
    /** The same coordinate as a number. */
    value: number
    /** The point's own calculation; null when the read did not name it. */
    calculationRef: string | null
}

export type RateTreatmentText = {
    /** One sentence, "Barrierless: ...", built only from the block's own fields. */
    summary: string
    /** The stated facts of the method, each only when the block states it. */
    details: RateTreatmentDetail[]
    /** The points of a variational rate that the read shows, in ordinal order. */
    pathPoints: RateTreatmentPathPoint[]
}

/** A number as written, without float noise: 2.8000000000000003 reads 2.8. */
function plain(value: number): string {
    return String(Number(value.toPrecision(6)))
}

/** A distance in Å with at least one decimal place: 4 reads 4.0. */
function distance(value: number): string {
    const text = plain(value)
    return text.includes(".") || text.includes("e") ? text : `${text}.0`
}

function pathText(block: BarrierlessTreatment, points: RateTreatmentPathPoint[]): string {
    const atoms = block.path_coordinate_atom_indices
    const method = atoms && atoms.length === 2
        ? `variational transition state theory along the distance between atoms ${atoms[0]} and ${atoms[1]}`
        : (rateTreatmentWord(block.method) ?? block.method)
    if (points.length === 0) return `${method}, no path points shown`
    if (points.length === 1) return `${method}, 1 path point at ${points[0].distance} Å`
    const distances = points.map((point) => point.value)
    const low = distance(Math.min(...distances))
    const high = distance(Math.max(...distances))
    return `${method}, ${points.length} path points from ${low} to ${high} Å`
}

function symmetryNumbers(block: BarrierlessTreatment): RateTreatmentDetail[] {
    const numbers = block.fragment_symmetry_numbers
    return numbers && numbers.length > 0 ? [{ label: "Fragment symmetry numbers", value: numbers.join(" and ") }] : []
}

function vrcDetails(block: BarrierlessTreatment): RateTreatmentDetail[] {
    const details: RateTreatmentDetail[] = []
    if (block.sampling_level_of_theory) details.push({ label: "Sampled at", value: lotLabel(block.sampling_level_of_theory) })
    if (block.correction_level_of_theory) details.push({ label: "Corrected at", value: lotLabel(block.correction_level_of_theory) })
    else if (block.correction_none) details.push({ label: "Corrected at", value: "no correction potential" })
    if (block.dynamical_correction_factor != null) details.push({ label: "Dynamical correction factor", value: plain(block.dynamical_correction_factor) })
    if (block.facets_sampled != null && block.facets_total != null) {
        details.push({ label: "Facets", value: `${block.facets_sampled} of ${block.facets_total} sampled` })
    }
    return [...details, ...symmetryNumbers(block)]
}

function phaseSpaceDetails(block: BarrierlessTreatment): RateTreatmentDetail[] {
    const details: RateTreatmentDetail[] = []
    if (block.potential_prefactor_au != null) details.push({ label: "Prefactor C", value: `${plain(block.potential_prefactor_au)} (atomic units)` })
    if (block.prefactor_source) details.push({ label: "Prefactor from", value: prefactorSourceWord(block.prefactor_source) ?? block.prefactor_source })
    if (block.tst_level) details.push({ label: "Transition state theory level", value: pstTstLevelWord(block.tst_level) ?? block.tst_level })
    return [...details, ...symmetryNumbers(block)]
}

function captureDetails(block: BarrierlessTreatment): RateTreatmentDetail[] {
    const details: RateTreatmentDetail[] = []
    if (block.polarizability_angstrom3 != null) details.push({ label: "Polarizability", value: `${plain(block.polarizability_angstrom3)} Å³` })
    if (block.dipole_debye != null) details.push({ label: "Dipole moment", value: `${plain(block.dipole_debye)} D` })
    return details
}

/**
 * How a rate with no saddle point was obtained, in plain words, or null for a rate through a transition state (nothing is
 * said for that one). Built only from the record's `barrierless` block: the words of each code come from
 * `kineticsWords.ts`, a code with no words is shown as code, and a method never takes the facts of another.
 */
export function rateTreatmentText(record: RateTreatmentSource): RateTreatmentText | null {
    const block = record.barrierless
    if (!block) return null
    const pathPoints = [...block.path_points]
        .sort((a, b) => a.ordinal - b.ordinal)
        .map((point) => ({ ordinal: point.ordinal, distance: distance(point.coordinate_angstrom), value: point.coordinate_angstrom, calculationRef: point.calculation_ref ?? null }))
    const name = rateTreatmentWord(block.method) ?? block.method
    switch (block.method) {
        case "variational_tst_scan":
            return { summary: `Barrierless: ${pathText(block, pathPoints)}`, details: [], pathPoints }
        case "vrc_tst":
            return { summary: `Barrierless: ${name}`, details: vrcDetails(block), pathPoints: [] }
        case "phase_space_theory":
            return {
                summary: block.potential_exponent != null
                    ? `Barrierless: ${name}, V(r) = −C/rⁿ with n = ${block.potential_exponent}`
                    : `Barrierless: ${name}`,
                details: phaseSpaceDetails(block),
                pathPoints: [],
            }
        case "capture": {
            const model = block.capture_model ? ` ${captureModelWord(block.capture_model) ?? block.capture_model} model` : ""
            return { summary: `Barrierless: ${name}${model ? `,${model}` : ""}`, details: captureDetails(block), pathPoints: [] }
        }
        case "inverse_laplace_transform":
            return {
                summary: `Barrierless: ${name}`,
                details: block.high_pressure_kinetics_ref
                    ? [{ label: "Starts from the high-pressure-limit rate", value: block.high_pressure_kinetics_ref, code: true }]
                    : [{ label: "Starts from the high-pressure-limit rate", value: "not shown" }],
                pathPoints: [],
            }
        default:
            return { summary: `Barrierless: ${name}`, details: [], pathPoints: [] }
    }
}
