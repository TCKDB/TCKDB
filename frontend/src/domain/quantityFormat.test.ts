import { describe, expect, it } from "vitest"
import { ABSENT, alignmentPads, alignmentPoints, DEPOSITED_SPEC_KEYS, evaluated, fillValue, fixed, fractionDigits, formatQuantity, QUANTITY_SPECS, scientific, type QuantitySpec } from "./quantityFormat"

describe("fixed", () => {
    it("rounds to the requested number of digits", () => {
        expect(fixed(143.8942674605864, 2, "kJ/mol")).toEqual({ value: "143.89", unit: "kJ/mol" })
    })

    it("uses a different digit count correctly (regression guard against a hardcoded 2)", () => {
        // If `fixed` ever ignored its `digits` argument and always rounded
        // to 2 places, this would still read "1.2346" -- catching that
        // requires a digit count that is NOT 2.
        expect(fixed(1.23456789, 4)).toEqual({ value: "1.2346", unit: null })
    })

    it("pads short decimals out to the requested precision", () => {
        expect(fixed(5, 2, "K")).toEqual({ value: "5.00", unit: "K" })
    })

    it("returns null for a null or undefined value rather than '0.00'", () => {
        expect(fixed(null, 2, "kJ/mol")).toBeNull()
        expect(fixed(undefined, 2, "kJ/mol")).toBeNull()
    })

    it("defaults unit to null when omitted", () => {
        expect(fixed(1.5, 1)).toEqual({ value: "1.5", unit: null })
    })
})

describe("scientific", () => {
    it("renders a large value in mantissa/exponent form with U+00D7-ready parts and U+2212 exponent sign", () => {
        // 1.2e13 -> magnitude >= 1e4, so this takes the exponential branch.
        const result = scientific(1.2e13, 3, "cm3 mol-1 s-1")
        expect(result).toEqual({ value: "1.20", exponent: "13", unit: "cm3 mol-1 s-1" })
    })

    it("uses U+2212 (real minus) for a negative exponent, never ASCII hyphen", () => {
        const result = scientific(1.2e-13, 3)
        expect(result?.exponent).toBe("−13")
        expect(result?.exponent?.includes("-")).toBe(false)
    })

    it("falls through to plain digits for a value inside the everyday range", () => {
        // magnitude in [1e-2, 1e4) never gets an exponent field.
        const result = scientific(4.2, 4)
        expect(result).toEqual({ value: "4.2", unit: null })
        expect(result && "exponent" in result).toBe(false)
    })

    it("renders exact zero as a plain '0', not '0e+0'", () => {
        expect(scientific(0, 3)).toEqual({ value: "0", unit: null })
    })

    it("returns null for a null, undefined, or non-finite value", () => {
        expect(scientific(null, 3)).toBeNull()
        expect(scientific(undefined, 3)).toBeNull()
        expect(scientific(Number.NaN, 3)).toBeNull()
        expect(scientific(Number.POSITIVE_INFINITY, 3)).toBeNull()
    })

    it("respects the requested significant-figure count", () => {
        // 4 sig figs, not the 3 used in the A-factor example above.
        const result = scientific(6.02214e23, 4)
        expect(result?.value).toBe("6.022")
        expect(result?.exponent).toBe("23")
    })
})

describe("fillValue", () => {
    it("renders null as absent, not as a skipped row", () => {
        expect(fillValue(null)).toEqual({ kind: "absent", text: ABSENT })
    })

    it("renders undefined as absent", () => {
        expect(fillValue(undefined)).toEqual({ kind: "absent", text: ABSENT })
    })

    it("renders an empty string as absent", () => {
        expect(fillValue("")).toEqual({ kind: "absent", text: ABSENT })
    })

    it("renders a named absence using its own sentence, not the generic ABSENT word", () => {
        expect(fillValue({ sentence: "not assigned to a conformer" }))
            .toEqual({ kind: "named-absence", text: "not assigned to a conformer" })
    })

    it("renders a Quantity with its value/unit/exponent intact", () => {
        expect(fillValue({ value: "1.20", unit: "K", exponent: "13" }))
            .toEqual({ kind: "quantity", value: "1.20", unit: "K", exponent: "13" })
    })

    it("renders a plain string or number as plain text", () => {
        expect(fillValue("approved")).toEqual({ kind: "plain", text: "approved" })
        expect(fillValue(7)).toEqual({ kind: "plain", text: "7" })
    })

    it("renders a genuine numeric zero as plain '0', never as absent", () => {
        // 0 is falsy but must not be treated the same as null/undefined/"".
        expect(fillValue(0)).toEqual({ kind: "plain", text: "0" })
    })
})

describe("formatQuantity / QUANTITY_SPECS", () => {
    it("formats thermo H298 at 2dp with kJ/mol", () => {
        expect(formatQuantity("thermo_h298_kj_mol", 143.8942674605864)).toEqual({ value: "143.89", unit: "kJ/mol" })
    })

    it("formats thermo H298 uncertainty at 2dp with kJ/mol, distinct from a 5dp reading", () => {
        // A digit-count regression (2dp -> 5dp, the review's named mutation)
        // would render "1.50000" here instead of "1.50" -- this fixture
        // value has no trailing precision beyond 2dp, so the two shapes are
        // never accidentally equal.
        expect(formatQuantity("thermo_h298_uncertainty_kj_mol", 1.5)).toEqual({ value: "1.50", unit: "kJ/mol" })
    })

    it("formats thermo S298 uncertainty at 2dp with J/mol·K, not kJ/mol", () => {
        // A unit-swap regression (J/mol·K -> kJ/mol, the review's named
        // mutation) changes the `unit` field but leaves `value` alone, so
        // this asserts the full object rather than only the numeric string.
        expect(formatQuantity("thermo_s298_uncertainty_j_mol_k", 2.5)).toEqual({ value: "2.50", unit: "J/mol·K" })
    })

    it("formats transport dipole at 3dp with D, not Å", () => {
        // A unit-swap regression (D -> Å, the review's named mutation) --
        // sigma also happens to be 3dp, so only the `unit` field would
        // expose a spec-table row swap here; asserted explicitly.
        expect(formatQuantity("transport_dipole_debye", 1.85)).toEqual({ value: "1.850", unit: "D" })
    })

    it("formats kinetics Ea at 2dp with kJ/mol, distinct from a 7dp reading", () => {
        // A digit-count regression (2dp -> 7dp, the review's named
        // mutation) would render "100.0000000" here instead of "100.00".
        expect(formatQuantity("kinetics_ea_kj_mol", 100)).toEqual({ value: "100.00", unit: "kJ/mol" })
    })

    it("formats the frequency scale factor at 4dp with no unit", () => {
        expect(formatQuantity("statmech_frequency_scale_factor", 0.9887)).toEqual({ value: "0.9887", unit: null })
    })

    it("formats transport sigma at 3dp with Å", () => {
        expect(formatQuantity("transport_sigma_angstrom", 3.4)).toEqual({ value: "3.400", unit: "Å" })
    })

    it("formats transport epsilon/k at 1dp with K", () => {
        expect(formatQuantity("transport_epsilon_over_k_k", 100)).toEqual({ value: "100.0", unit: "K" })
    })

    it("formats calculation electronic energy at 6dp with hartree", () => {
        expect(formatQuantity("calculation_electronic_energy_hartree", -76.123456789))
            .toEqual({ value: "-76.123457", unit: "hartree" })
    })

    it("formats kinetics A in scientific notation with a caller-supplied unit", () => {
        expect(formatQuantity("kinetics_a", 1.2e13, "cm³ mol⁻¹ s⁻¹"))
            .toEqual({ value: "1.20", exponent: "13", unit: "cm³ mol⁻¹ s⁻¹" })
    })

    it("formats kinetics n in scientific notation with 4 significant figures", () => {
        expect(formatQuantity("kinetics_n", 2.5)).toEqual({ value: "2.5", unit: null })
    })

    it("every spec other than the named deposited ones has a positive digit count", () => {
        const deposited: readonly string[] = DEPOSITED_SPEC_KEYS
        for (const [key, spec] of Object.entries(QUANTITY_SPECS) as [string, QuantitySpec][]) {
            if (deposited.includes(key)) {
                expect(spec.kind, key).toBe("deposited")
            } else {
                expect(spec.kind, key).not.toBe("deposited")
                expect("digits" in spec && spec.digits, key).toBeGreaterThan(0)
            }
        }
    })

    it("prints a deposited heat capacity point as stored, with J/mol·K", () => {
        expect(formatQuantity("thermo_cp_j_mol_k", 38.7)).toEqual({ value: "38.7", unit: "J/mol·K" })
        expect(formatQuantity("thermo_cp_j_mol_k", null)).toBeNull()
    })

    it("formats the 0 K enthalpy and its uncertainty to 2 decimals", () => {
        expect(formatQuantity("thermo_enthalpy_formation_0k_kj_mol", -12.345)).toEqual({ value: "-12.35", unit: "kJ/mol" })
        expect(formatQuantity("thermo_enthalpy_formation_0k_uncertainty_kj_mol", 1.2)).toEqual({ value: "1.20", unit: "kJ/mol" })
    })

    it("formats rotational constants to 4 significant figures without adding a digit", () => {
        expect(formatQuantity("statmech_rotational_constant_cm1", 9.5)).toEqual({ value: "9.5", unit: "cm⁻¹" })
        expect(formatQuantity("statmech_rotational_constant_cm1", 0.00123)).toEqual({ value: "1.23", exponent: "−3", unit: "cm⁻¹" })
        expect(formatQuantity("statmech_rotational_constant_cm1", 0.001234567)).toEqual({ value: "1.235", exponent: "−3", unit: "cm⁻¹" })
        expect(formatQuantity("statmech_rotational_constant_cm1", 20000)).toEqual({ value: "2", exponent: "4", unit: "cm⁻¹" })
    })

    it("shows a deposited quantity to at most 6 significant figures and keeps the stored value in full", () => {
        expect(formatQuantity("thermo_cp_j_mol_k", 38.92638673392166)).toEqual({ value: "38.9264", unit: "J/mol·K", full: "38.92638673392166" })
        expect(formatQuantity("thermo_reference_pressure_bar", 1.01325)).toEqual({ value: "1.01325", unit: "bar" })
        expect(formatQuantity("thermo_temperature_k", 300)).toEqual({ value: "300", unit: "K" })
        expect(formatQuantity("thermo_temperature_k", 298.1500001)).toEqual({ value: "298.15", unit: "K", full: "298.1500001" })
        expect(formatQuantity("transport_rotational_relaxation", 1234567)).toEqual({ value: "1234567", unit: null })
        expect(formatQuantity("transport_rotational_relaxation", 1.23456789e-9)).toEqual({ value: "0.00000000123457", unit: null, full: "1.23456789e-9" })
    })

    it("keeps the stored value on the exponent path and rounds a large non-integer to a whole number", () => {
        expect(formatQuantity("transport_rotational_relaxation", 1.23456789e-12)).toEqual({ value: "1.23457", exponent: "−12", unit: null, full: "1.23456789e-12" })
        expect(formatQuantity("thermo_reference_pressure_bar", 1234567.891)).toEqual({ value: "1234568", unit: "bar", full: "1234567.891" })
    })

    it("keeps 6 figures and an exponent beyond 2^53, and rounds halves symmetrically", () => {
        expect(formatQuantity("thermo_reference_pressure_bar", 1.2345678901234567e19)).toEqual({ value: "1.23457", exponent: "19", unit: "bar", full: "12345678901234567000" })
        expect(formatQuantity("thermo_reference_pressure_bar", -1234567.5)).toEqual({ value: "-1234568", unit: "bar", full: "-1234567.5" })
        expect(formatQuantity("thermo_reference_pressure_bar", 1234567.5)).toMatchObject({ value: "1234568" })
    })

    it("gives the evaluated-point H, S and G the same rule as heat capacity", () => {
        expect(formatQuantity("thermo_point_h_kj_mol", 12.3456789, null)).toEqual({ value: "12.3457", unit: null, full: "12.3456789" })
        expect(formatQuantity("thermo_point_s_j_mol_k", 200.5, null)).toEqual({ value: "200.5", unit: null })
        expect(formatQuantity("thermo_point_g_kj_mol", -71.123456789, null)).toEqual({ value: "-71.1235", unit: null, full: "-71.123456789" })
    })

    it("prints deposited quantities in plain digits", () => {
        expect(formatQuantity("thermo_reference_pressure_bar", 1)).toEqual({ value: "1", unit: "bar" })
        expect(formatQuantity("thermo_temperature_k", 298.15)).toEqual({ value: "298.15", unit: "K" })
        expect(formatQuantity("transport_polarizability_angstrom3", 2.6)).toEqual({ value: "2.6", unit: "Å³" })
        expect(formatQuantity("transport_rotational_relaxation", 1e-7)).toEqual({ value: "0.0000001", unit: null })
        expect(formatQuantity("transport_rotational_relaxation", 1.5e21)).toEqual({ value: "1.5", exponent: "21", unit: null })
        // Plain digits only while they stay exact and short: this would round to 0, so it keeps its exponent.
        expect(formatQuantity("transport_rotational_relaxation", 1e-25)).toEqual({ value: "1", exponent: "−25", unit: null })
        expect(formatQuantity("transport_rotational_relaxation", null)).toBeNull()
    })
})

describe("evaluated", () => {
    it("rounds a whole-number rate to 6 figures and keeps the served value", () => {
        expect(evaluated(24254345, "s")).toEqual({ value: "2.42543", exponent: "7", unit: "s", full: "24254345" })
    })

    it("shows a mid-range value in plain digits and a short one unchanged", () => {
        expect(evaluated(12.3456789)).toEqual({ value: "12.3457", unit: null, full: "12.3456789" })
        expect(evaluated(0.5)).toEqual({ value: "0.5", unit: null })
    })

    it("keeps an exact six-figure value without a served-value copy", () => {
        expect(evaluated(123456)).toEqual({ value: "1.23456", exponent: "5", unit: null })
        expect(evaluated(1.23456)).toEqual({ value: "1.23456", unit: null })
    })

    it("writes a small value with a minus exponent", () => {
        expect(evaluated(0.000123456789)).toEqual({ value: "1.23457", exponent: "−4", unit: null, full: "0.000123456789" })
    })

    it("treats zero, an absent value and a non-number plainly", () => {
        expect(evaluated(0)).toEqual({ value: "0", unit: null })
        expect(evaluated(null)).toBeNull()
        expect(evaluated(undefined)).toBeNull()
        expect(evaluated(Number.NaN)).toBeNull()
        expect(evaluated(Number.POSITIVE_INFINITY)).toBeNull()
    })

    it("uses the true minus sign for a negative value", () => {
        expect(evaluated(-12.3456789)).toEqual({ value: "−12.3457", unit: null, full: "-12.3456789" })
        expect(evaluated(-24254345)?.value).toBe("−2.42543")
    })

    it("gives a value that rounds up to 10000 the same form as 10000", () => {
        const rounded = evaluated(9999.995)
        const exact = evaluated(10000)
        expect(rounded).toMatchObject({ value: exact!.value, exponent: exact!.exponent })
    })
})

describe("fractionDigits and alignmentPads", () => {
    it("counts the digits after the point of the last number shown", () => {
        expect(fractionDigits("1")).toBe(0)
        expect(fractionDigits("1.01325")).toBe(5)
        expect(fractionDigits("−0.5")).toBe(1)
        expect(fractionDigits("143.90 ± 0.504")).toBe(3)
    })

    it("pads every cell so all fraction widths are as wide as the widest", () => {
        const values = ["1", "1.01325", "0.5"]
        const pads = alignmentPads(values)
        expect(pads).toEqual([5, 0, 4])
        expect(values.map((value, index) => fractionDigits(value) + pads[index])).toEqual([5, 5, 5])
    })

    it("pads nothing in a column where any value has an exponent, and nothing for a missing value", () => {
        expect(alignmentPads(["1.5", { value: "1.2", exponent: "−3" }, "10.25"])).toEqual([0, 0, 0])
        expect(alignmentPads(["1.5", null, "10.25"])).toEqual([1, 0, 0])
    })

    it("pads nothing when only some cells carry a ± spread", () => {
        expect(alignmentPads(["1.5 ± 0.25", "10.5"])).toEqual([0, 0])
    })

    it("never changes the shown text: pads are counts, not characters", () => {
        for (const pad of alignmentPads(["1", "1.25"])) expect(Number.isInteger(pad)).toBe(true)
    })
})

describe("alignmentPoints", () => {
    it("flags a cell with no point beside cells that have one", () => {
        expect(alignmentPoints(["1", "1.01325", "0.5"])).toEqual([true, false, false])
    })

    it("flags nothing when no cell has a point, when a value is missing, or when the column is only right-aligned", () => {
        expect(alignmentPoints(["1", "10", "100"])).toEqual([false, false, false])
        expect(alignmentPoints(["1", null, "1.5"])).toEqual([true, false, false])
        expect(alignmentPoints(["1", { value: "1.2", exponent: "−3" }])).toEqual([false, false])
    })
})
