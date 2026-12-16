import { AuthApiError, throwForFailedResponse } from "./authApi"

/** The key a refusal about the request as a whole (a `loc` of just `["body"]`) is filed under. */
export const FORM_LEVEL = "_form"

/**
 * A refusal that also says which field it concerns.
 *
 * `fields` holds one message per rejected field, taken from the `loc` of each entry in a 422 list. The
 * shared `throwForFailedResponse` flattens that list into one string for pages that only need a sentence;
 * the account forms need the field, so this reads the same body a second time and keeps the structure.
 */
export class FieldRefusalError extends AuthApiError {
    readonly fields: Record<string, string>

    constructor(source: AuthApiError, fields: Record<string, string>) {
        super(source.status, source.message, source.code, source.context)
        this.name = "FieldRefusalError"
        this.fields = fields
    }
}

/** pydantic prefixes a `ValueError`'s text with this; the sentence after it is the one meant for the reader. */
const VALUE_ERROR_PREFIX = "Value error, "

function fieldsFrom(body: unknown): Record<string, string> {
    const fields: Record<string, string> = {}
    if (!body || typeof body !== "object" || !("detail" in body) || !Array.isArray(body.detail)) return fields
    for (const entry of body.detail) {
        if (!entry || typeof entry !== "object" || !("msg" in entry) || typeof entry.msg !== "string") continue
        const loc = "loc" in entry && Array.isArray(entry.loc) ? entry.loc : []
        const named = loc.filter((segment: unknown): segment is string =>
            typeof segment === "string" && segment !== "body" && segment !== "query")
        const key = named.length > 0 ? named[named.length - 1] : FORM_LEVEL
        if (key in fields) continue
        fields[key] = entry.msg.startsWith(VALUE_ERROR_PREFIX) ? entry.msg.slice(VALUE_ERROR_PREFIX.length) : entry.msg
    }
    return fields
}

/** Reads a failed response into a `FieldRefusalError`; never throws for a body it cannot read. */
export async function readRefusal(response: Response): Promise<FieldRefusalError> {
    let fields: Record<string, string> = {}
    try {
        fields = fieldsFrom(await response.clone().json())
    } catch {
        // Not JSON: no field to name.
    }
    try {
        await throwForFailedResponse(response)
    } catch (caught) {
        if (caught instanceof AuthApiError) return new FieldRefusalError(caught, fields)
        throw caught
    }
    // `throwForFailedResponse` always throws; this keeps the type honest.
    return new FieldRefusalError(new AuthApiError(response.status, response.statusText), fields)
}

/** "about 30 minutes" from a refusal's `retry_after_seconds`, or null when the answer carried none. */
export function retryAdvice(error: AuthApiError): string | null {
    const seconds = error.context?.retry_after_seconds
    if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds <= 0) return null
    const minutes = Math.max(1, Math.ceil(seconds / 60))
    return `${minutes} ${minutes === 1 ? "minute" : "minutes"}`
}

/**
 * Words TCKDB uses for refusals whose own sentence quotes the ref that was asked for, e.g.
 * `group not found (group_ref='...')`. The page says the same thing without echoing the ref.
 */
const OWN_WORDS: Record<string, string> = {
    group_not_found: "That group is not on the list any more.",
    account_request_not_found: "That request no longer exists.",
}

/** The sentence to show for a refusal: the archive's own, except where it would repeat a ref back. */
export function refusalMessage(error: AuthApiError): string {
    return (error.code !== undefined ? OWN_WORDS[error.code] : undefined) ?? error.message
}
