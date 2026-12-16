import { query, sendJson } from "./accountsHttp"
import {
    AccountRequestReceivedSchema,
    InviteInspectSchema,
    PublicGroupPageSchema,
    type AccountRequestBody,
    type InviteInspect,
    type PublicGroup,
} from "../types/accountRequests"
import { MeResponseSchema, type MeResponse } from "../types/auth"

/**
 * The public side of registration: the group list, the request form, and the two calls an invite link makes.
 * Nothing here needs a session. The admin side is in `adminAccountsApi.ts`.
 */

/** The active groups a requester can pick from, by name. */
export async function listPublicGroups(): Promise<PublicGroup[]> {
    return PublicGroupPageSchema.parse(await sendJson("GET", `/api/v1/groups${query({ limit: 200 })}`)).items
}

/**
 * Asks for an account. The archive answers 202 whatever the request turns out to be (a taken username, a
 * repeat and a filled honeypot included), so a resolved call says only that the request was received.
 */
export async function submitAccountRequest(body: AccountRequestBody): Promise<void> {
    AccountRequestReceivedSchema.parse(await sendJson("POST", "/api/v1/account-requests", body))
}

/** Who an unspent invite is for, without using it up. The token goes in the body, never in the URL. */
export async function inspectInvite(token: string): Promise<InviteInspect> {
    return InviteInspectSchema.parse(await sendJson("POST", "/api/v1/auth/invites/inspect", { token }))
}

/** Sets the account's password, spends the invite and starts a session (the cookie arrives with the answer). */
export async function redeemInvite(token: string, password: string): Promise<MeResponse> {
    return MeResponseSchema.parse(await sendJson("POST", "/api/v1/auth/invites/redeem", { token, password }))
}
