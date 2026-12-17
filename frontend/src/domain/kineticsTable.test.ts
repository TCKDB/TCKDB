import { describe, expect, it } from "vitest"
import type { ReactionKineticsRecord } from "../api/reactionEntryApi"
import {
    aCellText, arrheniusTermK, computeKineticsTable, kineticsAt, convertKineticsTableRows, formatArrheniusValue, kineticsRows, log10Text, pressureText,
    rateAbsence, scientificText, sharedAUnits, TABLE_POINT_COUNT, treatmentToken,
} from "./kineticsTable"
import { buildCalculationsByRef, buildDependencyEdgesByChildRef } from "./reactionKineticsLevels"

// A=3025.44 cm³ mol⁻¹ s⁻¹, n=3.11242, Ea=39.9711 kJ/mol, 300–3000 K --
// `kin_spkzatwjlvmmnja3i5im4fl7hq`'s own live values, independently
// hand-computed (python, not this module) as k(300 K) = 17028.619...,
// k(3000 K) = 40467390077148.48 -- hand-computed to displayed precision.
const A = 3025.44
const n = 3.11242
const Ea = 39.9711

function record(overrides: Record<string, unknown> = {}) {
    return {
        plog_entries: null,
        chebyshev: null,
        falloff: null,
        is_third_body: false,
        temperature_coverage: { record_min_k: 300, record_max_k: 3000 },
        multi_arrhenius: null,
        parameters: { A, n, Ea_kj_mol: Ea },
        ...overrides,
    }
}

describe("arrheniusTermK", () => {
    it("k(300 K) matches the hand-computed value to 4 significant figures", () => {
        expect(arrheniusTermK(A, n, Ea, 300)).toBeCloseTo(17028.619287800688, 3)
    })

    it("k(3000 K) matches the hand-computed value", () => {
        expect(arrheniusTermK(A, n, Ea, 3000)).toBeCloseTo(40467390077148.48, -4)
    })
})

describe("arrheniusTermK with a reference temperature T0", () => {
    // A=1e10, n=2, Ea=0 (the exponential is exactly 1, so the ratio is pure
    // algebra): k(T0=298) / k(T0=1) at 1000 K is [A (T/298)^2] / [A T^2] = 1/298^2.
    // The expected value is derived here, not read back from the function.
    it("k at T0 = 298 over k at T0 = 1 is 1/298^2 at 1000 K", () => {
        const ratio = arrheniusTermK(1e10, 2, 0, 1000, 298) / arrheniusTermK(1e10, 2, 0, 1000, 1)
        expect(ratio).toBeCloseTo(1 / (298 * 298), 12)
    })

    it("a missing T0 is 1 K: the plain A T^n form, so servers that predate the field are unchanged", () => {
        expect(arrheniusTermK(A, n, Ea, 300)).toBe(arrheniusTermK(A, n, Ea, 300, 1))
        expect(arrheniusTermK(A, n, Ea, 300, undefined)).toBe(arrheniusTermK(A, n, Ea, 300, 1))
        expect(arrheniusTermK(A, n, Ea, 300, null)).toBe(arrheniusTermK(A, n, Ea, 300, 1))
    })

    it("the k(T) table uses the record's own T0, and T0 = 1 reproduces the pinned table", () => {
        const at298 = computeKineticsTable(record({ parameters: { A: 1e10, n: 2, Ea_kj_mol: 0, T0_k: 298 } }))!
        const at1 = computeKineticsTable(record({ parameters: { A: 1e10, n: 2, Ea_kj_mol: 0, T0_k: 1 } }))!
        const last = at298.length - 1
        expect(at298[last].k / at1[last].k).toBeCloseTo(1 / (298 * 298), 12)
        const unset = computeKineticsTable(record())!
        const explicit = computeKineticsTable(record({ parameters: { A, n, Ea_kj_mol: Ea, T0_k: 1 } }))!
        expect(unset.map((row) => row.k)).toEqual(explicit.map((row) => row.k))
    })
})

describe("computeKineticsTable", () => {
    // The literal `12` here is deliberate, not `TABLE_POINT_COUNT` --
    // comparing the module's own output against its own (possibly
    // mutated) constant would pass unconditionally regardless of what
    // that constant is set to: changing
    // `TABLE_POINT_COUNT` from 12 to 6 would leave a `toHaveLength(TABLE_POINT_COUNT)`
    // version of this assertion green.
    it("samples exactly 12 points, first and last at the record's own fitted range", () => {
        const rows = computeKineticsTable(record())!
        expect(TABLE_POINT_COUNT).toBe(12) // pins the constant's own value too
        expect(rows).toHaveLength(12)
        expect(rows[0].temperatureK).toBe(300)
        expect(rows[rows.length - 1].temperatureK).toBe(3000)
    })

    it("pins k and log10(k) at the first and last sampled temperatures against the hand-computed values", () => {
        const rows = computeKineticsTable(record())!
        expect(rows[0].k).toBeCloseTo(17028.619287800688, 3)
        expect(Math.log10(rows[0].k)).toBeCloseTo(4.231179435983835, 6)
        expect(rows[rows.length - 1].k).toBeCloseTo(40467390077148.48, -4)
        expect(Math.log10(rows[rows.length - 1].k)).toBeCloseTo(13.60710519570258, 6)
    })

    it("sums multi_arrhenius terms rather than using the (null) top-level parameters", () => {
        const rows = computeKineticsTable(record({
            parameters: { A: null, n: null, Ea_kj_mol: null },
            multi_arrhenius: [
                { entry_index: 0, A: A / 2, n, Ea_kj_mol: Ea },
                { entry_index: 1, A: A / 2, n, Ea_kj_mol: Ea },
            ],
        }))!
        // Two half-A terms at the same n/Ea sum back to the single-term value.
        expect(rows[0].k).toBeCloseTo(17028.619287800688, 3)
    })

    it("returns null for a pressure-dependent form (plog/chebyshev/falloff), never a fabricated k(T)", () => {
        expect(computeKineticsTable(record({ plog_entries: [{}] }))).toBeNull()
        expect(computeKineticsTable(record({ chebyshev: {} }))).toBeNull()
        expect(computeKineticsTable(record({ falloff: {} }))).toBeNull()
    })

    // `ArrheniusChart.tsx` refuses to plot a third-body
    // record ("rate depends on bath-gas concentration, not on temperature
    // alone"), so this table must not show the SAME numbers either -- the same T-only formula (`arrheniusTermK`) is not this
    // record's actual k(T) either, regardless of which surface renders it.
    it("returns null for a third-body record, the same as a pressure-dependent one", () => {
        expect(computeKineticsTable(record({ is_third_body: true }))).toBeNull()
    })

    it("returns null when the record has no fitted T range", () => {
        expect(computeKineticsTable(record({ temperature_coverage: null }))).toBeNull()
    })

    it("returns null when there is no A to compute from at all", () => {
        expect(computeKineticsTable(record({ parameters: { A: null, n: null, Ea_kj_mol: null } }))).toBeNull()
    })
})

describe("convertKineticsTableRows -- the table's own half of the unit selector", () => {
    it("factor 1 (identity -- viewing the record's own deposited unit) returns the SAME array, no float churn", () => {
        const rows = computeKineticsTable(record())!
        const converted = convertKineticsTableRows(rows, 1)
        expect(converted).toBe(rows)
        expect(converted[0].k).toBe(rows[0].k)
    })

    // Independently hand-computed (python): 17028.619287800688 * 1e-6 =
    // 0.017028619287800688 -- the SAME cm³->m³ factor `arrheniusUnits.test.ts`
    // and `arrheniusChartLayout.test.ts` pin for the chart's own curve, so a
    // wrong factor here would put the table and the chart in disagreement
    // even if each looked internally consistent on its own.
    it("multiplies every row's k by the given factor, leaving temperatureK untouched", () => {
        const rows = computeKineticsTable(record())!
        const converted = convertKineticsTableRows(rows, 1e-6)
        expect(converted[0].temperatureK).toBe(rows[0].temperatureK)
        expect(converted[0].k).toBeCloseTo(0.017028619287800688, 12)
        expect(converted[0].k).toBeCloseTo(rows[0].k * 1e-6, 12)
    })
})

describe("log10Text / scientificText", () => {
    it("log10Text pins the same 4-decimal figures the mock cites", () => {
        expect(log10Text(17028.619287800688)).toBe("4.2312")
        expect(log10Text(40467390077148.48)).toBe("13.6071")
    })

    it("scientificText renders a mantissa × 10^exponent with unicode superscripts", () => {
        expect(scientificText(17028.619287800688)).toBe("1.7029×10⁴")
        expect(scientificText(40467390077148.48)).toBe("4.0467×10¹³")
    })
})

// A large `A` (e.g. per_s-order) must not render as a bare 10-digit integer
// ("9444750000"), which is unreadable next to the same
// record's own k(T) column, which uses scientific notation.
describe("formatArrheniusValue", () => {
    it("renders a LARGE value (>= 1e4) in scientific notation, matching the k(T) column's own format", () => {
        expect(formatArrheniusValue(9444750000)).toBe(scientificText(9444750000))
        expect(formatArrheniusValue(9444750000)).toBe("9.4448×10⁹")
        expect(formatArrheniusValue(9444750000)).not.toContain("9444750000")
    })

    it("renders a SMALL value (< 1e-2, nonzero) in scientific notation", () => {
        expect(formatArrheniusValue(0.00234)).toBe(scientificText(0.00234))
        expect(formatArrheniusValue(0.00234)).toBe("2.3400×10⁻³")
    })

    it("leaves an ordinary-magnitude value EXACTLY as served -- never rounded, never notated", () => {
        // The exact case `ReactionEntryPage.test.tsx`'s DOM-vs-payload
        // identity test pins: A = 3025.44 must still render as the
        // literal string "3025.44", not "3.0254×10³" or a rounded "3030".
        expect(formatArrheniusValue(3025.44)).toBe("3025.44")
        expect(formatArrheniusValue(3.11242)).toBe("3.11242")
        expect(formatArrheniusValue(39.9711)).toBe("39.9711")
    })

    it("handles zero and negative values without throwing", () => {
        expect(formatArrheniusValue(0)).toBe("0")
        expect(formatArrheniusValue(-3025.44)).toBe("-3025.44")
    })

    it("boundary: exactly 1e4 and exactly 1e-2 (inclusive/exclusive per domain/quantityFormat.ts's own convention)", () => {
        expect(formatArrheniusValue(9999)).toBe("9999") // just under 1e4 -- plain
        expect(formatArrheniusValue(10000)).toBe(scientificText(10000)) // >= 1e4 -- scientific
        expect(formatArrheniusValue(0.01)).toBe("0.01") // exactly 1e-2 -- plain (not < 1e-2)
        expect(formatArrheniusValue(0.0099)).toBe(scientificText(0.0099)) // < 1e-2 -- scientific
    })
})

describe("kineticsAt", () => {
    const base = { model_kind: "modified_arrhenius", plog_entries: null, chebyshev: null, falloff: null, is_third_body: false, multi_arrhenius: null }

    it("computes k from the record's own A, n, Ea and T0", () => {
        const record = { ...base, parameters: { A: 1e10, n: 2, Ea_kj_mol: 10, T0_k: 298 } }
        expect(kineticsAt(record, 600)).toBeCloseTo(arrheniusTermK(1e10, 2, 10, 600, 298), 6)
        expect(kineticsAt(record, 600)).not.toBeCloseTo(arrheniusTermK(1e10, 2, 10, 600, 1), 0)
    })

    it("sums the terms of a multi-Arrhenius record", () => {
        const record = { ...base, model_kind: "multi_arrhenius", parameters: {}, multi_arrhenius: [{ entry_index: 0, A: 1e9, n: 0, Ea_kj_mol: 5 }, { entry_index: 1, A: 2e9, n: 1, Ea_kj_mol: 8 }] }
        expect(kineticsAt(record, 500)).toBeCloseTo(arrheniusTermK(1e9, 0, 5, 500, 1) + arrheniusTermK(2e9, 1, 8, 500, 1), 6)
    })

    it("gives no k for a falloff kind even when its falloff block is missing, nor for a third-body record", () => {
        expect(kineticsAt({ ...base, model_kind: "troe", parameters: { A: 1e10, n: 0, Ea_kj_mol: 1 } }, 500)).toBeNull()
        expect(kineticsAt({ ...base, is_third_body: true, parameters: { A: 1e10, n: 0, Ea_kj_mol: 1 } }, 500)).toBeNull()
        expect(kineticsAt({ ...base, model_kind: "plog", parameters: { A: 1e10, n: 0, Ea_kj_mol: 1 } }, 500)).toBeNull()
    })
})


// ---------------------------------------------------------------------------
// The rows of the rate table
// ---------------------------------------------------------------------------

const wb97 = { method: "wb97xd", basis: "def2tzvp", level_of_theory_ref: "lot_wb97" }
const orca = { software_release_ref: "s_orca", software: "ORCA", version: "6.0.0" }

function rate(patch: Record<string, unknown> = {}): ReactionKineticsRecord {
    return {
        kinetics_ref: "kin_a", scientific_origin: "computed", model_kind: "modified_arrhenius", review: { status: "not_reviewed" },
        parameters: { A, A_units: "cm3_mol_s", n, Ea_kj_mol: Ea }, uncertainty: {}, is_third_body: false, tunneling_model: "eckart",
        temperature_coverage: { record_min_k: 300, record_max_k: 3000 }, evidence_completeness: { score: 0, max: 0, checklist: {} },
        levels: { geometry: wb97, frequency: wb97, energy: wb97, energy_source: "sp", energy_software_release: orca },
        provenance: { primary_software: orca, software_release: { software: "Arkane", version: "4.0.0" }, workflow_tool_release: null },
        ...patch,
    } as unknown as ReactionKineticsRecord
}
const CONTEXT = { calculationsByRef: buildCalculationsByRef([]), dependencyEdgesByChildRef: buildDependencyEdgesByChildRef([]) }
const rows = (records: ReactionKineticsRecord[]) => kineticsRows(records, CONTEXT)

describe("aCellText", () => {
    it("prints A exactly as the card did", () => {
        expect(aCellText(rate())).toBe(formatArrheniusValue(3025.44))
        expect(aCellText(rate())).toBe("3025.44")
        expect(aCellText(rate({ parameters: { A: 9444750000, A_units: "per_s" } }))).toBe(formatArrheniusValue(9444750000))
        expect(aCellText(rate({ parameters: { A: 9444750000, A_units: "per_s" } }))).toBe("9.4448×10⁹")
    })

    it("is null when the record states no A", () => {
        expect(aCellText(rate({ parameters: {} }))).toBeNull()
    })
})

describe("rateAbsence", () => {
    it("says how many terms a sum of Arrhenius terms has, and names a PLOG, Chebyshev or falloff rate", () => {
        expect(rateAbsence(rate({ model_kind: "multi_arrhenius", parameters: {}, multi_arrhenius: [{ A: 1 }, { A: 2 }, { A: 3 }] }))).toBe("3 terms")
        expect(rateAbsence(rate({ model_kind: "multi_arrhenius", parameters: {}, multi_arrhenius: [{ A: 1 }] }))).toBe("1 term")
        expect(rateAbsence(rate({ model_kind: "plog", parameters: {}, plog_entries: [{}, {}] }))).toBe("PLOG, 2 pressures")
        expect(rateAbsence(rate({ model_kind: "chebyshev", parameters: {}, chebyshev: { n_temperature: 6 } }))).toBe("Chebyshev")
        expect(rateAbsence(rate({ model_kind: "troe", parameters: {}, falloff: {} }))).toBe("Falloff")
    })

    it("is null for a record with a single A", () => {
        expect(rateAbsence(rate())).toBeNull()
    })
})

describe("sharedAUnits", () => {
    it("is the unit every record with an A shares, and null when they differ or none has one", () => {
        expect(sharedAUnits(rows([rate(), rate({ kinetics_ref: "kin_b" })]))).toBe("cm3_mol_s")
        expect(sharedAUnits(rows([rate(), rate({ kinetics_ref: "kin_b", parameters: { A: 1, A_units: "per_s" } })]))).toBeNull()
        expect(sharedAUnits(rows([rate(), rate({ kinetics_ref: "kin_b", model_kind: "plog", parameters: {}, plog_entries: [{}] })]))).toBe("cm3_mol_s")
        expect(sharedAUnits(rows([rate({ parameters: {} })]))).toBeNull()
    })
})

describe("pressureText", () => {
    it("words each pressure context, and gives a stated pressure in bar", () => {
        expect(pressureText(rate({ pressure_context: "high_p_limit" }))).toBe("High-pressure limit")
        expect(pressureText(rate({ pressure_context: "apparent_at_pressure", pressure_bar: 1.01325 }))).toBe("1.01325 bar")
        expect(pressureText(rate({ pressure_context: "pressure_dependent" }))).toBe("Pressure dependent")
        expect(pressureText(rate({ pressure_context: null, pressure_bar: null }))).toBe("Not stated")
        expect(pressureText(rate({ pressure_context: null, pressure_bar: 10 }))).toBe("10 bar")
    })

    it("keeps a context this client has no word for as its code", () => {
        expect(pressureText(rate({ pressure_context: "some_new_context" }))).toBe("some new context")
    })
})

describe("treatmentToken", () => {
    it("is ts for a rate through a transition state and the method code for a barrierless one", () => {
        expect(treatmentToken(rate())).toBe("ts")
        expect(treatmentToken(rate({ barrierless: { method: "vrc_tst", potential_basis: "x", path_points: [], files: [] } }))).toBe("vrc_tst")
    })
})

describe("kineticsRows", () => {
    it("gives one row per record, in the given order, with the review, coverage, pressure and treatment", () => {
        const built = rows([rate({ review: { status: "approved" }, pressure_context: "high_p_limit" }), rate({ kinetics_ref: "kin_b", temperature_coverage: null })])
        expect(built.map((row) => row.ref)).toEqual(["kin_a", "kin_b"])
        expect(built[0]).toMatchObject({ review: "approved", coverage: [300, 3000], aUnits: "cm3_mol_s", treatment: "ts", pressure: { context: "high_p_limit", bar: null } })
        expect(built[1].coverage).toBeNull()
    })

    it("gives two records with the same values, status and method the same identity", () => {
        const [a, b] = rows([rate(), rate({ kinetics_ref: "kin_b" })])
        expect(a.identity).toBe(b.identity)
    })

    it("tells records apart by tunnelling, by a value, by status and by method", () => {
        const [base, tunnelling, value, status, method] = rows([
            rate(),
            rate({ kinetics_ref: "k2", tunneling_model: "wigner" }),
            rate({ kinetics_ref: "k3", parameters: { A, A_units: "cm3_mol_s", n: 3, Ea_kj_mol: Ea } }),
            rate({ kinetics_ref: "k4", review: { status: "approved" } }),
            rate({ kinetics_ref: "k5", levels: { geometry: wb97, frequency: wb97, energy: wb97, energy_source: "sp", energy_software_release: { ...orca, version: "6.1.0" } } }),
        ])
        for (const other of [tunnelling, value, status, method]) expect(other.identity).not.toBe(base.identity)
    })

    it("carries the method summary of the record", () => {
        const [row] = rows([rate()])
        expect(row.method.roles.find((item) => item.role === "energy")?.program?.name).toBe("ORCA")
    })
})
