/**
 * Invite links carry their token in the URL fragment, never in the path or query.
 *
 * A fragment is not sent to any server and not put in a `Referer` header, which is why the link is built this
 * way: the backend takes the token in a request body "so it never sits in a URL", and a link that put it in the
 * path would undo that. The page reads the fragment once and removes it from the address bar and the history
 * entry. The token is never written to storage or logged.
 */

const INVITE_PATH = "/invite"

export function inviteLinkFor(token: string): string {
    return `${window.location.origin}${INVITE_PATH}#${encodeURIComponent(token)}`
}

/** The token in a pasted link (the part after `#`) or a pasted bare token; null when there is none. */
export function parseInviteInput(text: string): string | null {
    const trimmed = text.trim()
    if (trimmed === "") return null
    const hashAt = trimmed.lastIndexOf("#")
    const raw = hashAt >= 0 ? trimmed.slice(hashAt + 1) : trimmed
    if (raw === "") return null
    try {
        return decodeURIComponent(raw)
    } catch {
        return raw
    }
}

/** The token in the address bar's fragment, without touching the address. */
export function readInviteTokenFromLocation(): string | null {
    return parseInviteInput(window.location.hash)
}

/** Drops the fragment from the address bar and from the current history entry. */
export function stripInviteFragment(): void {
    if (window.location.hash === "") return
    window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search)
}
