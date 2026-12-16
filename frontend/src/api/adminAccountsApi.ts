import { query, sendJson } from "./accountsHttp"
import {
    AdminAccountRequestPageSchema,
    AdminGroupPageSchema,
    AdminGroupSchema,
    ApproveResponseSchema,
    DeclineResponseSchema,
    InviteIssuedSchema,
    type AccountRequestStatus,
    type AdminAccountRequest,
    type AdminGroup,
    type ApproveBody,
    type ApproveResponse,
    type GroupStatus,
    type InviteIssued,
} from "../types/accountRequests"

/**
 * Client for the admin routes of `backend/app/api/routes/admin_accounts.py`. Every route needs an admin
 * session; the pages check the role before calling, but the server is what refuses.
 */

const ADMIN = "/api/v1/admin"

export async function listAccountRequests(options: {
    status: AccountRequestStatus
    limit?: number
    offset?: number
}): Promise<{ items: AdminAccountRequest[]; total: number }> {
    const path = `${ADMIN}/account-requests${query({ status: options.status, limit: options.limit, offset: options.offset })}`
    const page = AdminAccountRequestPageSchema.parse(await sendJson("GET", path))
    return { items: page.items, total: page.total }
}

/** Creates the account, its memberships and its invite. The token in the answer is not available again. */
export async function approveAccountRequest(ref: string, body: ApproveBody): Promise<ApproveResponse> {
    return ApproveResponseSchema.parse(await sendJson("POST", `${ADMIN}/account-requests/${encodeURIComponent(ref)}/approve`, body))
}

/** Declines a request. The note is for maintainers; nothing is sent to the requester. */
export async function declineAccountRequest(ref: string, note?: string): Promise<void> {
    DeclineResponseSchema.parse(
        await sendJson("POST", `${ADMIN}/account-requests/${encodeURIComponent(ref)}/decline`, note === undefined ? {} : { note }),
    )
}

/** A new invite for an account with no password; the earlier link stops working. */
export async function reissueInvite(username: string): Promise<InviteIssued> {
    return InviteIssuedSchema.parse(await sendJson("POST", `${ADMIN}/accounts/${encodeURIComponent(username)}/invite`))
}

export async function revokeInvite(username: string): Promise<void> {
    await sendJson("DELETE", `${ADMIN}/accounts/${encodeURIComponent(username)}/invite`)
}

export async function listGroups(options: { status?: GroupStatus } = {}): Promise<AdminGroup[]> {
    return AdminGroupPageSchema.parse(await sendJson("GET", `${ADMIN}/groups${query({ status: options.status, limit: 200 })}`)).items
}

export async function createGroup(input: { name: string; description?: string }): Promise<AdminGroup> {
    return AdminGroupSchema.parse(await sendJson("POST", `${ADMIN}/groups`, input))
}

/** Only the keys present are sent; `description: null` clears it. */
export async function updateGroup(ref: string, changes: { name?: string; description?: string | null }): Promise<AdminGroup> {
    return AdminGroupSchema.parse(await sendJson("PATCH", `${ADMIN}/groups/${encodeURIComponent(ref)}`, changes))
}

export async function retireGroup(ref: string): Promise<AdminGroup> {
    return AdminGroupSchema.parse(await sendJson("POST", `${ADMIN}/groups/${encodeURIComponent(ref)}/retire`))
}

export async function mergeGroup(ref: string, intoGroupRef: string): Promise<AdminGroup> {
    return AdminGroupSchema.parse(
        await sendJson("POST", `${ADMIN}/groups/${encodeURIComponent(ref)}/merge`, { into_group_ref: intoGroupRef }),
    )
}
