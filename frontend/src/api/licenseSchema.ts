import { z } from "zod"

/** The licence one record is shared under: an identifier, the notice it needs (if any) and the programs behind it. */
export const recordLicenseSchema = z.object({
    identifier: z.string(),
    notice_key: z.string().nullish(),
    derived_from_programs: z.array(z.string()).optional().default([]),
}).passthrough()

/** `license_notices` on a response envelope: notice text by key, present when any record in it needs one. */
export const licenseNoticesShape = {
    license_notices: z.record(z.string(), z.string()).nullish(),
}

export type RecordLicense = z.infer<typeof recordLicenseSchema>
export type LicenseNotices = Record<string, string>

/** The notices a parsed response carries, or none. */
export function pickLicenseNotices(parsed: { license_notices?: LicenseNotices | null } | null | undefined): LicenseNotices {
    return parsed?.license_notices ?? {}
}

/** Several responses' notices as one map; a key repeated across them keeps its first text. */
export function mergeLicenseNotices(...all: Array<LicenseNotices | null | undefined>): LicenseNotices {
    const merged: LicenseNotices = {}
    for (const notices of all) {
        for (const [key, text] of Object.entries(notices ?? {})) if (!(key in merged)) merged[key] = text
    }
    return merged
}

/** The notices off any page, for a caller that holds the page only as data. */
export function noticesOfPage(page: unknown): LicenseNotices {
    const notices = (page as { license_notices?: unknown } | null | undefined)?.license_notices
    return notices && typeof notices === "object" ? (notices as LicenseNotices) : {}
}
