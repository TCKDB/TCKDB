import { describe, expect, it } from "vitest"
import { mergeLicenseNotices, noticesOfPage, pickLicenseNotices, recordLicenseSchema } from "./licenseSchema"
import { statmechListResponseSchema } from "./statmechApi"
import { thermoRecordSchema } from "./thermoApi"

const thermo = { thermo_ref: "thm_a", scientific_origin: "computed", model_kind: "nasa", review: { status: "not_reviewed" } }

describe("licence blocks on the wire", () => {
    it("parses a block, keeping the notice key and programs", () => {
        const parsed = recordLicenseSchema.parse({ identifier: "CC-BY-NC-4.0", notice_key: "orca-eula-2025-06", derived_from_programs: ["ORCA"] })
        expect(parsed).toMatchObject({ identifier: "CC-BY-NC-4.0", notice_key: "orca-eula-2025-06", derived_from_programs: ["ORCA"] })
    })

    it("treats the notice key and programs as optional", () => {
        expect(recordLicenseSchema.parse({ identifier: "CC-BY-4.0" }).derived_from_programs).toEqual([])
    })

    it("lets a record carry a block, a null or none", () => {
        expect(thermoRecordSchema.parse({ ...thermo, license: { identifier: "CC-BY-4.0", notice_key: null } }).license?.identifier).toBe("CC-BY-4.0")
        expect(thermoRecordSchema.parse({ ...thermo, license: null }).license).toBeNull()
        expect(thermoRecordSchema.parse(thermo).license).toBeUndefined()
    })

    it("lets an envelope carry notices, null or none", () => {
        const envelope = { review_summary: { approved: 0, under_review: 0, not_reviewed: 0, deprecated: 0, rejected: 0, total: 0 }, records: [], pagination: { offset: 0, limit: 50, returned: 0, total: 0 } }
        expect(statmechListResponseSchema.parse({ ...envelope, license_notices: { k: "text" } }).license_notices).toEqual({ k: "text" })
        expect(statmechListResponseSchema.parse({ ...envelope, license_notices: null }).license_notices).toBeNull()
        expect(statmechListResponseSchema.parse(envelope).license_notices).toBeUndefined()
    })
})

describe("licence notice helpers", () => {
    it("reads none from a response without notices", () => {
        expect(pickLicenseNotices({ license_notices: null })).toEqual({})
        expect(pickLicenseNotices(undefined)).toEqual({})
        expect(noticesOfPage({ license_notices: { k: "text" } })).toEqual({ k: "text" })
        expect(noticesOfPage("not a page")).toEqual({})
    })

    it("merges notices, keeping the first text for a repeated key", () => {
        expect(mergeLicenseNotices({ a: "one" }, null, { a: "two", b: "three" })).toEqual({ a: "one", b: "three" })
    })
})
