import { useState } from "react"
import type { FormEvent, ReactNode } from "react"
import { declineAccountRequest, reissueInvite, revokeInvite } from "../api/adminAccountsApi"
import { AuthApiError } from "../api/authApi"
import { refusalMessage } from "../api/fieldRefusal"
import { ApproveRequestForm } from "./ApproveRequestForm"
import type {
    AdminAccountRequest, AdminGroup, ApproveResponse, GroupOutcome, InviteIssued, InviteStatus,
} from "../types/accountRequests"

const day = (value: string) => value.slice(0, 10)

const INVITE_SENTENCE: Record<InviteStatus, string> = {
    none: "No invite link was issued.",
    live: "The invite link is waiting to be used.",
    expired: "The invite link expired without being used.",
    redeemed: "The invite link was used, and the account has a password.",
    revoked: "The invite link was revoked.",
}

const OUTCOME_SENTENCE: Record<GroupOutcome, string> = {
    requested_existing: "The account joined the group the requester chose.",
    proposed_accepted: "The proposed group was added as a new group.",
    proposed_merged: "The proposal was merged into a group that already existed.",
    proposed_declined: "The proposal was declined.",
}

/** One term and its value; nothing is rendered for a value the archive does not hold. */
function Fact({ term, children }: { term: string; children: ReactNode }) {
    if (children === null || children === undefined || children === false) return null
    return <><dt>{term}</dt><dd>{children}</dd></>
}

/** The checks the archive ran against its own records, in its own words. */
function warnings(request: AdminAccountRequest): string[] {
    const found: string[] = []
    if (request.username_matches_existing_account) found.push("An account already has the requested username. Approving it as it stands will be refused; choose another username.")
    if (request.email_matches_existing_account) found.push("An account already uses this email address.")
    if (request.orcid_matches_existing_account) found.push("An account already records this ORCID iD.")
    if (request.orcid_matches_other_request) found.push("Another request carries the same ORCID iD.")
    for (const earlier of request.prior_requests) {
        const when = earlier.decided_at ? ` on ${day(earlier.decided_at)}` : ""
        found.push(`An earlier request from the same address or ORCID iD was ${earlier.status}${when}.`)
    }
    if (request.submit_count > 1) found.push(`Submitted ${request.submit_count} times. The details above are from the first submission.`)
    if (request.personal_data_purged) found.push("Personal fields cleared after the retention period.")
    return found
}

/**
 * One account request as a maintainer reads it.
 *
 * Everything the requester typed is under a label that says so; the sentences around it are the archive's own.
 * The ORCID iD is shown as a claim and never as a link or a badge: nothing here has checked it.
 */
export function AccountRequestCard({ request, activeGroups, onApproved, onIssued, onReload, onChanged }: {
    request: AdminAccountRequest
    activeGroups: AdminGroup[]
    onApproved: (response: ApproveResponse) => void
    onIssued: (invite: InviteIssued) => void
    /** The queue should be read again; nothing the page is showing is withdrawn. */
    onReload: () => void
    /**
     * This request was declined, its invite link revoked, or it turned out to be decided already: the queue should
     * be read again, and `message` said where it outlives the card.
     * `revokedUsername` names the account whose link was revoked, so a link shown for it can be withdrawn.
     */
    onChanged: (message: string, revokedUsername?: string) => void
}) {
    const [open, setOpen] = useState<"approve" | "decline" | null>(null)
    const [note, setNote] = useState("")
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const headingId = `request-${request.request_ref}`
    const checks = warnings(request)

    function toggle(next: "approve" | "decline") {
        setError(null)
        setOpen((current) => (current === next ? null : next))
    }

    async function guarded(work: () => Promise<void>, done: () => void) {
        if (busy) return
        setError(null)
        setBusy(true)
        try {
            await work()
            done()
        } catch (caught) {
            if (caught instanceof AuthApiError && (caught.code === "account_request_not_pending" || caught.code === "account_request_not_found")) {
                // The request has left the pending list, so this card goes with the reload: the page says why.
                onChanged(refusalMessage(caught))
            } else {
                setError(caught instanceof AuthApiError ? refusalMessage(caught) : "Could not reach the archive. Try again.")
            }
        } finally {
            setBusy(false)
        }
    }

    function handleDecline(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        void guarded(() => declineAccountRequest(request.request_ref, note.trim() === "" ? undefined : note.trim()), () => onChanged("Request declined."))
    }

    return (
        <article className="queue-card" aria-labelledby={`${headingId} ${headingId}-ref`}>
            <h3 id={headingId}>Request submitted {day(request.created_at)}</h3>
            <p id={`${headingId}-ref`} className="queue-ref">Reference <code>{request.request_ref}</code></p>
            <dl className="admin-facts">
                <Fact term="Username requested (as typed)">{request.requested_username}</Fact>
                <Fact term="Name (as typed)">{request.full_name}</Fact>
                <Fact term="Email (as typed)">{request.email}</Fact>
                <Fact term="ORCID iD (claimed by the requester, not verified)">{request.orcid}</Fact>
                <Fact term="Affiliation (as typed)">{request.affiliation}</Fact>
                <Fact term="Message (as typed)">{request.message === null ? null : <span className="queue-text">{request.message}</span>}</Fact>
                <Fact term="Group chosen from the list">{request.requested_group?.name}</Fact>
                <Fact term="Proposed group (as typed)">{request.proposed_group_name}</Fact>
                <Fact term="Submitted">{day(request.created_at)}</Fact>
                <Fact term="Last submitted">{request.submit_count > 1 && request.last_submitted_at ? day(request.last_submitted_at) : null}</Fact>
                <Fact term="Decided">{request.decided_at ? day(request.decided_at) : null}</Fact>
                <Fact term="Decided by">{request.decided_by_username}</Fact>
                <Fact term="Note on the decision (as typed by a maintainer)">{request.decision_note}</Fact>
                <Fact term="Account created">{request.created_username}</Fact>
                <Fact term="Group">{request.group_outcome ? OUTCOME_SENTENCE[request.group_outcome] : null}</Fact>
                <Fact term="Invite link">{request.created_username ? INVITE_SENTENCE[request.invite_status] : null}</Fact>
            </dl>

            {checks.length > 0 && (
                <ul className="queue-flags" aria-label="Checks on this request">
                    {checks.map((text, index) => <li key={index}>{text}</li>)}
                </ul>
            )}

            {error && <p className="auth-error" role="alert">{error}</p>}

            {request.status === "pending" && (
                <>
                    <div className="queue-actions">
                        <button type="button" className="api-key-revoke" aria-expanded={open === "approve"} onClick={() => toggle("approve")}>Approve</button>
                        <button type="button" className="api-key-revoke" aria-expanded={open === "decline"} onClick={() => toggle("decline")}>Decline</button>
                    </div>
                    {open === "approve" && (
                        <ApproveRequestForm
                            request={request}
                            activeGroups={activeGroups}
                            onApproved={onApproved}
                            onStale={onChanged}
                        />
                    )}
                    {open === "decline" && (
                        <form className="auth-form queue-form" aria-label={`Decline request ${request.request_ref}`} onSubmit={handleDecline}>
                            <div className="auth-field">
                                <label htmlFor={`${headingId}-note`}>Note for maintainers (not sent to the requester)</label>
                                <textarea id={`${headingId}-note`} rows={3} value={note} onChange={(event) => setNote(event.target.value)} />
                            </div>
                            <button type="submit" className="auth-submit" aria-busy={busy} aria-disabled={busy || undefined}>Confirm decline</button>
                        </form>
                    )}
                </>
            )}

            {request.status === "approved" && request.created_username && request.invite_status !== "redeemed" && (
                <div className="queue-actions">
                    <button
                        type="button" className="api-key-revoke" aria-disabled={busy || undefined}
                        onClick={() => void guarded(async () => onIssued(await reissueInvite(request.created_username!)), onReload)}
                    >
                        Issue a new invite link
                    </button>
                    {request.invite_status === "live" && (
                        <button
                            type="button" className="api-key-revoke" aria-disabled={busy || undefined}
                            onClick={() => void guarded(() => revokeInvite(request.created_username!), () => onChanged("Invite link revoked.", request.created_username!))}
                        >
                            Revoke link
                        </button>
                    )}
                </div>
            )}
        </article>
    )
}
