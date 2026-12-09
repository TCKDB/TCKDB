import type { MouseEvent } from "react"
import type { RecordLicense } from "../api/licenseSchema"
import { licenceWords, noticeAnchorId, noticeWords } from "../domain/licenceWords"
import "../licence.css"

/** Opens the page's notice for the flag that was clicked and moves focus to it. */
function openNotice(event: MouseEvent<HTMLAnchorElement>, key: string) {
    const details = document.getElementById(noticeAnchorId(key))
    if (!(details instanceof HTMLDetailsElement)) return
    event.preventDefault()
    details.open = true
    details.querySelector("summary")?.focus()
    details.scrollIntoView?.({ block: "nearest" })
}

/**
 * The licence a record is shared under, from the fixed words only, and a flag linking to the page's notice when the
 * licence needs one. A record with no licence block, or an identifier with no words, shows nothing.
 */
export function LicenceLabel({ license }: { license: RecordLicense | null | undefined }) {
    const words = license ? licenceWords(license.identifier) : null
    if (!license || !words) return null
    const key = license.notice_key
    return (
        <span className="licence-label">
            <a href={words.href} rel="license noreferrer">{words.label}</a>
            {key && <> &middot; <a className="licence-label-notice" href={`#${noticeAnchorId(key)}`} onClick={(event) => openNotice(event, key)}>{noticeWords(key).flag}</a></>}
        </span>
    )
}
