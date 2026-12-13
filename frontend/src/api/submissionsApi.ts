import { throwForFailedResponse } from "./authApi"
import {
    ApprovalSampleSchema,
    SubmissionApproveSchema,
    SubmissionAuditEventSchema,
    SubmissionOverviewPageSchema,
    SubmissionRecordLinkSchema,
    SubmissionSchema,
    type ApprovalSample,
    type Submission,
    type SubmissionApprove,
    type SubmissionAuditEvent,
    type SubmissionOverviewPage,
    type SubmissionRecordLink,
} from "../types/submission"
import { z } from "zod"

/**
 * Client for the submission reads the inspection page shows: the submission itself, its record links and audit events,
 * and the machine-review overview that lists submissions to pick from.
 *
 * Session-cookie contract as elsewhere: `credentials: "include"` on every call. The list of submissions and these reads
 * are the server's to authorise; the page checks the role first as a courtesy.
 */

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "")
const BASE = `${API_BASE}/api/v1/submissions`

/** The most a single read of record links or audit events returns. */
export const SUBMISSION_LIST_LIMIT = 200

async function readJson(url: string): Promise<unknown> {
    const response = await fetch(url, {
        method: "GET",
        credentials: "include",
        headers: { Accept: "application/json" },
    })
    if (!response.ok) return throwForFailedResponse(response)
    return response.json()
}

export async function fetchSubmission(id: number): Promise<Submission> {
    return SubmissionSchema.parse(await readJson(`${BASE}/${id}`))
}

export async function listSubmissionRecordLinks(id: number): Promise<SubmissionRecordLink[]> {
    return z
        .array(SubmissionRecordLinkSchema)
        .parse(await readJson(`${BASE}/${id}/record-links?limit=${SUBMISSION_LIST_LIMIT}`))
}

export async function listSubmissionAuditEvents(id: number): Promise<SubmissionAuditEvent[]> {
    return z
        .array(SubmissionAuditEventSchema)
        .parse(await readJson(`${BASE}/${id}/audit-events?limit=${SUBMISSION_LIST_LIMIT}`))
}

export async function listSubmissionMachineReviewOverview(options: {
    offset?: number
    limit?: number
    reviewed?: boolean
    hasOpenTasks?: boolean
    statuses?: string[]
}): Promise<SubmissionOverviewPage> {
    const params = new URLSearchParams()
    if (options.offset !== undefined) params.set("offset", String(options.offset))
    if (options.limit !== undefined) params.set("limit", String(options.limit))
    if (options.reviewed !== undefined) params.set("reviewed", String(options.reviewed))
    if (options.hasOpenTasks !== undefined) params.set("has_open_tasks", String(options.hasOpenTasks))
    for (const status of options.statuses ?? []) params.append("statuses", status)
    const query = params.toString()
    return SubmissionOverviewPageSchema.parse(
        await readJson(`${BASE}/machine-review-overview${query ? `?${query}` : ""}`),
    )
}

/** The records an approval would leave unapproved because a source they rest on is not approved, by record. */
const ApprovalPlanSchema = z.object({
    would_refuse: z
        .array(
            z.object({
                record_type: z.string(),
                record_ref: z.string().nullable().default(null),
                reason: z.string(),
                required_sources: z.array(z.unknown()).default([]),
            }),
        )
        .default([]),
})
export type ApprovalPlanRefusals = z.infer<typeof ApprovalPlanSchema>["would_refuse"]

/** `GET /submissions/{id}/approval-plan`, reduced to what would be refused. Writes nothing; refused with 400 for a submission that cannot be approved. */
export async function fetchApprovalRefusals(id: number): Promise<ApprovalPlanRefusals> {
    return ApprovalPlanSchema.parse(await readJson(`${BASE}/${id}/approval-plan`)).would_refuse
}

/** `GET /submissions/{id}/approval-sample` (curator or admin): the records an approval needs checked, and which are. */
export async function fetchApprovalSample(id: number): Promise<ApprovalSample> {
    return ApprovalSampleSchema.parse(await readJson(`${BASE}/${id}/approval-sample`))
}

/**
 * `POST /submissions/{id}/approve` (curator or admin). Refused with 409 `submission_review_incomplete` while a
 * required record is unchecked; the refusal's `context.unchecked_records` names them.
 */
export async function approveSubmission(id: number, summary?: string): Promise<SubmissionApprove> {
    const response = await fetch(`${BASE}/${id}/approve`, {
        method: "POST",
        credentials: "include",
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify(summary ? { summary } : {}),
    })
    if (!response.ok) return throwForFailedResponse(response)
    return SubmissionApproveSchema.parse(await response.json())
}
