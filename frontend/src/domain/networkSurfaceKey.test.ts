import { describe, expect, it } from "vitest"
import { ionChargeMark } from "./chemistryFormat"
import { parseSurfaceKey } from "./networkSurfaceKey"

describe("ionChargeMark", () => {
    it("writes a charge the way an ion is written: + or −, then the size from 2", () => {
        expect(ionChargeMark(1)).toBe("+")
        expect(ionChargeMark(-1)).toBe("−")
        expect(ionChargeMark(2)).toBe("2+")
        expect(ionChargeMark(-3)).toBe("3−")
    })

    it("writes nothing for a neutral species", () => {
        expect(ionChargeMark(0)).toBeNull()
    })

    it("never writes the ASCII hyphen", () => {
        expect(ionChargeMark(-2)?.includes("-")).toBe(false)
    })
})

describe("parseSurfaceKey", () => {
    it("splits a key into its formula and its charge", () => {
        expect(parseSurfaceKey("H4N2.q0")).toEqual({ formula: "H4N2", charge: 0 })
        expect(parseSurfaceKey("CHO2.q-1")).toEqual({ formula: "CHO2", charge: -1 })
        expect(parseSurfaceKey("H3N2.q2")).toEqual({ formula: "H3N2", charge: 2 })
    })

    it("reads nothing from a key the archive does not write, so the caller shows it as it came", () => {
        // The archive counts an isotope as its element, so a labelled formula is not one of its keys.
        expect(parseSurfaceKey("H2[2H]2N2.q0")).toBeNull()
        expect(parseSurfaceKey("H4N2")).toBeNull()
        expect(parseSurfaceKey("H4N2.q+1")).toBeNull()
        expect(parseSurfaceKey("h4n2.q0")).toBeNull()
        expect(parseSurfaceKey("")).toBeNull()
    })
})
