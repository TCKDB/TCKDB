import { StorageUsageSchema, type StorageUsage } from "../types/auth"
import { readRefusal } from "./fieldRefusal"

/** The base every account-flow call is made against; empty in the browser (same origin) and in tests. */
export const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "")

/**
 * One JSON call with the session cookie attached. A failure throws a `FieldRefusalError` (an `AuthApiError` that
 * also carries the per-field messages of a 422). A 204 answers `undefined`.
 */
export async function sendJson(method: "GET" | "POST" | "PATCH" | "DELETE", path: string, body?: unknown): Promise<unknown> {
    const headers: Record<string, string> = { Accept: "application/json" }
    if (body !== undefined) headers["Content-Type"] = "application/json"
    const response = await fetch(`${API_BASE}${path}`, {
        method,
        credentials: "include",
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (!response.ok) throw await readRefusal(response)
    if (response.status === 204) return undefined
    return response.json()
}

export function query(params: Record<string, string | number | undefined>): string {
    const search = new URLSearchParams()
    for (const [key, value] of Object.entries(params)) if (value !== undefined) search.set(key, String(value))
    const text = search.toString()
    return text ? `?${text}` : ""
}

export async function fetchStorageUsage(): Promise<StorageUsage> {
    return StorageUsageSchema.parse(await sendJson("GET", "/api/v1/auth/me/storage"))
}
