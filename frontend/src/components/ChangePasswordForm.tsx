import { useEffect, useRef, useState } from "react"
import type { FormEvent } from "react"
import { AuthApiError } from "../api/authApi"
import { FieldRefusalError, retryAdvice } from "../api/fieldRefusal"
import { changePassword } from "../api/passwordApi"
import { useFocusInvalid } from "../hooks/useFocusInvalid"
import { FieldError } from "./FieldError"

type Field = "current" | "next" | "repeat"
type Errors = Partial<Record<Field, string>>

const EMPTY: Record<Field, string> = { current: "", next: "", repeat: "" }

const LABELS: Record<Field, string> = {
    current: "Current password",
    next: "New password",
    repeat: "Repeat the new password",
}

function check(values: Record<Field, string>): Errors {
    const errors: Errors = {}
    if (values.current === "") errors.current = "Enter your current password."
    if (values.next.length < 8) errors.next = "Use at least 8 characters."
    else if (values.next !== values.repeat) errors.repeat = "The two new passwords differ."
    return errors
}

/** The password section of `/account`. `username` lets a password manager update the right entry. */
export function ChangePasswordForm({ username }: { username: string }) {
    const [values, setValues] = useState(EMPTY)
    const [errors, setErrors] = useState<Errors>({})
    const [formError, setFormError] = useState<string | null>(null)
    const [changed, setChanged] = useState(false)
    const [submitting, setSubmitting] = useState(false)
    const formRef = useRef<HTMLFormElement>(null)
    const formErrorRef = useRef<HTMLParagraphElement>(null)
    const focusInvalid = useFocusInvalid(formRef)

    useEffect(() => { if (formError !== null) formErrorRef.current?.focus() }, [formError])

    function refuse(next: Errors) {
        setErrors(next)
        focusInvalid()
    }

    async function handleSubmit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        if (submitting) return
        setChanged(false)
        setFormError(null)
        setErrors({})
        const found = check(values)
        if (Object.keys(found).length > 0) return refuse(found)
        setSubmitting(true)
        try {
            await changePassword(values.current, values.next)
            setValues(EMPTY)
            setChanged(true)
        } catch (caught) {
            if (!(caught instanceof AuthApiError)) setFormError("Could not reach the archive. Try again.")
            else if (caught.code === "current_password_incorrect") refuse({ current: caught.message })
            else if (caught instanceof FieldRefusalError && caught.status === 422 && caught.fields.new_password) {
                refuse({ next: caught.fields.new_password })
            } else if (caught.status === 429) {
                setFormError(`Too many attempts. Try again in about ${retryAdvice(caught) ?? "a minute"}.`)
            } else if (caught.status === 401) setFormError("Your session has ended. Sign in again to change your password.")
            else setFormError(caught.message)
        } finally {
            setSubmitting(false)
        }
    }

    function field(name: Field, hint?: string) {
        const id = `password-${name}`
        const describedBy = [hint ? `${id}-hint` : null, errors[name] ? `${id}-error` : null].filter(Boolean).join(" ")
        return (
            <div className="auth-field">
                <label htmlFor={id}>{LABELS[name]}</label>
                <input
                    id={id} type="password" required value={values[name]}
                    autoComplete={name === "current" ? "current-password" : "new-password"}
                    aria-invalid={errors[name] ? true : undefined}
                    aria-describedby={describedBy || undefined}
                    onChange={(event) => setValues((previous) => ({ ...previous, [name]: event.target.value }))}
                />
                {hint && <p id={`${id}-hint`} className="auth-field-hint">{hint}</p>}
                <FieldError id={`${id}-error`} message={errors[name]} />
            </div>
        )
    }

    return (
        <form ref={formRef} className="auth-form password-change" aria-label="Change password" onSubmit={handleSubmit} noValidate>
            {formError && <p ref={formErrorRef} tabIndex={-1} className="auth-error" role="alert">{formError}</p>}
            <input type="text" name="username" autoComplete="username" value={username} readOnly hidden />
            {field("current")}
            {field("next", "At least 8 characters.")}
            {field("repeat")}
            <button type="submit" className="auth-submit" aria-busy={submitting} aria-disabled={submitting || undefined}>
                Change password
            </button>
            <p role="status" className="auth-field-hint">
                {changed ? "Password changed. Every other browser signed in to this account has been signed out." : ""}
            </p>
        </form>
    )
}
