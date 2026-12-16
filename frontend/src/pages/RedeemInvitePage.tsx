import { useCallback, useEffect, useRef, useState } from "react"
import type { FormEvent } from "react"
import { Link, useLocation, useNavigate } from "react-router-dom"
import "../auth.css"
import { inspectInvite } from "../api/accountRequestsApi"
import { AuthApiError } from "../api/authApi"
import { FieldRefusalError, retryAdvice } from "../api/fieldRefusal"
import { fetchAccountRegistration } from "../api/metaApi"
import { FieldError } from "../components/FieldError"
import { parseInviteInput, readInviteTokenFromLocation, stripInviteFragment } from "../domain/inviteLink"
import { useAuth } from "../hooks/useAuth"
import { useDocumentTitle } from "../hooks/useDocumentTitle"
import { useFocusInvalid } from "../hooks/useFocusInvalid"
import type { AccountRegistration, InviteInspect } from "../types/accountRequests"

/** Refusals after which this link will never work: the password form is not offered again. */
const TERMINAL_CODES = new Set(["invite_invalid", "invite_expired", "invite_already_used", "account_has_credential"])

type Phase =
    | { step: "paste" }
    | { step: "checking" }
    | { step: "ready"; invite: InviteInspect }
    | { step: "refused"; message: string; code?: string; retryable: boolean }

const isoDate = (value: string) => value.slice(0, 10)

/** The archive's own sentence, with what to do next where the link can no longer be used. */
function describeRefusal(error: unknown, checking = false): { message: string; code?: string; terminal: boolean } {
    if (!(error instanceof AuthApiError)) {
        return { message: "Could not reach the archive. Try again.", terminal: false }
    }
    // The archive refused the token's shape (for example, one far too long). Sending it again cannot change that.
    if (checking && error.status === 422) {
        return { message: "That does not look like an invite link. Check that you copied all of it, and nothing more.", code: error.code, terminal: true }
    }
    if (error.status === 429) {
        const wait = retryAdvice(error)
        return { message: `Too many requests. Try again in about ${wait ?? "a few minutes"}.`, code: error.code, terminal: false }
    }
    // The inactive-account answer has no code of its own, only the status and a bare sentence.
    const terminal = TERMINAL_CODES.has(error.code ?? "") || error.status === 403
    // A used link belongs to an account that already has a password, and no new link can be issued for it.
    const advice = error.code === "invite_expired"
        ? " Ask the maintainer who sent it for a new link."
        : error.code === "invite_already_used"
            ? " The account already has a password; sign in with it."
            : ""
    return { message: `${error.message}${advice}`, code: error.code, terminal }
}

/**
 * `/invite`: set a password with an invite link a maintainer sent.
 *
 * The token arrives in the URL fragment. It is read as soon as it appears (on load, or when a link that changes
 * only the fragment is opened in this tab), removed from the address bar and the history entry, and held in this
 * component's state only: never stored, logged or put in a request URL (the archive takes it in the request body
 * for the same reason). Checking the link does not use it up; setting a password does.
 */
export default function RedeemInvitePage() {
    useDocumentTitle("Set your password")
    const { state, redeemInvite } = useAuth()
    const navigate = useNavigate()
    const location = useLocation()
    // Read without side effects (a render may run twice); the fragment is removed in the effect below.
    const [token, setToken] = useState<string | null>(() => readInviteTokenFromLocation())
    const [attempt, setAttempt] = useState(0)
    const [phase, setPhase] = useState<Phase>(() => (token === null ? { step: "paste" } : { step: "checking" }))
    const [pasted, setPasted] = useState("")
    const [password, setPassword] = useState("")
    const [passwordError, setPasswordError] = useState<string | undefined>()
    const [formError, setFormError] = useState<string | null>(null)
    const [submitting, setSubmitting] = useState(false)
    // Whether account requests can be made here; asked only when a refused link would offer to make one.
    const [registration, setRegistration] = useState<AccountRegistration | null>(null)
    const formRef = useRef<HTMLFormElement>(null)
    const pasteRef = useRef<HTMLInputElement>(null)
    const refusalRef = useRef<HTMLParagraphElement>(null)
    const readyRef = useRef<HTMLParagraphElement>(null)
    const lastStep = useRef(phase.step)
    // Set by what the visitor does; focus follows a change of step only after one, never on the load-time check.
    const moveFocus = useRef(false)
    const focusInvalid = useFocusInvalid(formRef)

    // First, so the token leaves the address bar before anything else this page does.
    useEffect(() => { stripInviteFragment() }, [])

    // A link opened in this tab while the page is already showing is a same-document navigation: the page does not
    // remount, so the fragment is taken up here, whether it came from the address bar or from a router link.
    const takeUpFragment = useCallback(() => {
        const next = readInviteTokenFromLocation()
        if (next === null) return
        moveFocus.current = true
        stripInviteFragment()
        setPassword("")
        setPasswordError(undefined)
        setFormError(null)
        setPhase({ step: "checking" })
        setToken(next)
        setAttempt((n) => n + 1)
    }, [])
    useEffect(() => {
        window.addEventListener("hashchange", takeUpFragment)
        return () => window.removeEventListener("hashchange", takeUpFragment)
    }, [takeUpFragment])
    useEffect(() => { takeUpFragment() }, [location.hash, takeUpFragment])

    // After something the visitor did, the change of step moves focus to what is new, so a keyboard or screen-reader
    // user is not left on the page body: the refusal, the paragraph naming the account, or the paste field after
    // asking to paste another link. The check made on arrival is not such an action: the page is left as it loaded.
    useEffect(() => {
        if (lastStep.current === phase.step) return
        lastStep.current = phase.step
        if (!moveFocus.current) return
        if (phase.step === "paste") pasteRef.current?.focus()
        else if (phase.step === "refused") refusalRef.current?.focus()
        else if (phase.step === "ready") readyRef.current?.focus()
        else return
        moveFocus.current = false
    }, [phase.step])

    const refusedCode = phase.step === "refused" ? phase.code : undefined
    useEffect(() => {
        if (refusedCode !== "invite_invalid") return
        let cancelled = false
        fetchAccountRegistration()
            .then((value) => { if (!cancelled) setRegistration(value) })
            .catch(() => { /* unknown: the request page says itself whether requests are open */ })
        return () => { cancelled = true }
    }, [refusedCode])

    useEffect(() => {
        if (token === null) return
        let cancelled = false
        inspectInvite(token)
            .then((invite) => { if (!cancelled) setPhase({ step: "ready", invite }) })
            .catch((caught) => {
                if (cancelled) return
                const refusal = describeRefusal(caught, true)
                setPhase({ step: "refused", message: refusal.message, code: refusal.code, retryable: !refusal.terminal })
            })
        return () => { cancelled = true }
    }, [token, attempt])

    function handlePaste(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        const parsed = parseInviteInput(pasted)
        if (parsed === null) return
        moveFocus.current = true
        setPhase({ step: "checking" })
        setToken(parsed)
        setPasted("")
    }

    function pasteAnother() {
        moveFocus.current = true
        setToken(null)
        setPhase({ step: "paste" })
    }

    async function handleRedeem(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        if (token === null || submitting) return
        setFormError(null)
        setPasswordError(undefined)
        moveFocus.current = true
        setSubmitting(true)
        try {
            await redeemInvite(token, password)
            setToken(null)
            navigate("/account", { replace: true })
        } catch (caught) {
            if (caught instanceof FieldRefusalError && caught.status === 422 && caught.fields.password) {
                setPasswordError(caught.fields.password)
                focusInvalid()
            } else {
                const refusal = describeRefusal(caught)
                if (refusal.terminal) setPhase({ step: "refused", message: refusal.message, code: refusal.code, retryable: false })
                else setFormError(refusal.message)
            }
        } finally {
            setSubmitting(false)
        }
    }

    const breadcrumb = (
        <nav className="record-breadcrumbs" aria-label="Breadcrumb">
            <Link to="/">TCKDB</Link>
            <span aria-hidden="true">/</span>
            <span aria-current="page">Set your password</span>
        </nav>
    )

    return (
        <section className="auth-page">
            {breadcrumb}
            <h1>Set your password</h1>

            {phase.step === "paste" && (
                <>
                    <p className="auth-page-intro">Paste the invite link a maintainer sent you.</p>
                    <form className="auth-form" onSubmit={handlePaste}>
                        <div className="auth-field">
                            <label htmlFor="invite-paste">Invite link or token</label>
                            <input
                                id="invite-paste" ref={pasteRef} value={pasted} autoComplete="off" spellCheck={false} required
                                onChange={(event) => setPasted(event.target.value)}
                            />
                        </div>
                        <button type="submit" className="auth-submit">Continue</button>
                    </form>
                </>
            )}

            {phase.step === "checking" && <p className="auth-page-intro" role="status">Checking the link&hellip;</p>}

            {phase.step === "refused" && (
                <>
                    <p ref={refusalRef} tabIndex={-1} className="auth-error" role="alert">{phase.message}</p>
                    <div className="auth-actions auth-followup">
                        {/* The password is set, so the way in is the sign-in page. */}
                        {(phase.code === "account_has_credential" || phase.code === "invite_already_used") && (
                            <Link className="auth-link" to="/login">Sign in with your password</Link>
                        )}
                        {phase.retryable && token !== null && (
                            <button
                                type="button" className="auth-submit"
                                onClick={() => { moveFocus.current = true; setPhase({ step: "checking" }); setAttempt((n) => n + 1) }}
                            >
                                Try again
                            </button>
                        )}
                        {/* Only a link nobody issued is a reason to ask for an account; an expired or used one belongs to an account that exists. */}
                        {phase.code === "invite_invalid" && (registration === null || registration === "by_request") && (
                            <Link className="auth-link" to="/request-account">Request an account</Link>
                        )}
                        {!phase.retryable && phase.code !== "account_has_credential" && (
                            <button type="button" className="auth-link-button" onClick={pasteAnother}>Paste a different link</button>
                        )}
                    </div>
                </>
            )}

            {phase.step === "ready" && (
                <>
                    <p ref={readyRef} tabIndex={-1} className="auth-page-intro">
                        This link sets the password for <strong>{phase.invite.username}</strong>.
                    </p>
                    <div className="auth-facts">
                        {phase.invite.full_name && (
                            <p className="auth-field-hint">Name as the requester typed it: <span>{phase.invite.full_name}</span></p>
                        )}
                        <p className="auth-field-hint">Expires {isoDate(phase.invite.expires_at)}.</p>
                    </div>
                    {state.status === "signed-in" && state.user.username !== phase.invite.username && (
                        <p className="auth-notice">
                            {`You are signed in as ${state.user.username}. Setting this password signs you out of ${state.user.username} and signs you in as ${phase.invite.username}.`}
                        </p>
                    )}
                    <form ref={formRef} className="auth-form" onSubmit={handleRedeem} noValidate>
                        {formError && <p className="auth-error" role="alert">{formError}</p>}
                        <div className="auth-field">
                            <label htmlFor="invite-password">New password</label>
                            <input
                                id="invite-password" type="password" autoComplete="new-password" required minLength={8}
                                value={password}
                                aria-invalid={passwordError ? true : undefined}
                                aria-describedby={["invite-password-hint", passwordError ? "invite-password-error" : null].filter(Boolean).join(" ")}
                                onChange={(event) => setPassword(event.target.value)}
                            />
                            <p id="invite-password-hint" className="auth-field-hint">At least 8 characters.</p>
                            <FieldError id="invite-password-error" message={passwordError} />
                        </div>
                        <button type="submit" className="auth-submit" aria-busy={submitting} aria-disabled={submitting || undefined}>
                            Set password and sign in
                        </button>
                    </form>
                </>
            )}
        </section>
    )
}
