// Wire-shaped fixtures for the account-request tests. Every object here has exactly the keys the backend's
// response models carry (`backend/app/schemas/entities/account_request.py`, `contributor_group.py`), so a schema
// that drifts from the wire fails a test instead of passing against a hand-made shape.

import { HttpResponse } from "msw"

export const adminMe = {
    id: 1, username: "boss", email: "boss@example.org", full_name: "Boss Person", role: "admin", is_active: true,
}
export const curatorMe = { ...adminMe, id: 2, username: "cura", full_name: "Cura Tor", role: "curator" }
export const userMe = { ...adminMe, id: 3, username: "plain", full_name: null, role: "user" }

export function publicGroup(over: Record<string, unknown> = {}) {
    return { group_ref: "grp_green", name: "Green group", description: "Combustion modelling", ...over }
}

export function page<T>(items: T[], over: Record<string, unknown> = {}) {
    return { items, total: items.length, skip: 0, limit: 50, ...over }
}

export function adminGroup(over: Record<string, unknown> = {}) {
    return {
        group_ref: "grp_green", name: "Green group", description: "Combustion modelling", status: "active",
        merged_into_ref: null, member_count: 3, created_at: "2026-01-15T09:00:00", created_by_username: "boss",
        ...over,
    }
}

export function adminRequest(over: Record<string, unknown> = {}) {
    return {
        request_ref: "areq_one",
        status: "pending",
        created_at: "2026-02-01T10:30:00",
        submit_count: 1,
        last_submitted_at: null,
        requested_username: "newperson",
        full_name: "New Person",
        email: "new.person@example.org",
        orcid: null,
        affiliation: null,
        message: null,
        requested_group: { group_ref: "grp_green", name: "Green group" },
        proposed_group_name: null,
        decided_at: null,
        decided_by_username: null,
        decision_note: null,
        group_outcome: null,
        created_username: null,
        invite_status: "none",
        email_matches_existing_account: false,
        orcid_matches_existing_account: false,
        orcid_matches_other_request: false,
        username_matches_existing_account: false,
        prior_requests: [],
        personal_data_purged: false,
        ...over,
    }
}

/** A request that proposed a new group instead of naming one. */
export function proposalRequest(over: Record<string, unknown> = {}) {
    return adminRequest({
        request_ref: "areq_two", requested_group: null, proposed_group_name: "Blue group",
        requested_username: "proposer", full_name: "Pro Poser", email: "pro@example.org", ...over,
    })
}

export const TOKEN = "tckinv_abcdefghijklmnopqrstuvwxyz0123456789"

export function approveResponse(over: Record<string, unknown> = {}) {
    return {
        request_ref: "areq_one",
        username: "newperson",
        groups: [{ group_ref: "grp_green", name: "Green group" }],
        invite: { token: TOKEN, expires_at: "2026-02-15T10:30:00" },
        ...over,
    }
}

export function inviteIssued(over: Record<string, unknown> = {}) {
    return { username: "newperson", token: TOKEN, expires_at: "2026-02-15T10:30:00", ...over }
}

/** The envelope a coded refusal arrives in: `detail` carries `"<code>: <sentence>"`, as the routes raise it. */
export function refusal(status: number, code: string, sentence: string, context: Record<string, unknown> = {}) {
    return HttpResponse.json({ code, detail: `${code}: ${sentence}`, context }, { status })
}

/** FastAPI's request-validation answer: one `{loc, msg, type}` per rejected field, with no echo of the input. */
export function invalid(...entries: [string[], string][]) {
    return HttpResponse.json(
        {
            code: "request_validation_error",
            detail: entries.map(([loc, msg]) => ({ loc, msg, type: "value_error" })),
            context: {},
        },
        { status: 422 },
    )
}

/** A 404 as the routes raise it: the sentence quotes the ref that was asked for, with no `"<code>: "` prefix. */
export function notFound(code: string, detail: string) {
    return HttpResponse.json({ code, detail, context: {} }, { status: 404 })
}

export function rateLimited(retryAfterSeconds = 1800) {
    return HttpResponse.json(
        {
            detail: "Too many requests. Retry after the current rate-limit window expires.",
            code: "rate_limit_exceeded",
            bucket: "account_request",
            retry_after_seconds: retryAfterSeconds,
            context: { bucket: "account_request", retry_after_seconds: retryAfterSeconds },
        },
        { status: 429, headers: { "Retry-After": String(retryAfterSeconds) } },
    )
}
