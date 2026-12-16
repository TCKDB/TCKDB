import { inviteLinkFor } from "../domain/inviteLink"
import { CopyButton } from "./RefsDisclosure"

/**
 * An invite link, shown once.
 *
 * The token comes from the archive's answer and lives only in the state of the page that holds this: it is not
 * stored, not logged and not part of any query key. Hiding the link, leaving the tab or the page, or reloading
 * discards it, and the archive cannot show it again; a lost link is replaced with a new one.
 */
export function InviteReveal({ username, token, expiresAt, onDismiss }: {
    username: string
    token: string
    expiresAt: string
    onDismiss: () => void
}) {
    const link = inviteLinkFor(token)
    return (
        <section className="api-key-reveal" aria-label={`Invite link for ${username}`}>
            <p>
                Invite link for <strong>{username}</strong>. It expires {expiresAt.slice(0, 10)}.
            </p>
            <div className="api-key-reveal-value">
                <code>{link}</code>
                <CopyButton value={link} label="invite link" srLabel="to the clipboard" />
            </div>
            <p>
                This link is shown once. It is the only way for this person to set a password. Send it to them
                yourself: TCKDB does not send email. Do not open it yourself, because setting a password uses the
                link up and signs you in as them. If it is lost, issue a new link from the Approved tab; the old
                one stops working.
            </p>
            <button type="button" className="api-key-revoke" onClick={onDismiss}>Hide this link</button>
        </section>
    )
}
