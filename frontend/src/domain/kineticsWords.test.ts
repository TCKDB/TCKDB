import { describe, expect, it } from "vitest"
import { captureModelWord, modelKindWord, originWord, prefactorSourceWord, pstTstLevelWord, rateTreatmentWord, tunnellingWord } from "./kineticsWords"

const GOLDEN = import.meta.glob("../../../backend/tests/api/golden/openapi.json", {
    import: "default",
    eager: true,
}) as Record<string, { components: { schemas: Record<string, { enum?: string[] }> } }>

const schemas = Object.values(GOLDEN)[0].components.schemas
const goldenValues = (name: string): string[] => schemas[name].enum ?? []

describe("kinetics code wording", () => {
    it.each(["arrhenius", "modified_arrhenius", "multi_arrhenius", "lindemann", "troe", "sri", "plog", "chebyshev"])("words model kind %s", (code) => {
        expect(modelKindWord(code)).toMatch(/^[A-Z]/)
        expect(modelKindWord(code)).not.toContain("_")
    })
    it.each(["computed", "experimental", "estimated"])("words origin %s", (code) => {
        expect(originWord(code)).toBe(code)
    })
    it.each(["none", "wigner", "eckart", "sct", "other"])("words tunnelling model %s", (code) => {
        expect(tunnellingWord(code)).not.toBeNull()
    })
    it("returns null for a code it does not know, including inherited object keys", () => {
        expect(modelKindWord("new_kind")).toBeNull()
        expect(originWord("toString")).toBeNull()
        expect(tunnellingWord("")).toBeNull()
    })

    describe.each([
        ["RateTreatment", rateTreatmentWord],
        ["CaptureModel", captureModelWord],
        ["PstTstLevel", pstTstLevelWord],
        ["PstPrefactorSource", prefactorSourceWord],
    ])("every %s value of the API has words", (name, word) => {
        it("found the enum in the golden OpenAPI", () => {
            expect(goldenValues(name).length).toBeGreaterThan(0)
        })
        it.each(goldenValues(name))("words %s", (code) => {
            const words = word(code)
            expect(words).not.toBeNull()
            expect(words).not.toContain("_")
        })
        it("returns null for a code it does not know, including inherited object keys", () => {
            expect(word("new_code")).toBeNull()
            expect(word("toString")).toBeNull()
        })
    })
})
