import { describe, expect, it } from "vitest"
import type { ThermoRecord } from "../api/thermoApi"
import {
    alignedRows, cpRows, differences, foldIdenticalRows, guardsFor, lettered, NO_PROGRAM_TEXT, pairGuard, provenanceRows, rowDiffers, sortNumber,
    thermoValueRows, valueRows, type CompareCell, type CompareColumn, type CompareRow,
} from "./speciesCompare"
import { statmechRow, thermoRow } from "./entryNumbers"

function record(ref: string, points: [number, number | null][], h298: number | null = 10, range?: [number, number], extra: Record<string, unknown> = {}): ThermoRecord {
    return {
        thermo_ref: ref, scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" },
        h298_kj_mol: h298, s298_j_mol_k: 200, enthalpy_reference_kind: "formation_298k", phase: "gas", reference_pressure_bar: 1,
        points: points.map(([temperature_k, cp_j_mol_k]) => ({ temperature_k, cp_j_mol_k })),
        temperature_coverage: range ? { record_min_k: range[0], record_max_k: range[1], covers_requested_range: true, extrapolation_distance_k: 0 } : null,
        ...extra,
    } as unknown as ThermoRecord
}

function column(thermo: ThermoRecord, entryRef: string | null = null): CompareColumn {
    const row = thermoRow(thermo)
    return { key: row.ref, kind: "thermo", ref: row.ref, entryRef, row, thermo }
}

const words = (row: { cells: CompareCell[] }) => row.cells.map((cell) => (cell.kind === "value" ? cell.value.value : cell.words))
const text = (value: string): CompareCell => ({ kind: "value", value: { label: "x", kind: "text", value, unit: null } })
const exact = (cells: CompareCell[]) => ({ key: "k", label: "k", unit: null, compare: "exact" as const, cells })

describe("compare rows", () => {
    it("lists enthalpy, entropy, phase and pressure rows, a record without a value saying Not recorded", () => {
        const rows = thermoValueRows([column(record("a", [])), column(record("b", [], null))])
        expect(rows.map((row) => row.label)).toEqual(["Enthalpy of formation, 298 K", "Entropy, 298 K", "Phase", "Reference pressure"])
        expect(rows[0].cells[1]).toEqual({ kind: "absent", words: "Not recorded" })
        expect(rows.map((row) => row.compare)).toEqual(["continuous", "continuous", "exact", "exact"])
    })

    it("adds the temperature range covered as a measured row, never a setting", () => {
        const [range] = thermoValueRows([column(record("a", [], 1, [300, 1000])), column(record("b", [], 1, [300, 500]))]).filter((row) => row.label === "Temperature range covered")
        expect(range.compare).toBe("continuous")
        expect(words(range)).toEqual(["300–1000", "300–500"])
    })

    it("shows heat capacity only where two records have a point, and never borrows or interpolates", () => {
        const rows = cpRows([
            column(record("a", [[300, 30], [400, 35], [500, 40]], 1, [300, 500])),
            column(record("b", [[300, 31], [500, 41]], 1, [300, 500])),
            column(record("c", [[300, 32], [350, 33]], 1, [300, 400])),
            column(record("d", [[200, 28]], 1)),
        ])
        expect(rows.map((row) => row.label)).toEqual(["Heat capacity at 300 K", "Heat capacity at 500 K"])
        expect(words(rows[0])).toEqual(["30", "31", "32", "Outside its range"])
        expect(words(rows[1])).toEqual(["40", "41", "Outside its range", "Outside its range"])
        expect(rows.every((row) => row.compare === "continuous")).toBe(true)
    })

    it("keeps the exponent and the stored value of a small heat capacity, and keys a row by its raw temperature", () => {
        const [row] = cpRows([column(record("a", [[300.00000001, 1.23456789e-12]])), column(record("b", [[300.00000001, 31]]))])
        const first = row.cells[0]
        expect(first.kind === "value" && first.value).toMatchObject({ value: "1.23457", exponent: "−12", full: "1.23456789e-12" })
        expect(row.key).toBe("cp-300.00000001")
        expect(row.label).toBe("Heat capacity at 300 K")
    })

    it("rounds a heat capacity to 6 significant figures and keeps the stored value", () => {
        const [row] = cpRows([column(record("a", [[300, 38.92638673392166]])), column(record("b", [[300, 31]]))])
        expect(words(row)).toEqual(["38.9264", "31"])
        const [first, second] = row.cells
        expect(first.kind === "value" && first.value.full).toBe("38.92638673392166")
        expect(second.kind === "value" && second.value.full).toBeUndefined()
    })

    it("says Not recorded for a temperature inside a record's range that it has no point at", () => {
        const rows = cpRows([
            column(record("a", [[300, 30], [400, 35], [500, 40]])),
            column(record("b", [[300, 31], [500, 41]])),
            column(record("c", [[300, 32], [400, null], [500, 42]])),
            column(record("d", [[300, 33], [400, 36], [500, 43]])),
        ])
        expect(words(rows.find((row) => row.label === "Heat capacity at 400 K") as never)).toEqual(["35", "Not recorded", "Not recorded", "36"])
    })

    it("ignores a point outside the record's stated range, for the cell and for the two-record threshold", () => {
        const rows = cpRows([
            column(record("a", [[300, 30], [2000, 70]], 1, [300, 1000])),
            column(record("b", [[300, 31], [2000, 71]], 1, [300, 1000])),
        ])
        expect(rows.map((row) => row.label)).toEqual(["Heat capacity at 300 K"])
        expect(cpRows([column(record("a", [[300, 30], [2000, 70]], 1, [300, 1000])), column(record("b", [[300, 31]], 1, [300, 1000])), column(record("c", [[2000, 71]], 1, [300, 3000]))]).map((row) => row.label))
            .toEqual(["Heat capacity at 300 K"])
    })

    it("drops rows nobody records", () => {
        expect(valueRows([column(record("a", []))], ["Treatment"]).map((row) => row.label)).not.toContain("Treatment")
    })

    it("sets statmech settings as exact rows and rotational constants as measured ones", () => {
        const row = statmechRow({
            statmech: { statmech_ref: "stm", statmech_treatment: "rrho", point_group: "D3h", external_symmetry: 6, rotational_constant_a_cm1: 9.5, review: { status: "approved" } },
        } as never)
        const rows = valueRows([{ key: "s", kind: "statmech", ref: "stm", entryRef: null, row, thermo: null }])
        expect(Object.fromEntries(rows.map((r) => [r.label, r.compare]))).toMatchObject({ Treatment: "exact", "Point group": "exact", "External symmetry number": "exact", "Rotational constant A": "continuous" })
    })
})

describe("rowDiffers", () => {
    it("compares stored values, so 1.01325 and 1.0132500001 are marked although both show 1.01325", () => {
        const rows = thermoValueRows([column(record("a", [], 1, undefined, { reference_pressure_bar: 1.01325 })), column(record("b", [], 1, undefined, { reference_pressure_bar: 1.0132500001 }))])
        const pressure = rows.find((row) => row.label === "Reference pressure") as CompareRow
        expect(words(pressure)).toEqual(["1.01325", "1.01325"])
        expect(rowDiffers(pressure, [2])).toBe(true)
        const same = thermoValueRows([column(record("a", [], 1, undefined, { reference_pressure_bar: 1.01325 })), column(record("b", [], 1, undefined, { reference_pressure_bar: 1.01325 }))])
        expect(rowDiffers(same.find((row) => row.label === "Reference pressure") as CompareRow, [2])).toBe(false)
    })

    it("marks a setting that is not the same in every record, including a 2-vs-2 split", () => {
        expect(rowDiffers(exact([text("A"), text("A"), text("B"), text("B")]), [4])).toBe(true)
        expect(rowDiffers(exact([text("A"), text("A"), text("A"), { kind: "absent", words: "Not recorded" }]), [4])).toBe(false)
        expect(rowDiffers(exact([text("A"), { kind: "absent", words: "Not recorded" }]), [2])).toBe(false)
    })

    it("compares inside each version group only", () => {
        expect(rowDiffers(exact([text("A"), text("A"), text("B"), text("B")]), [2, 2])).toBe(false)
        expect(rowDiffers(exact([text("A"), text("B"), text("B"), text("B")]), [2, 2])).toBe(true)
    })

    it("never marks a measured row", () => {
        expect(rowDiffers({ ...exact([text("1"), text("2")]), compare: "continuous" }, [2])).toBe(false)
    })
})

describe("sortNumber", () => {
    it("reads the exponent, the minus signs and ignores an uncertainty", () => {
        const number = (value: string, exponent?: string): CompareCell => ({ kind: "value", value: { label: "x", kind: "number", value, unit: null, exponent } })
        expect(sortNumber(number("1.23", "−3"))).toBeCloseTo(0.00123)
        expect(sortNumber(number("−12.5 ± 0.5"))).toBe(-12.5)
        expect(sortNumber(number("4.5", "5"))).toBe(450000)
        expect(sortNumber({ kind: "value", value: { label: "x", kind: "number", value: "38.9264", unit: null, full: "38.92638673392166" } })).toBe(38.92638673392166)
        expect(sortNumber({ kind: "absent", words: "Not recorded" })).toBeNull()
        expect(sortNumber(text("A"))).toBeNull()
    })
})

// ---------------------------------------------------------------------------
// Choosing, differences, folding, guards and provenance
// ---------------------------------------------------------------------------

const lot = (ref: string, method: string, basis: string | null, extra: Record<string, unknown> = {}) => ({ method, basis, display: `${method}/${basis}`, level_of_theory_ref: ref, ...extra })
const orca = { software_release_ref: "s_orca", software: "ORCA", version: "6.0.0" }
const gaussian = { software_release_ref: "s_g16", software: "Gaussian", version: "16 Rev C.01" }
const arkane = { software_release_ref: "s_ark", software: "Arkane", version: "4.0.0" }

/** A thermo column of a full record: levels and a program per role. */
function full(ref: string, h: number | null, extra: Record<string, unknown> = {}, levels?: Record<string, unknown>, programs?: Record<string, unknown>): CompareColumn {
    const geometry = lot("lot_g", "wb97xd", "def2tzvp")
    const energy = lot("lot_e", "dlpno-ccsd(t)-f12", "cc-pvtz-f12")
    return column(record(ref, [], h, [300, 2000], {
        levels: {
            geometry, frequency: geometry, energy, energy_source: "sp",
            geometry_software_release: gaussian, frequency_software_release: gaussian, energy_software_release: orca,
            ...levels, ...programs,
        },
        provenance: { software_release: arkane },
        review: { status: "not_reviewed" },
        ...extra,
    }))
}

describe("sentence-valued statmech rows", () => {
    it("wrap their cells, so a long treatment never pushes the next column off a phone", () => {
        const columns = [0, 1].map((index) => {
            const row = statmechRow({ statmech: { statmech_ref: `s${index}`, statmech_treatment: "rrho_1d_hr", rigid_rotor_kind: "asymmetric_top", point_group: "C2v", review: { status: "approved" } } } as never)
            return { key: `s${index}`, kind: "statmech" as const, ref: `s${index}`, entryRef: null, row, thermo: null }
        })
        const rows = alignedRows("statmech", columns)
        const wrapped = rows.filter((row) => row.wrap).map((row) => row.label)
        expect(wrapped).toEqual(expect.arrayContaining(["Treatment", "Rigid-rotor kind"]))
        expect(rows.find((row) => row.label === "Point group")?.wrap).toBeUndefined()
    })
})

describe("lettered", () => {
    const columns = ["a", "b", "c", "d"].map((ref) => column(record(ref, [])))

    it("letters the records in the order they were picked, not the archive's order", () => {
        expect(lettered(columns, ["c", "a"]).map((entry) => [entry.letter, entry.column.ref])).toEqual([["A", "c"], ["B", "a"]])
    })

    it("picks nothing from an emptied selection, where a selection never touched compares a short list whole", () => {
        expect(lettered(columns, [])).toEqual([])
        expect(lettered(columns, null)).toHaveLength(4)
    })

    it("skips an id no record has", () => {
        expect(lettered(columns, ["zz", "b"]).map((entry) => [entry.letter, entry.column.ref])).toEqual([["A", "b"]])
    })

    it("compares a short list whole, in the archive's order, when nothing was picked, and waits for a pick on a long one", () => {
        expect(lettered(columns, null).map((entry) => entry.column.ref)).toEqual(["a", "b", "c", "d"])
        const long = Array.from({ length: 7 }, (_unused, index) => column(record(`r${index}`, [])))
        expect(lettered(long, null)).toEqual([])
    })
})

describe("differences against a reference the reader chose", () => {
    const columns = [full("a", 143.9), full("b", 141.2), full("c", 150.05)]
    const rows = alignedRows("thermo", columns)
    const none = columns.map(() => null)

    it("forms no difference anywhere while no reference is chosen", () => {
        expect(differences(rows, null, none).flat().every((entry) => entry === null)).toBe(true)
    })

    it("gives every other column its signed difference from the reference, in the row's own digits, and none for the reference", () => {
        const grid = differences(rows, 1, none)
        const h = rows.findIndex((row) => row.label === "Enthalpy of formation, 298 K")
        expect(grid[h].map((entry) => (entry ? `${entry.sign}${entry.text}` : null))).toEqual(["+2.70", null, "+8.85"])
        const against = differences(rows, 0, none)
        expect(against[h].map((entry) => (entry ? `${entry.sign}${entry.text}` : null))).toEqual([null, "−2.70", "+6.15"])
    })

    it("prints every difference of one unit to the same digits, whatever digits the values themselves print", () => {
        const withCp = [
            column(record("a", [[300, 68.5582], [600, 114.163], [800, 137.756]], 10, [300, 800])),
            column(record("b", [[300, 74.9418], [600, 121.579], [800, 145.456]], 11, [300, 800])),
        ]
        const cp = alignedRows("thermo", withCp).filter((row) => row.label.startsWith("Heat capacity"))
        expect(cp.length).toBeGreaterThan(1)
        const grid = differences(cp, 0, [null, null])
        const decimals = grid.map((cells) => cells[1]?.text.split(".")[1]?.length)
        expect(new Set(decimals).size).toBe(1)
        expect(decimals[0]).toBe(2)
    })

    it("reads the stored numbers, not the rounded text", () => {
        const close = [full("a", 100.001), full("b", 100.004)]
        const closeRows = alignedRows("thermo", close)
        const h = closeRows.findIndex((row) => row.label === "Enthalpy of formation, 298 K")
        const entry = differences(closeRows, 0, [null, null])[h][1]
        expect(entry?.text).toBe("0.00")
        expect(entry?.sign).toBe("")
        expect(Number(entry?.full)).toBeCloseTo(0.003, 9)
    })

    it("forms none for a setting, a span, an empty cell or a word", () => {
        const grid = differences(rows, 0, none)
        for (const label of ["Phase", "Reference pressure", "Temperature range covered"]) {
            const at = rows.findIndex((row) => row.label === label)
            expect(grid[at].every((entry) => entry === null)).toBe(true)
        }
        const withHole = [full("a", 10), full("b", null)]
        const holeRows = alignedRows("thermo", withHole)
        const h = holeRows.findIndex((row) => row.label === "Enthalpy of formation, 298 K")
        expect(differences(holeRows, 0, [null, null])[h]).toEqual([null, null])
    })

    it("forms none for a guarded column and still forms them for the others", () => {
        const guards = [null, null, { name: "phase", reference: "gas", other: "liquid" }]
        const grid = differences(rows, 0, guards)
        const h = rows.findIndex((row) => row.label === "Enthalpy of formation, 298 K")
        expect(grid[h][1]).not.toBeNull()
        expect(grid[h][2]).toBeNull()
    })

    it("keeps the exponent of a small difference", () => {
        const statmechColumns = [0.00123, 0.00456].map((constant, index) => {
            const row = statmechRow({ statmech: { statmech_ref: `s${index}`, rotational_constant_a_cm1: constant, review: { status: "approved" } } } as never)
            return { key: `s${index}`, kind: "statmech" as const, ref: `s${index}`, entryRef: null, row, thermo: null }
        })
        const statmechRows = alignedRows("statmech", statmechColumns)
        const at = statmechRows.findIndex((row) => row.label === "Rotational constant A")
        const entry = differences(statmechRows, 0, [null, null])[at][1]
        expect(entry).toMatchObject({ sign: "+", text: "3.33", exponent: "−3" })
    })
})

describe("guards on a pair", () => {
    const reference = full("a", 10)

    it("passes records of one phase, pressure and enthalpy reference", () => {
        expect(pairGuard(reference, full("b", 11))).toBeNull()
    })

    it("gives each value with the record it belongs to: the reference's first, then the other record's", () => {
        const guard = pairGuard(full("a", 10, { phase: "liquid" }), full("b", 11))
        expect(guard).toEqual({ name: "phase", reference: "liquid", other: "gas" })
    })

    it("names the phase when it differs", () => {
        expect(pairGuard(reference, full("b", 11, { phase: "liquid" }))).toEqual({ name: "phase", reference: "gas", other: "liquid" })
    })

    it("names the reference pressure when it differs", () => {
        expect(pairGuard(reference, full("b", 11, { reference_pressure_bar: 1.01325 }))).toEqual({ name: "reference pressure", reference: "1 bar", other: "1.01325 bar" })
    })

    it("names the enthalpy reference when one record does not state it", () => {
        expect(pairGuard(reference, full("b", 11, { enthalpy_reference_kind: null }))).toEqual({ name: "enthalpy reference", reference: "formation from the elements, 298 K", other: "not stated" })
    })

    it("gives one reason, in the fixed order: phase first", () => {
        expect(pairGuard(reference, full("b", 11, { phase: "solid", reference_pressure_bar: 5, enthalpy_reference_kind: null }))).toEqual({ name: "phase", reference: "gas", other: "solid" })
    })

    it("has no guard between statistical mechanics records", () => {
        const row = statmechRow({ statmech: { statmech_ref: "s", review: { status: "approved" } } } as never)
        const one = { key: "s", kind: "statmech" as const, ref: "s", entryRef: null, row, thermo: null }
        expect(pairGuard(one, one)).toBeNull()
    })

    it("gives each column its own reason against the reference", () => {
        const columns = [reference, full("b", 11), full("c", 12, { phase: "liquid" })]
        expect(guardsFor(columns, 0)).toEqual([null, null, { name: "phase", reference: "gas", other: "liquid" }])
        expect(guardsFor(columns, null)).toEqual([null, null, null])
    })
})

describe("folding the rows that are the same", () => {
    it("separates the rows that are equal in every record, by stored value, from the rest", () => {
        const rows = alignedRows("thermo", [full("a", 143.9), full("b", 141.2)])
        const { differing, same } = foldIdenticalRows(rows)
        expect(differing.map((row) => row.label)).toContain("Enthalpy of formation, 298 K")
        expect(same.map((row) => row.label)).toEqual(expect.arrayContaining(["Entropy, 298 K", "Phase", "Reference pressure"]))
        expect(differing.length + same.length).toBe(rows.length)
    })

    it("does not fold a row a record leaves empty", () => {
        const rows = alignedRows("thermo", [full("a", 10), full("b", null)])
        expect(foldIdenticalRows(rows).same.map((row) => row.label)).not.toContain("Enthalpy of formation, 298 K")
    })

    it("tells 1.01325 from 1.0132500001 although both print the same", () => {
        const rows = alignedRows("thermo", [full("a", 1, { reference_pressure_bar: 1.01325 }), full("b", 1, { reference_pressure_bar: 1.0132500001 })])
        expect(foldIdenticalRows(rows).differing.map((row) => row.label)).toContain("Reference pressure")
    })
})

describe("provenance rows", () => {
    const orcaRecord = full("a", 10, {}, { energy: lot("lot_e2", "wb97xd", "def2tzvp") }, { energy_software_release: orca })
    const gaussianRecord = full("b", 10, {}, { energy: lot("lot_e3", "wb97xd", "def2tzvp") }, { energy_software_release: gaussian })
    const byKey = (rows: ReturnType<typeof provenanceRows>, key: string) => rows.find((row) => row.key === key)

    it("uses the program of each role, never one program for all three", () => {
        const rows = provenanceRows([orcaRecord, gaussianRecord])
        expect(byKey(rows, "geometry-program")?.cells.map((cell) => cell.text)).toEqual(["Gaussian 16 Rev C.01", "Gaussian 16 Rev C.01"])
        expect(byKey(rows, "energy-program")?.cells.map((cell) => cell.text)).toEqual(["ORCA 6.0.0", "Gaussian 16 Rev C.01"])
        expect(byKey(rows, "geometry-program")?.differs).toBe(false)
        expect(byKey(rows, "energy-program")?.differs).toBe(true)
    })

    it("says a role has no program instead of borrowing another role's", () => {
        const noEnergyProgram = full("c", 10, {}, undefined, { energy_software_release: null })
        const cell = byKey(provenanceRows([orcaRecord, noEnergyProgram]), "energy-program")?.cells[1]
        expect(cell?.text).toBe(NO_PROGRAM_TEXT)
        expect(cell?.absent).toBe(true)
    })

    it("leaves a geometry or frequency program empty when only the energy program is recorded", () => {
        const onlyEnergy = full("d", 10, {}, undefined, { geometry_software_release: null, frequency_software_release: null, energy_software_release: orca })
        const rows = provenanceRows([orcaRecord, onlyEnergy])
        expect(byKey(rows, "geometry-program")?.cells[1].text).toBe(NO_PROGRAM_TEXT)
        expect(byKey(rows, "frequency-program")?.cells[1].text).toBe(NO_PROGRAM_TEXT)
        expect(byKey(rows, "energy-program")?.cells[1].text).toBe("ORCA 6.0.0")
    })

    it("writes the energy level in the catalogue's spelling, links it, and keeps the deposited spelling for the details", () => {
        const catalogued = full("a", 10, {}, { energy: lot("lot_e", "wb97xd", "def2tzvp", { method_name: "ωB97X-D", basis_name: "def2-TZVP" }) })
        const [cell] = byKey(provenanceRows([catalogued, gaussianRecord]), "energy-level")?.cells ?? []
        expect(cell.text).toBe("ωB97X-D/def2-TZVP")
        expect(cell.to).toBe("/methods/lot_e")
        expect(cell.depositedAs).toBe("wb97xd/def2tzvp")
    })

    it("flags only the rows whose words differ", () => {
        const rows = provenanceRows([orcaRecord, gaussianRecord])
        expect(rows.filter((row) => row.differs).map((row) => row.key)).toEqual(["energy-program"])
    })

    it("lists the settings of statistical mechanics instead of the thermo model", () => {
        const make = (ref: string, treatment: string) => {
            const row = statmechRow({ statmech: { statmech_ref: ref, statmech_treatment: treatment, external_symmetry: 6, point_group: "C2v", created_at: "2026-07-29T08:26:29", review: { status: "approved" } } } as never)
            return { key: ref, kind: "statmech" as const, ref, entryRef: null, row, thermo: null, depositedAt: "2026-07-29T08:26:29" }
        }
        const rows = provenanceRows([make("a", "rrho"), make("b", "rrao")])
        expect(rows.map((row) => row.key)).toEqual(expect.arrayContaining(["fsf", "treatment", "rotor", "sym", "deposited"]))
        expect(rows.map((row) => row.key)).not.toContain("model")
        expect(byKey(rows, "treatment")?.differs).toBe(true)
        expect(byKey(rows, "deposited")?.cells[0].text).toBe("2026-07-29")
    })
})
