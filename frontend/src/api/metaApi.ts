import { throwForFailedResponse } from "./authApi"
import { ServerMetaSchema, type AccountRegistration } from "../types/accountRequests"

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "")

/**
 * How an account can be had here, from `GET /api/v1/meta`: `open` (self-serve), `by_request` (a maintainer
 * decides) or `closed`. A reader of the sign-in page needs this to be offered only what the archive will accept.
 */
export async function fetchAccountRegistration(): Promise<AccountRegistration> {
    const response = await fetch(`${API_BASE}/api/v1/meta`, { headers: { Accept: "application/json" } })
    if (!response.ok) return throwForFailedResponse(response)
    return ServerMetaSchema.parse(await response.json()).account_registration
}
