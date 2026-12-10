import { describe, expect, it } from "vitest"
import { licenceWords, noticeAnchorId, noticeParagraphs, noticeWords } from "./licenceWords"

describe("licenceWords", () => {
    it("names each licence the API sends, with its canonical page", () => {
        expect(licenceWords("CC-BY-4.0")).toEqual({ label: "CC BY 4.0", href: "https://creativecommons.org/licenses/by/4.0/" })
        expect(licenceWords("CC-BY-NC-4.0")).toEqual({ label: "CC BY-NC 4.0 (non-commercial)", href: "https://creativecommons.org/licenses/by-nc/4.0/" })
    })

    it("has no words for an identifier it does not know", () => {
        expect(licenceWords("GPL-3.0")).toBeNull()
        expect(licenceWords("toString")).toBeNull()
    })
})

describe("noticeWords", () => {
    it("flags the ORCA notice by name", () => {
        expect(noticeWords("orca-eula-2025-06")).toEqual({ flag: "Contains ORCA data", title: "ORCA notice" })
    })

    it("uses generic words for a notice it does not know, never ORCA's", () => {
        expect(noticeWords("other-2030")).toEqual({ flag: "Comes with a licence notice", title: "Licence notice" })
    })
})

describe("noticeParagraphs", () => {
    it("splits on blank lines and trims", () => {
        expect(noticeParagraphs("First line.\nStill first.\n\n  Second.  \n\n\nThird.")).toEqual(["First line.\nStill first.", "Second.", "Third."])
    })

    it("gives nothing for empty text", () => {
        expect(noticeParagraphs("  \n ")).toEqual([])
    })
})

describe("noticeAnchorId", () => {
    it("is stable and safe to use as an id", () => {
        expect(noticeAnchorId("orca-eula-2025-06")).toBe("licence-notice-orca-eula-2025-06")
    })
})
