import { useRef, useState } from "react"
import type { FormEvent } from "react"
import { approveAccountRequest } from "../api/adminAccountsApi"
import { AuthApiError } from "../api/authApi"
import { FieldRefusalError, refusalMessage } from "../api/fieldRefusal"
import { useFocusInvalid } from "../hooks/useFocusInvalid"
import { FieldError } from "./FieldError"
import type { AdminAccountRequest, AdminGroup, ApproveBody, ApproveResponse, GroupAction } from "../types/accountRequests"

type ProposalAction = Exclude<GroupAction, "use_requested">

type Errors = { username?: string; accepted?: string; group?: string; groupAction?: string; form?: string }

/** The sentence and the control a refusal belongs to. A refusal with no control of its own is a form-level message. */
function placeRefusal(error: unknown, action: GroupAction | null): { errors: Errors; stale: boolean } {
    if (!(error instanceof AuthApiError)) return { errors: { form: "Could not reach the archive. Try again." }, stale: false }
    const message = refusalMessage(error)
    const fields = error instanceof FieldRefusalError ? error.fields : {}
    switch (error.code) {
        case "username_taken":
            return { errors: { username: message }, stale: false }
        case "group_name_taken":
            return { errors: { accepted: message }, stale: false }
        case "group_not_active":
        case "group_not_found":
            return { errors: action === "merge_proposed" ? { group: message } : { groupAction: message }, stale: false }
        case "account_request_group_action_invalid":
        case "account_request_group_required":
            return { errors: { groupAction: message }, stale: false }
        case "account_request_not_pending":
        case "account_request_not_found":
            return { errors: { form: message }, stale: true }
    }
    if (error.status === 422) {
        if (fields.username) return { errors: { username: fields.username }, stale: false }
        if (fields.accepted_name) return { errors: { accepted: fields.accepted_name }, stale: false }
        if (fields.group_ref) return { errors: { group: fields.group_ref }, stale: false }
    }
    return { errors: { form: message }, stale: false }
}

const PROPOSAL_CHOICES: { value: ProposalAction; label: string }[] = [
    { value: "accept_proposed", label: "Accept the proposal as a new group" },
    { value: "merge_proposed", label: "Merge into an existing group" },
    { value: "decline_proposed", label: "Decline the proposal" },
]

/**
 * The approval form for one pending request.
 *
 * What it sends depends on what the request carried: a request that named a group is approved with
 * `use_requested`; one that proposed a group needs the maintainer to answer the proposal (accept it, merge it
 * into a group that exists, or decline it). The archive checks every combination again, and each refusal is shown
 * on the control it concerns.
 */
export function ApproveRequestForm({ request, activeGroups, onApproved, onStale }: {
    request: AdminAccountRequest
    activeGroups: AdminGroup[]
    onApproved: (response: ApproveResponse) => void
    /** The request is no longer pending or no longer exists: the page says `message` and reads the queue again. */
    onStale: (message: string) => void
}) {
    const proposes = request.requested_group === null && request.proposed_group_name !== null
    const [username, setUsername] = useState("")
    const [choice, setChoice] = useState<ProposalAction | null>(null)
    const [acceptedName, setAcceptedName] = useState("")
    const [mergeInto, setMergeInto] = useState("")
    const [extras, setExtras] = useState<string[]>([])
    const [errors, setErrors] = useState<Errors>({})
    const [submitting, setSubmitting] = useState(false)

    const id = `approve-${request.request_ref}`
    const action: GroupAction | null = proposes ? choice : "use_requested"
    const formRef = useRef<HTMLFormElement>(null)
    const focusInvalid = useFocusInvalid(formRef)
    const extraChoices = activeGroups.filter((g) => g.group_ref !== request.requested_group?.group_ref)

    async function handleSubmit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        if (submitting) return
        // Say what is missing rather than leaving the button dead.
        if (action === null) {
            setErrors({ groupAction: "Choose how to answer the proposed group." })
            focusInvalid()
            return
        }
        if (action === "merge_proposed" && mergeInto === "") {
            setErrors({ group: "Choose a group to merge into." })
            focusInvalid()
            return
        }
        const body: ApproveBody = { group_action: action }
        if (username.trim() !== "") body.username = username.trim()
        if (action === "accept_proposed" && acceptedName.trim() !== "") body.accepted_name = acceptedName.trim()
        if (action === "merge_proposed") body.group_ref = mergeInto
        if (extras.length > 0) body.extra_group_refs = extras
        setErrors({})
        setSubmitting(true)
        try {
            onApproved(await approveAccountRequest(request.request_ref, body))
        } catch (caught) {
            const placed = placeRefusal(caught, action)
            if (placed.stale) {
                // This form goes with the request, so the sentence is said by the page, not here.
                onStale(placed.errors.form ?? "")
            } else {
                setErrors(placed.errors)
                focusInvalid()
            }
        } finally {
            setSubmitting(false)
        }
    }

    return (
        <form ref={formRef} className="auth-form queue-form" aria-label={`Approve request ${request.request_ref}`} onSubmit={handleSubmit} noValidate>
            {errors.form && <p className="auth-error" role="alert">{errors.form}</p>}

            <div className="auth-field">
                <label htmlFor={`${id}-username`}>Username (optional)</label>
                <input
                    id={`${id}-username`} value={username} autoComplete="off"
                    aria-invalid={errors.username ? true : undefined}
                    aria-describedby={[`${id}-username-hint`, errors.username ? `${id}-username-error` : null].filter(Boolean).join(" ")}
                    onChange={(event) => setUsername(event.target.value)}
                />
                <p id={`${id}-username-hint`} className="auth-field-hint">Leave blank to use the username the requester asked for.</p>
                <FieldError id={`${id}-username-error`} message={errors.username} />
            </div>

            {!proposes && (
                <div>
                    <p className="auth-field-hint">
                        The account joins the group the requester chose from the list: {request.requested_group?.name}.
                    </p>
                    {/* No control here can carry the invalid mark, so the refusal is announced where it appears. */}
                    {errors.groupAction && (
                        <p id={`${id}-group-action-error`} className="auth-error" role="alert">{errors.groupAction}</p>
                    )}
                </div>
            )}

            {proposes && (
                <fieldset
                    className="auth-fieldset" role="radiogroup"
                    aria-invalid={errors.groupAction ? true : undefined}
                    aria-describedby={errors.groupAction ? `${id}-group-action-error` : undefined}
                >
                    <legend>Answer to the proposed group</legend>
                    {PROPOSAL_CHOICES.map((option) => (
                        <label key={option.value} className="auth-choice">
                            <input
                                type="radio" name={`${id}-choice`} checked={choice === option.value}
                                onChange={() => { setChoice(option.value); setErrors({}) }}
                            />
                            {option.label}
                        </label>
                    ))}
                    {choice === "accept_proposed" && (
                        <div className="auth-field">
                            <label htmlFor={`${id}-accepted`}>Name for the new group (optional)</label>
                            <input
                                id={`${id}-accepted`} value={acceptedName}
                                aria-invalid={errors.accepted ? true : undefined}
                                aria-describedby={[`${id}-accepted-hint`, errors.accepted ? `${id}-accepted-error` : null].filter(Boolean).join(" ")}
                                onChange={(event) => setAcceptedName(event.target.value)}
                            />
                            <p id={`${id}-accepted-hint`} className="auth-field-hint">Leave blank to use the name as the requester typed it.</p>
                            <FieldError id={`${id}-accepted-error`} message={errors.accepted} />
                        </div>
                    )}
                    {choice === "merge_proposed" && (
                        <div className="auth-field">
                            <label htmlFor={`${id}-merge`}>Merge into</label>
                            <select
                                id={`${id}-merge`} value={mergeInto}
                                aria-invalid={errors.group ? true : undefined}
                                aria-describedby={errors.group ? `${id}-merge-error` : undefined}
                                onChange={(event) => { setMergeInto(event.target.value); setErrors((previous) => ({ ...previous, group: undefined })) }}
                            >
                                <option value="">Choose a group</option>
                                {activeGroups.map((g) => <option key={g.group_ref} value={g.group_ref}>{g.name}</option>)}
                            </select>
                            <FieldError id={`${id}-merge-error`} message={errors.group} />
                        </div>
                    )}
                    <FieldError id={`${id}-group-action-error`} message={errors.groupAction} />
                </fieldset>
            )}

            {extraChoices.length > 0 && (
                <fieldset className="auth-fieldset">
                    <legend>Also add the account to these groups (optional)</legend>
                    {extraChoices.map((g) => (
                        <label key={g.group_ref} className="auth-choice">
                            <input
                                type="checkbox" checked={extras.includes(g.group_ref)}
                                onChange={(event) => setExtras((previous) =>
                                    event.target.checked ? [...previous, g.group_ref] : previous.filter((ref) => ref !== g.group_ref))}
                            />
                            {g.name}
                        </label>
                    ))}
                </fieldset>
            )}

            <button type="submit" className="auth-submit" aria-busy={submitting} aria-disabled={submitting || undefined}>
                Approve and create account
            </button>
        </form>
    )
}
