import { useCallback, useEffect, useRef, useState } from "react"
import { Link, Navigate, useSearchParams } from "react-router-dom"
import "../auth.css"
import "../admin.css"
import { listAccountRequests, listGroups } from "../api/adminAccountsApi"
import { AuthApiError } from "../api/authApi"
import { AccountRequestCard } from "../components/AccountRequestCard"
import { GroupsPanel } from "../components/GroupsPanel"
import { InviteReveal } from "../components/InviteReveal"
import { useAuth } from "../hooks/useAuth"
import { useDocumentTitle } from "../hooks/useDocumentTitle"
import { AccountRequestStatusSchema } from "../types/accountRequests"
import type { AccountRequestStatus, AdminAccountRequest, AdminGroup, ApproveResponse, InviteIssued } from "../types/accountRequests"

const PAGE_SIZE = 50

const VIEWS: { key: AccountRequestStatus | "groups"; label: string }[] = [
    { key: "pending", label: "Pending" },
    { key: "approved", label: "Approved" },
    { key: "declined", label: "Declined" },
    { key: "groups", label: "Groups" },
]

type Reveal = { username: string; token: string; expiresAt: string }

/**
 * `/admin/account-requests`: the maintainers' queue of requests for an account, and the list of groups.
 *
 * Approving makes the account and gives back an invite link, shown once. TCKDB sends no email; the maintainer
 * passes the link on. The role check is a courtesy, as on `AdminPage`: every route this page calls needs an
 * admin session on the server, and nothing is requested until the role is known.
 */
export default function AccountRequestsPage() {
    useDocumentTitle("Account requests")
    const { state } = useAuth()
    const [params] = useSearchParams()
    const isAdmin = state.status === "signed-in" && state.user.role === "admin"

    const view = params.get("view") === "groups" ? "groups" : null
    const parsedStatus = AccountRequestStatusSchema.safeParse(params.get("status") ?? "pending")
    const status: AccountRequestStatus = parsedStatus.success ? parsedStatus.data : "pending"
    const current = view ?? status

    const [offset, setOffset] = useState(0)
    const [requests, setRequests] = useState<{ items: AdminAccountRequest[]; total: number } | null>(null)
    const [loadError, setLoadError] = useState<string | null>(null)
    const [activeGroups, setActiveGroups] = useState<AdminGroup[]>([])
    const [groupsError, setGroupsError] = useState(false)
    // Every invite link shown and not yet hidden, newest first. A second approval does not replace the first.
    const [reveals, setReveals] = useState<Reveal[]>([])
    const [notice, setNotice] = useState("")
    const queueHeading = useRef<HTMLHeadingElement>(null)

    // Bumped to read the queue again after something changed; the list on screen stays until the new one arrives.
    const [reads, setReads] = useState(0)
    const load = useCallback(() => setReads((n) => n + 1), [])

    // The link is shown for as long as the reader stays on the view it was issued on. Adjusted during render, as
    // React advises for state that follows a changed input.
    const [shownFor, setShownFor] = useState(current)
    if (shownFor !== current) {
        setShownFor(current)
        setReveals([])
        setNotice("")
        setOffset(0)
        setRequests(null)
    }

    useEffect(() => {
        if (!isAdmin || view !== null) return
        let cancelled = false
        listAccountRequests({ status, limit: PAGE_SIZE, offset })
            .then((page) => { if (!cancelled) { setRequests(page); setLoadError(null) } })
            .catch((caught) => {
                if (!cancelled) setLoadError(caught instanceof AuthApiError ? caught.message : "Could not load the requests.")
            })
        return () => { cancelled = true }
    }, [isAdmin, view, status, offset, reads])

    useEffect(() => {
        if (!isAdmin || view !== null) return
        let cancelled = false
        listGroups({ status: "active" })
            .then((groups) => { if (!cancelled) { setActiveGroups(groups); setGroupsError(false) } })
            .catch(() => { if (!cancelled) setGroupsError(true) })
        return () => { cancelled = true }
    }, [isAdmin, view, reads])

    if (state.status === "loading") return null
    if (state.status === "unreachable") {
        return (
            <section className="admin-page">
                <h1>Account requests</h1>
                <p role="alert">Could not reach the archive, so your sign-in state is unknown. Reload once it is back.</p>
            </section>
        )
    }
    if (state.status === "signed-out") return <Navigate to="/login" replace state={{ from: "/admin/account-requests" }} />
    if (!isAdmin) {
        return (
            <section className="admin-page">
                <h1>Account requests</h1>
                <p role="alert">This area is for administrators. Your account does not hold that role.</p>
            </section>
        )
    }

    // A link for the same account replaces the earlier one: the archive has already withdrawn that one.
    const showReveal = (username: string, token: string, expiresAt: string) =>
        setReveals((previous) => [{ username, token, expiresAt }, ...previous.filter((r) => r.username !== username)])
    const onApproved = (response: ApproveResponse) => {
        setNotice("")
        showReveal(response.username, response.invite.token, response.invite.expires_at)
        load()
    }
    const onIssued = (invite: InviteIssued) => {
        setNotice("")
        showReveal(invite.username, invite.token, invite.expires_at)
    }
    // Declining or revoking: the result is said where a screen reader will hear it. Only the link of an account whose
    // link was revoked goes; a link for any other account has not necessarily been copied yet.
    const onChanged = (message: string, revokedUsername?: string) => {
        if (revokedUsername !== undefined) setReveals((previous) => previous.filter((r) => r.username !== revokedUsername))
        setNotice(message)
        load()
        queueHeading.current?.focus()
    }
    const hideReveal = (token: string) => {
        setReveals((previous) => previous.filter((r) => r.token !== token))
        queueHeading.current?.focus()
    }

    return (
        <section className="admin-page">
            <h1>Account requests</h1>
            <p className="admin-lede">
                People ask for an account on the public form. Approving a request creates the account and an invite
                link to pass on; TCKDB sends no email.
            </p>

            <nav className="queue-nav" aria-label="Queue views">
                {VIEWS.map(({ key, label }) => (
                    <Link
                        key={key}
                        to={key === "groups" ? "?view=groups" : `?status=${key}`}
                        aria-current={current === key ? "page" : undefined}
                    >
                        {label}
                    </Link>
                ))}
            </nav>

            {reveals.map((reveal) => (
                <InviteReveal
                    key={reveal.token}
                    username={reveal.username} token={reveal.token} expiresAt={reveal.expiresAt}
                    onDismiss={() => hideReveal(reveal.token)}
                />
            ))}

            <p className="queue-notice" role="status">{notice}</p>

            {view === "groups" && <GroupsPanel />}

            {view === null && (
                <>
                    <h2 ref={queueHeading} tabIndex={-1}>{VIEWS.find((v) => v.key === status)?.label} requests</h2>
                    {loadError && <p className="auth-error" role="alert">{loadError}</p>}
                    {groupsError && <p className="auth-notice">The list of groups could not be loaded, so the approval forms offer none.</p>}
                    {requests === null && !loadError && <p>Loading requests&hellip;</p>}
                    {requests !== null && (
                        <>
                            <p className="admin-count" role="status">
                                {requests.total} {status} {requests.total === 1 ? "request" : "requests"}
                            </p>
                            {requests.items.length === 0 && <p>No {status} requests.</p>}
                            {requests.items.map((request) => (
                                <AccountRequestCard
                                    key={request.request_ref}
                                    request={request}
                                    activeGroups={activeGroups}
                                    onApproved={onApproved}
                                    onIssued={onIssued}
                                    onReload={load}
                                    onChanged={onChanged}
                                />
                            ))}
                            {requests.total > PAGE_SIZE && (
                                <div className="admin-paging">
                                    <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Previous</button>{" "}
                                    <span>{offset + 1} to {Math.min(offset + PAGE_SIZE, requests.total)} of {requests.total}</span>{" "}
                                    <button type="button" disabled={offset + PAGE_SIZE >= requests.total} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</button>
                                </div>
                            )}
                        </>
                    )}
                </>
            )}
        </section>
    )
}
