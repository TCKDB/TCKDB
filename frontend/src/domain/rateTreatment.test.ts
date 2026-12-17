import { describe, expect, it } from "vitest"
import { rateTreatmentText, type RateTreatmentSource } from "./rateTreatment"

const level = (method: string, basis: string) => ({ method, basis })

function points(count: number) {
    // 1.6 to 4.0 Angstrom in equal steps, like a stretched C-H bond.
    return Array.from({ length: count }, (_, index) => ({
        ordinal: index + 1,
        coordinate_angstrom: count === 1 ? 1.6 : 1.6 + (index * 2.4) / (count - 1),
        calculation_ref: `calc_point${index + 1}`,
    }))
}

function block(method: string, patch: Record<string, unknown> = {}): RateTreatmentSource {
    return {
        barrierless: {
            method,
            potential_basis: "scanned_path",
            path_points: [],
            files: [],
            ...patch,
        },
    } as RateTreatmentSource
}

describe("rateTreatmentText", () => {
    it("says nothing for a rate through a transition state", () => {
        expect(rateTreatmentText({ barrierless: null } as RateTreatmentSource)).toBeNull()
        expect(rateTreatmentText({} as RateTreatmentSource)).toBeNull()
    })

    it("words a variational rate by its coordinate and its path points", () => {
        const text = rateTreatmentText(block("variational_tst_scan", { path_coordinate_atom_indices: [1, 5], path_points: points(7) }))
        expect(text?.summary).toBe(
            "Barrierless: variational transition state theory along the distance between atoms 1 and 5, 7 path points from 1.6 to 4.0 Å",
        )
    })

    it("words the range of a scan that runs from long to short by its smallest and largest distance", () => {
        const descending = points(4).map((point, index, all) => ({ ...point, ordinal: index + 1, coordinate_angstrom: all[all.length - 1 - index].coordinate_angstrom }))
        const text = rateTreatmentText(block("variational_tst_scan", { path_coordinate_atom_indices: [1, 5], path_points: descending }))
        expect(text?.summary).toBe("Barrierless: variational transition state theory along the distance between atoms 1 and 5, 4 path points from 1.6 to 4.0 Å")
        expect(text?.pathPoints.map((point) => point.distance)).toEqual(["4.0", "3.2", "2.4", "1.6"])
    })

    it("words a variational rate whose coordinate is not stated", () => {
        const text = rateTreatmentText(block("variational_tst_scan", { path_coordinate_atom_indices: null, path_points: points(3) }))
        expect(text?.summary).toBe("Barrierless: variational transition state theory along a scanned path, 3 path points from 1.6 to 4.0 Å")
    })

    it("words a variational rate with one point, and with none shown", () => {
        expect(rateTreatmentText(block("variational_tst_scan", { path_coordinate_atom_indices: [1, 5], path_points: points(1) }))?.summary).toBe(
            "Barrierless: variational transition state theory along the distance between atoms 1 and 5, 1 path point at 1.6 Å",
        )
        expect(rateTreatmentText(block("variational_tst_scan", { path_coordinate_atom_indices: [1, 5], path_points: [] }))?.summary).toBe(
            "Barrierless: variational transition state theory along the distance between atoms 1 and 5, no path points shown",
        )
    })

    it("keeps the points in ordinal order and gives each its calculation", () => {
        const shuffled = [...points(3)].reverse()
        const text = rateTreatmentText(block("variational_tst_scan", { path_points: shuffled }))
        expect(text?.pathPoints.map((point) => [point.ordinal, point.distance, point.calculationRef])).toEqual([
            [1, "1.6", "calc_point1"],
            [2, "2.8", "calc_point2"],
            [3, "4.0", "calc_point3"],
        ])
    })

    it("words VRC-TST and lists its levels, correction and facets", () => {
        const text = rateTreatmentText(
            block("vrc_tst", {
                potential_basis: "sampled_surface",
                sampling_level_of_theory: level("caspt2", "cc-pvdz"),
                correction_level_of_theory: level("dlpno-ccsd(t)", "cc-pvtz"),
                dynamical_correction_factor: 0.85,
                facets_sampled: 1,
                facets_total: 2,
            }),
        )
        expect(text?.summary).toBe("Barrierless: variable-reaction-coordinate transition state theory (VRC-TST)")
        expect(text?.details).toEqual([
            { label: "Sampled at", value: "caspt2/cc-pvdz" },
            { label: "Corrected at", value: "dlpno-ccsd(t)/cc-pvtz" },
            { label: "Dynamical correction factor", value: "0.85" },
            { label: "Facets", value: "1 of 2 sampled" },
        ])
    })

    it("says when a VRC-TST rate states no correction potential", () => {
        const text = rateTreatmentText(block("vrc_tst", { correction_none: true, correction_level_of_theory: null }))
        expect(text?.details).toContainEqual({ label: "Corrected at", value: "no correction potential" })
    })

    it("words phase space theory with its potential, level and prefactor source", () => {
        const text = rateTreatmentText(
            block("phase_space_theory", {
                potential_basis: "model_potential",
                potential_prefactor_au: 12.5,
                potential_exponent: 6,
                tst_level: "ej",
                prefactor_source: "estimated",
                fragment_symmetry_numbers: [6, 1],
            }),
        )
        expect(text?.summary).toBe("Barrierless: phase space theory, V(r) = −C/rⁿ with n = 6")
        expect(text?.details).toEqual([
            { label: "Prefactor C", value: "12.5 (atomic units)" },
            { label: "Prefactor from", value: "estimated" },
            { label: "Transition state theory level", value: "E and J resolved" },
            { label: "Fragment symmetry numbers", value: "6 and 1" },
        ])
    })

    it("words phase space theory without a stated exponent", () => {
        expect(rateTreatmentText(block("phase_space_theory"))?.summary).toBe("Barrierless: phase space theory")
    })

    it("words capture theory with its model and the properties it used", () => {
        const text = rateTreatmentText(
            block("capture", { potential_basis: "model_potential", capture_model: "su_chesnavich", polarizability_angstrom3: 2.6, dipole_debye: 1.85 }),
        )
        expect(text?.summary).toBe("Barrierless: capture theory, Su-Chesnavich model")
        expect(text?.details).toEqual([
            { label: "Polarizability", value: "2.6 Å³" },
            { label: "Dipole moment", value: "1.85 D" },
        ])
    })

    it("words an inverse Laplace transform by the rate it starts from", () => {
        const cited = rateTreatmentText(block("inverse_laplace_transform", { potential_basis: "inherited", high_pressure_kinetics_ref: "kin_cited" }))
        expect(cited?.summary).toBe("Barrierless: inverse Laplace transform of a high-pressure-limit rate")
        expect(cited?.details).toEqual([{ label: "Starts from the high-pressure-limit rate", value: "kin_cited", code: true }])
        const withheld = rateTreatmentText(block("inverse_laplace_transform", { high_pressure_kinetics_ref: null }))
        expect(withheld?.details).toEqual([{ label: "Starts from the high-pressure-limit rate", value: "not shown" }])
    })

    it("shows a method it has no words for as code, and never borrows another method's words", () => {
        const text = rateTreatmentText(block("new_method", { path_points: points(7), potential_exponent: 6 }))
        expect(text?.summary).toBe("Barrierless: new_method")
        expect(text?.details).toEqual([])
    })

    it("leaves out a detail the block does not state", () => {
        expect(rateTreatmentText(block("vrc_tst"))?.details).toEqual([])
        expect(rateTreatmentText(block("capture"))?.summary).toBe("Barrierless: capture theory")
    })
})
