/** The message under a form control a refusal named. The control points at it with `aria-describedby`. */
export function FieldError({ id, message }: { id: string; message: string | undefined }) {
    if (!message) return null
    return <p id={id} className="auth-error">{message}</p>
}
