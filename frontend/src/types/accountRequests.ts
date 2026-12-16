import { z } from "zod"

/**
 * Runtime + static types for the account-request flow.
 *
 * Source of truth: `backend/app/schemas/entities/account_request.py` and `contributor_group.py`, served by
 * `backend/app/api/routes/account_requests.py`, `admin_accounts.py` and `auth.py`. Each object mirrors one response
 * model, with every key it carries.
 *
 * What is typed here was typed by a requester or a maintainer: usernames, names, addresses, ORCID iDs,
 * affiliations, messages, proposed group names and notes. None of it is TCKDB's own wording, and pages show it
 * under a label that says so.
 */

export const AccountRegistrationSchema = z.enum(["open", "by_request", "closed"])
export type AccountRegistration = z.infer<typeof AccountRegistrationSchema>

/** `GET /api/v1/meta`: only the part the account pages read. */
export const ServerMetaSchema = z.object({
    account_registration: AccountRegistrationSchema,
}).passthrough()

const page = <T extends z.ZodType>(item: T) => z.object({
    items: z.array(item),
    total: z.number().int(),
    skip: z.number().int(),
    limit: z.number().int(),
})

/** A group as the public list shows it. */
export const PublicGroupSchema = z.object({
    group_ref: z.string(),
    name: z.string(),
    description: z.string().nullable(),
})
export type PublicGroup = z.infer<typeof PublicGroupSchema>
export const PublicGroupPageSchema = page(PublicGroupSchema)

/** The one answer the public form gives, whatever the request turns out to be. */
export const AccountRequestReceivedSchema = z.object({ status: z.literal("received") })

/** What the public form sends. Exactly one of `group_ref` and `proposed_group_name` is present. */
export type AccountRequestBody = {
    requested_username: string
    full_name: string
    email: string
    orcid?: string
    affiliation?: string
    group_ref?: string
    proposed_group_name?: string
    message?: string
    website?: string
}

export const AccountRequestStatusSchema = z.enum(["pending", "approved", "declined"])
export type AccountRequestStatus = z.infer<typeof AccountRequestStatusSchema>

export const InviteStatusSchema = z.enum(["none", "live", "expired", "redeemed", "revoked"])
export type InviteStatus = z.infer<typeof InviteStatusSchema>

export const GroupOutcomeSchema = z.enum([
    "requested_existing", "proposed_accepted", "proposed_merged", "proposed_declined",
])
export type GroupOutcome = z.infer<typeof GroupOutcomeSchema>

export const GroupRefSchema = z.object({ group_ref: z.string(), name: z.string() })
export type GroupRef = z.infer<typeof GroupRefSchema>

export const PriorRequestSchema = z.object({
    request_ref: z.string(),
    status: AccountRequestStatusSchema,
    decided_at: z.string().nullable(),
})

export const AdminAccountRequestSchema = z.object({
    request_ref: z.string(),
    status: AccountRequestStatusSchema,
    created_at: z.string(),
    submit_count: z.number().int(),
    last_submitted_at: z.string().nullable(),
    requested_username: z.string().nullable(),
    full_name: z.string().nullable(),
    email: z.string().nullable(),
    orcid: z.string().nullable(),
    affiliation: z.string().nullable(),
    message: z.string().nullable(),
    requested_group: GroupRefSchema.nullable(),
    proposed_group_name: z.string().nullable(),
    decided_at: z.string().nullable(),
    decided_by_username: z.string().nullable(),
    decision_note: z.string().nullable(),
    group_outcome: GroupOutcomeSchema.nullable(),
    created_username: z.string().nullable(),
    invite_status: InviteStatusSchema,
    email_matches_existing_account: z.boolean(),
    orcid_matches_existing_account: z.boolean(),
    orcid_matches_other_request: z.boolean(),
    username_matches_existing_account: z.boolean(),
    prior_requests: z.array(PriorRequestSchema),
    personal_data_purged: z.boolean(),
})
export type AdminAccountRequest = z.infer<typeof AdminAccountRequestSchema>
export const AdminAccountRequestPageSchema = page(AdminAccountRequestSchema)

export const GroupActionSchema = z.enum(["use_requested", "accept_proposed", "merge_proposed", "decline_proposed"])
export type GroupAction = z.infer<typeof GroupActionSchema>

/** What approving sends: only these keys, which the backend's model accepts and no others. */
export type ApproveBody = {
    username?: string
    group_action: GroupAction
    group_ref?: string
    accepted_name?: string
    extra_group_refs?: string[]
}

/** The token is here, once: the response is served `no-store` and no page keeps it past its own state. */
export const ApproveResponseSchema = z.object({
    request_ref: z.string(),
    username: z.string(),
    groups: z.array(GroupRefSchema),
    invite: z.object({ token: z.string(), expires_at: z.string() }),
})
export type ApproveResponse = z.infer<typeof ApproveResponseSchema>

export const DeclineResponseSchema = z.object({
    request_ref: z.string(),
    status: AccountRequestStatusSchema,
})

export const InviteIssuedSchema = z.object({
    username: z.string(),
    token: z.string(),
    expires_at: z.string(),
})
export type InviteIssued = z.infer<typeof InviteIssuedSchema>

export const InviteInspectSchema = z.object({
    username: z.string(),
    full_name: z.string().nullable(),
    expires_at: z.string(),
})
export type InviteInspect = z.infer<typeof InviteInspectSchema>

export const GroupStatusSchema = z.enum(["active", "merged", "retired"])
export type GroupStatus = z.infer<typeof GroupStatusSchema>

export const AdminGroupSchema = z.object({
    group_ref: z.string(),
    name: z.string(),
    description: z.string().nullable(),
    status: GroupStatusSchema,
    merged_into_ref: z.string().nullable(),
    member_count: z.number().int(),
    created_at: z.string(),
    created_by_username: z.string().nullable(),
})
export type AdminGroup = z.infer<typeof AdminGroupSchema>
export const AdminGroupPageSchema = page(AdminGroupSchema)
