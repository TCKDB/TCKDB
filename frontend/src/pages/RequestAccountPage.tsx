import { useCallback, useEffect, useRef, useState } from "react"
import type { FormEvent } from "react"
import { Link } from "react-router-dom"
import "../auth.css"
import { listPublicGroups, submitAccountRequest } from "../api/accountRequestsApi"
import { AuthApiError } from "../api/authApi"
import { FieldRefusalError, FORM_LEVEL, refusalMessage, retryAdvice } from "../api/fieldRefusal"
import { fetchAccountRegistration } from "../api/metaApi"
import { FieldError } from "../components/FieldError"
import { useDocumentTitle } from "../hooks/useDocumentTitle"
import { useFocusInvalid } from "../hooks/useFocusInvalid"
import type { AccountRegistration, AccountRequestBody, PublicGroup } from "../types/accountRequests"

type GroupMode = "pick" | "propose"
type Fields = "requested_username" | "full_name" | "email" | "orcid" | "affiliation" | "message"

/** Refused fields that have a control of their own on the form. */
const OWN_FIELDS = new Set(["requested_username", "full_name", "email", "orcid", "affiliation", "message", "proposed_group_name"])
/** Refusals about the group choice or about the request as a whole land on the group, which is what a body-level rule is about. */
const GROUP_FIELDS = new Set(["group_ref", FORM_LEVEL])

/** The sentence for a refusal that concerns the request as a whole rather than one field. */
function formMessage(error: unknown): string {
    if (error instanceof AuthApiError) {
        if (error.status === 429) {
            const wait = retryAdvice(error)
            return wait ? `Too many requests from this address. Try again in about ${wait}.` : "Too many requests from this address. Try again later."
        }
        return error.message
    }
    return "Could not reach the archive. Try again."
}

/**
 * `/request-account`: ask a maintainer for an account.
 *
 * The archive answers 202 for every well-formed request, whether or not the username, address or ORCID iD is
 * already in use, so this form cannot be used to look anyone up. It therefore learns which field was wrong only
 * from a 422 (the `loc` of each entry) or from a refused group, and shows exactly that.
 *
 * ORCID is the requester's claim: the form says so and nothing here checks it.
 */
export default function RequestAccountPage() {
    useDocumentTitle("Request an account")
    const [registration, setRegistration] = useState<AccountRegistration | "unknown" | null>(null)
    const [groups, setGroups] = useState<PublicGroup[] | null>(null)
    const [groupsFailed, setGroupsFailed] = useState(false)
    const [values, setValues] = useState({
        requested_username: "", full_name: "", email: "", orcid: "", affiliation: "", message: "", website: "",
    })
    const [mode, setMode] = useState<GroupMode>("pick")
    const [groupRef, setGroupRef] = useState("")
    const [proposed, setProposed] = useState("")
    const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
    const [groupError, setGroupError] = useState<string | null>(null)
    const [formError, setFormError] = useState<string | null>(null)
    const [submitting, setSubmitting] = useState(false)
    const [received, setReceived] = useState(false)
    const formRef = useRef<HTMLFormElement>(null)
    const receivedRef = useRef<HTMLHeadingElement>(null)
    const focusInvalid = useFocusInvalid(formRef)

    const loadGroups = useCallback(async () => {
        try {
            const list = await listPublicGroups()
            setGroups(list)
            setGroupsFailed(false)
            // A group chosen earlier may be gone; do not keep sending a ref the list no longer holds.
            setGroupRef((current) => (list.some((g) => g.group_ref === current) ? current : ""))
            if (list.length === 0) setMode("propose")
        } catch {
            setGroups([])
            setGroupsFailed(true)
            setMode("propose")
        }
    }, [])

    // The form is replaced by the confirmation; focus follows it, so a keyboard user does not restart at the top.
    useEffect(() => { if (received) receivedRef.current?.focus() }, [received])

    useEffect(() => {
        let cancelled = false
        fetchAccountRegistration()
            .then((value) => { if (!cancelled) setRegistration(value) })
            // The metadata not being readable says nothing about whether requests are open; the archive refuses
            // a closed form itself, and that refusal is shown.
            .catch(() => { if (!cancelled) setRegistration("unknown") })
        return () => { cancelled = true }
    }, [])

    useEffect(() => {
        if (registration === "by_request" || registration === "unknown") void loadGroups()
    }, [registration, loadGroups])

    function set(field: keyof typeof values, value: string) {
        setValues((previous) => ({ ...previous, [field]: value }))
    }

    async function handleSubmit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        if (submitting) return
        setFormError(null)
        setFieldErrors({})
        setGroupError(null)

        const choice = mode === "pick" ? groupRef : proposed.trim()
        if (choice === "") {
            setGroupError("Choose a group from the list, or propose a new one.")
            focusInvalid()
            return
        }
        const body: AccountRequestBody = {
            requested_username: values.requested_username.trim(),
            full_name: values.full_name.trim(),
            email: values.email.trim(),
            ...(mode === "pick" ? { group_ref: groupRef } : { proposed_group_name: proposed.trim() }),
        }
        for (const field of ["orcid", "affiliation", "message", "website"] as const) {
            const text = values[field].trim()
            if (text !== "") body[field] = text
        }

        setSubmitting(true)
        try {
            await submitAccountRequest(body)
            setReceived(true)
        } catch (caught) {
            if (caught instanceof FieldRefusalError && caught.status === 422) {
                const own: Record<string, string> = {}
                let group: string | null = null
                let other: string | null = null
                for (const [field, message] of Object.entries(caught.fields)) {
                    if (OWN_FIELDS.has(field)) own[field] = message
                    else if (GROUP_FIELDS.has(field)) group = message
                    else other = message
                }
                setFieldErrors(own)
                setGroupError(group)
                if (other !== null || (Object.keys(own).length === 0 && group === null)) setFormError(other ?? caught.message)
            } else if (caught instanceof AuthApiError && caught.code === "group_not_found") {
                setGroupError(refusalMessage(caught))
                void loadGroups()
            } else {
                setFormError(formMessage(caught))
            }
            focusInvalid()
        } finally {
            setSubmitting(false)
        }
    }

    const breadcrumb = (
        <nav className="record-breadcrumbs" aria-label="Breadcrumb">
            <Link to="/">TCKDB</Link>
            <span aria-hidden="true">/</span>
            <span aria-current="page">Request an account</span>
        </nav>
    )

    if (registration === null) {
        return <section className="auth-page">{breadcrumb}<h1>Request an account</h1></section>
    }

    if (registration === "closed") {
        return (
            <section className="auth-page">
                {breadcrumb}
                <h1>Request an account</h1>
                <p className="auth-notice">
                    Account requests are closed here. <Link className="auth-link" to="/login">Sign in</Link> if you already have an account.
                </p>
            </section>
        )
    }

    if (registration === "open") {
        return (
            <section className="auth-page">
                {breadcrumb}
                <h1>Request an account</h1>
                <p className="auth-page-intro">
                    Accounts here are created directly, with no request to make.{" "}
                    <Link className="auth-link" to="/login">Create an account</Link> on the sign-in page.
                </p>
            </section>
        )
    }

    if (received) {
        return (
            <section className="auth-page">
                {breadcrumb}
                <h1>Request an account</h1>
                <div className="auth-notice" role="status">
                    <h2 ref={receivedRef} tabIndex={-1}>Request received</h2>
                    <p>
                        A maintainer will review it. If it is approved, a maintainer will send you an invite link
                        to set your password. TCKDB does not send email, so the link comes from the maintainer.
                    </p>
                    <p><Link className="auth-link" to="/">Back to the archive</Link></p>
                </div>
            </section>
        )
    }

    const groupDescribed = groupError ? "request-group-error" : undefined
    const selected = groups?.find((g) => g.group_ref === groupRef)

    const textField = (
        field: Fields,
        label: string,
        options: { hint?: string; type?: string; autoComplete?: string; required?: boolean; multiline?: boolean },
    ) => {
        const id = `request-${field.replace(/_/g, "-")}`
        const hintId = `${id}-hint`
        const errorId = `${id}-error`
        const error = fieldErrors[field]
        const describedBy = [options.hint ? hintId : null, error ? errorId : null].filter(Boolean).join(" ") || undefined
        const shared = {
            id,
            name: field,
            value: values[field],
            "aria-invalid": error ? true : undefined,
            "aria-describedby": describedBy,
            required: options.required,
            onChange: (event: { target: { value: string } }) => set(field, event.target.value),
        }
        return (
            <div className="auth-field">
                <label htmlFor={id}>{label}</label>
                {options.multiline
                    ? <textarea {...shared} rows={4} />
                    : <input {...shared} type={options.type ?? "text"} autoComplete={options.autoComplete} />}
                {options.hint && <p id={hintId} className="auth-field-hint">{options.hint}</p>}
                <FieldError id={errorId} message={error} />
            </div>
        )
    }

    return (
        <section className="auth-page">
            {breadcrumb}
            <h1>Request an account</h1>
            <p className="auth-page-intro">
                An account lets you upload and mint API keys. A maintainer reads each request. Public reads never need an account.
            </p>

            <form ref={formRef} className="auth-form" onSubmit={handleSubmit} noValidate>
                {formError && <p className="auth-error" role="alert">{formError}</p>}

                {textField("requested_username", "Username", {
                    hint: "3 to 40 characters: letters, digits, dot, underscore or hyphen.",
                    autoComplete: "username", required: true,
                })}
                {textField("full_name", "Full name", { autoComplete: "name", required: true })}
                {textField("email", "Email", {
                    type: "email", autoComplete: "email", required: true,
                    hint: "The address maintainers use to reach you. It is not shown to other users.",
                })}

                <fieldset
                    className="auth-fieldset"
                    role="radiogroup"
                    aria-invalid={groupError ? true : undefined}
                    aria-describedby={groupDescribed}
                >
                    <legend>Group</legend>
                    <label className="auth-choice">
                        <input
                            type="radio" name="group-mode" checked={mode === "pick"}
                            disabled={(groups?.length ?? 0) === 0}
                            onChange={() => setMode("pick")}
                        />
                        Choose a group from the list
                    </label>
                    <label className="auth-choice">
                        <input type="radio" name="group-mode" checked={mode === "propose"} onChange={() => setMode("propose")} />
                        Propose a new group
                    </label>
                    {groupsFailed && <p className="auth-field-hint">The list of groups could not be loaded. You can still propose one.</p>}

                    {mode === "pick" && groups !== null && groups.length > 0 && (
                        <div className="auth-field">
                            <label htmlFor="request-group-ref">Group from the list</label>
                            <select
                                id="request-group-ref"
                                value={groupRef}
                                aria-invalid={groupError ? true : undefined}
                                aria-describedby={[selected?.description ? "request-group-hint" : null, groupDescribed].filter(Boolean).join(" ") || undefined}
                                onChange={(event) => setGroupRef(event.target.value)}
                            >
                                <option value="">Choose a group</option>
                                {groups.map((group) => <option key={group.group_ref} value={group.group_ref}>{group.name}</option>)}
                            </select>
                            {selected?.description && <p id="request-group-hint" className="auth-field-hint">{selected.description}</p>}
                        </div>
                    )}
                    {mode === "propose" && (
                        <div className="auth-field">
                            <label htmlFor="request-proposed-group">Name of the new group</label>
                            <input
                                id="request-proposed-group"
                                name="proposed_group_name"
                                value={proposed}
                                aria-invalid={groupError || fieldErrors.proposed_group_name ? true : undefined}
                                aria-describedby={[fieldErrors.proposed_group_name ? "request-proposed-group-error" : null, groupDescribed].filter(Boolean).join(" ") || undefined}
                                onChange={(event) => setProposed(event.target.value)}
                            />
                            <p className="auth-field-hint">A maintainer decides whether to add it, or to put you in a group that exists.</p>
                            <FieldError id="request-proposed-group-error" message={fieldErrors.proposed_group_name} />
                        </div>
                    )}
                    <FieldError id="request-group-error" message={groupError ?? undefined} />
                </fieldset>

                {textField("orcid", "ORCID iD (optional, not verified)", {
                    hint: "Shown to maintainers as your claim. TCKDB does not check it.",
                })}
                {textField("affiliation", "Affiliation (optional)", {
                    hint: "Shown to maintainers. It does not choose your group.",
                    autoComplete: "organization",
                })}
                {textField("message", "Message to the maintainers (optional)", {
                    hint: "For example, what you intend to deposit.", multiline: true,
                })}

                {/* Off-screen and hidden from assistive technology: a person never meets it, a bot fills it. */}
                <div className="auth-honeypot" aria-hidden="true">
                    <label htmlFor="request-website">Website</label>
                    <input
                        id="request-website" name="website" tabIndex={-1} autoComplete="off"
                        value={values.website} onChange={(event) => set("website", event.target.value)}
                    />
                </div>

                <div className="auth-actions">
                    <button type="submit" className="auth-submit" aria-busy={submitting} aria-disabled={submitting || undefined}>
                        Request an account
                    </button>
                    <Link className="auth-link" to="/login">Already have an account? Sign in</Link>
                </div>
            </form>
        </section>
    )
}
