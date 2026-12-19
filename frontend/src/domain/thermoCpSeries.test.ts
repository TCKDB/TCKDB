import { describe, expect, it } from "vitest"
import type { ConformerProjection } from "../api/speciesEntryApi"
import type { ThermoRecord } from "../api/thermoApi"
import { buildCpChartSeries, thermoDifferencePoints, thermoQuantityPoints, thermoQuantityUnitLabel } from "./thermoCpSeries"

function conformer(ref: string, label: string): ConformerProjection {
    return {
        conformer_group: { conformer_group_ref: ref, label },
        observations_summary: { total: 1 },
        evidence_summary: {
            calculation_count: 1, optimization_chain_count: 1, geometry_count: 1,
            evidence_coverage: { opt: 1, freq: 1, sp: 1 }, levels_of_theory: {},
        },
        observations: [], calculations: [], geometries: [],
    } as unknown as ConformerProjection
}

const conformers = [conformer("cg_one", "conformer_1"), conformer("cg_two", "conformer_2")]

// Two records with DELIBERATELY DIFFERENT nasa coefficients, points, and
// conformer links — a fixture where every field under test differs between
// the two records, so a bug that renders every series from records[0] (or
// that mixes the two up) is observable on the SECOND record, not just
// invisible-because-identical to the first.
function recordA(): ThermoRecord {
    return {
        thermo_ref: "thm_a",
        scientific_origin: "computed",
        model_kind: "nasa",
        review: { status: "not_reviewed" },
        supersession: null,
        h298_kj_mol: null, s298_j_mol_k: null, h298_uncertainty_kj_mol: null, s298_uncertainty_j_mol_k: null,
        nasa: {
            t_low: 100, t_mid: 500, t_high: 1000,
            low_temperature_coefficients: [1, 0, 0, 0, 0, 0, 0],
            high_temperature_coefficients: [1.5, 0, 0, 0, 0, 0, 0],
        },
        nasa9: null, wilhoit: null,
        points: [
            { temperature_k: 200, cp_j_mol_k: 10 },
            { temperature_k: 800, cp_j_mol_k: 20 },
        ],
        temperature_coverage: null,
        evidence_completeness: { score: 0, max: 8, checklist: {} },
        provenance: { conformer_group_ref: "cg_one" },
        group_additivity: null,
    } as unknown as ThermoRecord
}

function recordB(): ThermoRecord {
    return {
        thermo_ref: "thm_b",
        scientific_origin: "computed",
        model_kind: "nasa",
        review: { status: "not_reviewed" },
        supersession: null,
        h298_kj_mol: null, s298_j_mol_k: null, h298_uncertainty_kj_mol: null, s298_uncertainty_j_mol_k: null,
        nasa: {
            t_low: 200, t_mid: 600, t_high: 1200,
            low_temperature_coefficients: [4, 0, 0, 0, 0, 0, 0],
            high_temperature_coefficients: [5, 0, 0, 0, 0, 0, 0],
        },
        nasa9: null, wilhoit: null,
        points: [
            { temperature_k: 300, cp_j_mol_k: 77 },
            { temperature_k: 900, cp_j_mol_k: 88 },
            { temperature_k: 950, cp_j_mol_k: 99 },
        ],
        temperature_coverage: null,
        evidence_completeness: { score: 0, max: 8, checklist: {} },
        provenance: { conformer_group_ref: "cg_two" },
        group_additivity: null,
    } as unknown as ThermoRecord
}

describe("buildCpChartSeries", () => {
    it("builds one series per record, in the same order, each carrying its OWN data", () => {
        const series = buildCpChartSeries([recordA(), recordB()], conformers, null, "j_mol_k")
        expect(series).toHaveLength(2)
        expect(series[0].thermoRef).toBe("thm_a")
        expect(series[1].thermoRef).toBe("thm_b")

        // The second record's own measured points -- asserted directly,
        // not merely "some series has 3 points somewhere" -- catches a
        // records[0]-only bug, which would make series[1] either absent
        // or an exact copy of series[0]'s two-point/cg_one data.
        expect(series[1].measured).toEqual([
            { temperatureK: 300, cpDisplay: 77 },
            { temperatureK: 900, cpDisplay: 88 },
            { temperatureK: 950, cpDisplay: 99 },
        ])
        expect(series[1].label).toBe("Conformer Group 2")
        expect(series[0].label).toBe("Conformer Group 1")

        // The two records' fitted curves are genuinely different (t_mid,
        // t_high, and coefficients all differ) -- confirms series[1] was
        // built from recordB's own nasa block, not recordA's.
        expect(series[0].fitted!.high.at(-1)!.temperatureK).toBe(1000)
        expect(series[1].fitted!.high.at(-1)!.temperatureK).toBe(1200)
    })

    it("distinguishes the SELECTED conformer's series from the others via isSelected, driven by the link only", () => {
        const series = buildCpChartSeries([recordA(), recordB()], conformers, "cg_two", "j_mol_k")
        expect(series[0].isSelected).toBe(false)
        expect(series[1].isSelected).toBe(true)

        // No selection at all -> nothing is selected, never a default first-record highlight.
        const noneSelected = buildCpChartSeries([recordA(), recordB()], conformers, null, "j_mol_k")
        expect(noneSelected[0].isSelected).toBe(false)
        expect(noneSelected[1].isSelected).toBe(false)
    })

    it("falls back to a label naming the record's own ref when it has no conformer link -- never the bare ref alone", () => {
        // Bare `thm_unlinked` would collide, string-for-string, with the
        // record card's own `<code>{thermo_ref}</code>` elsewhere on the
        // same tab -- see the comment on `seriesLabel` in thermoCpSeries.ts.
        const unlinked = { ...recordA(), thermo_ref: "thm_unlinked", provenance: { conformer_group_ref: null } } as ThermoRecord
        const series = buildCpChartSeries([unlinked], conformers, null, "j_mol_k")
        expect(series[0].label).toBe("Unlinked record thm_unlinked")
    })

    it("reports hasUsableFit/hasMeasuredPoints independently -- a record can have either, both, or neither", () => {
        const fitOnly = { ...recordA(), points: null } as ThermoRecord
        const pointsOnly = { ...recordA(), nasa: null } as ThermoRecord

        expect(buildCpChartSeries([fitOnly], conformers, null, "j_mol_k")[0].hasUsableFit).toBe(true)
        expect(buildCpChartSeries([fitOnly], conformers, null, "j_mol_k")[0].hasMeasuredPoints).toBe(false)

        expect(buildCpChartSeries([pointsOnly], conformers, null, "j_mol_k")[0].hasUsableFit).toBe(false)
        expect(buildCpChartSeries([pointsOnly], conformers, null, "j_mol_k")[0].hasMeasuredPoints).toBe(true)
    })

    it("converts measured and fitted values for display without touching the underlying arithmetic", () => {
        const jSeries = buildCpChartSeries([recordA()], conformers, null, "j_mol_k")[0]
        const calSeries = buildCpChartSeries([recordA()], conformers, null, "cal_mol_k")[0]
        expect(jSeries.measured[0].cpDisplay).toBe(10)
        expect(calSeries.measured[0].cpDisplay).toBeCloseTo(10 / 4.184, 10)
        // Round-tripping the displayed cal value back to J reproduces the
        // original stored measured value exactly.
        expect(calSeries.measured[0].cpDisplay * 4.184).toBeCloseTo(jSeries.measured[0].cpDisplay, 9)
    })
})

// ---------------------------------------------------------------------------
// The quantities a comparison draws: one function gives the points the chart and the table both read.
// ---------------------------------------------------------------------------

function withPoints(extra: Record<string, unknown>): ThermoRecord {
    return {
        ...recordA(), thermo_ref: "thm_q", h298_kj_mol: 100,
        temperature_coverage: { record_min_k: 300, record_max_k: 1000, covers_requested_range: true, extrapolation_distance_k: 0 },
        points: [
            { temperature_k: 200, cp_j_mol_k: 9, h_kj_mol: 98, s_j_mol_k: 150 },
            { temperature_k: 300, cp_j_mol_k: 10, h_kj_mol: 100.5, s_j_mol_k: 200 },
            { temperature_k: 500, cp_j_mol_k: 20, h_kj_mol: 108, s_j_mol_k: 230 },
            { temperature_k: 1000, cp_j_mol_k: 30, h_kj_mol: 130, s_j_mol_k: 290 },
            { temperature_k: 2000, cp_j_mol_k: 40, h_kj_mol: 200, s_j_mol_k: 350 },
        ],
        ...extra,
    } as unknown as ThermoRecord
}

describe("thermoQuantityPoints", () => {
    it("keeps only deposited points inside the record's own range, for Cp, enthalpy change and entropy", () => {
        const record = withPoints({})
        expect(thermoQuantityPoints(record, "cp")).toEqual([{ temperatureK: 300, value: 10 }, { temperatureK: 500, value: 20 }, { temperatureK: 1000, value: 30 }])
        expect(thermoQuantityPoints(record, "s").map((point) => point.value)).toEqual([200, 230, 290])
    })

    it("reads the enthalpy change as the point's own enthalpy minus the record's own enthalpy at 298 K", () => {
        expect(thermoQuantityPoints(withPoints({}), "dh")).toEqual([{ temperatureK: 300, value: 0.5 }, { temperatureK: 500, value: 8 }, { temperatureK: 1000, value: 30 }])
    })

    it("draws no enthalpy change for a record with no enthalpy at 298 K or a point without one, and borrows nothing", () => {
        expect(thermoQuantityPoints(withPoints({ h298_kj_mol: null }), "dh")).toEqual([])
        const gap = withPoints({ points: [{ temperature_k: 300, cp_j_mol_k: 10, h_kj_mol: null }, { temperature_k: 500, cp_j_mol_k: 20, h_kj_mol: 108 }] })
        expect(thermoQuantityPoints(gap, "dh")).toEqual([])
        expect(thermoQuantityPoints(gap, "cp")).toHaveLength(2)
    })

    it("falls back to the span of the points when the record states no range", () => {
        const record = withPoints({ temperature_coverage: null })
        expect(thermoQuantityPoints(record, "cp").map((point) => point.temperatureK)).toEqual([200, 300, 500, 1000, 2000])
    })

    it("names the calorie units as a display conversion", () => {
        expect(thermoQuantityUnitLabel("dh", "j_mol_k")).toBe("kJ/mol")
        expect(thermoQuantityUnitLabel("dh", "cal_mol_k")).toBe("kcal/mol")
        expect(thermoQuantityUnitLabel("s", "cal_mol_k")).toBe("cal/mol·K")
    })
})

describe("thermoDifferencePoints", () => {
    it("is other minus reference, only where both deposit a point", () => {
        const reference = [{ temperatureK: 300, value: 10 }, { temperatureK: 500, value: 20 }]
        const other = [{ temperatureK: 300, value: 11.5 }, { temperatureK: 400, value: 15 }, { temperatureK: 500, value: 19 }, { temperatureK: 600, value: 3 }]
        expect(thermoDifferencePoints(other, reference)).toEqual([{ temperatureK: 300, value: 1.5 }, { temperatureK: 500, value: -1 }])
    })
})

describe("buildCpChartSeries for a comparison", () => {
    it("clips the fit and the points to the record's own range and has no fit for enthalpy or entropy", () => {
        const record = withPoints({ nasa: { t_low: 100, t_mid: 500, t_high: 2000, low_temperature_coverage: null, low_temperature_coefficients: [1, 0, 0, 0, 0, 0, 0], high_temperature_coefficients: [1.5, 0, 0, 0, 0, 0, 0] } })
        const [cp] = buildCpChartSeries([record], [], null, "j_mol_k", { clip: true })
        const temperatures = [...cp.measured, ...(cp.fitted?.low ?? []), ...(cp.fitted?.high ?? [])].map((point) => point.temperatureK)
        expect(Math.min(...temperatures)).toBeGreaterThanOrEqual(300)
        expect(Math.max(...temperatures)).toBeLessThanOrEqual(1000)
        const [dh] = buildCpChartSeries([record], [], null, "j_mol_k", { clip: true, quantity: "dh" })
        expect(dh.fitted).toBeNull()
        expect(dh.measured.map((point) => point.cpDisplay)).toEqual([0.5, 8, 30])
        const [open] = buildCpChartSeries([record], [], null, "j_mol_k")
        expect(open.measured).toHaveLength(5)
    })
})
