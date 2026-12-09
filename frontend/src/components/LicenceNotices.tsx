import { useCallback, useContext, useMemo, useState, type ReactNode } from "react"
import { noticesOfPage } from "../api/licenseSchema"
import { noticeAnchorId, noticeParagraphs, noticeWords } from "../domain/licenceWords"
import { Disclosure } from "./Disclosure"
import { NoticesContext, RegisterContext, useRegisterLicenceNotices, type RegisterLicenceNotices } from "./licenceNoticesContext"
import "../licence.css"

/**
 * Holds the licence notices every section on a page asks for, so each notice is shown once per page however many
 * records point at it. Sections register what their response sent; `LicenceNoticeList` shows the union.
 */
export function LicenceNoticesProvider({ children }: { children: ReactNode }) {
    const [held, setHeld] = useState<Record<string, { text: string; count: number }>>({})
    const register = useCallback<RegisterLicenceNotices>((notices) => {
        const entries = Object.entries(notices)
        setHeld((current) => {
            const next = { ...current }
            for (const [key, text] of entries) next[key] = { text: current[key]?.text ?? text, count: (current[key]?.count ?? 0) + 1 }
            return next
        })
        return () => setHeld((current) => {
            const next = { ...current }
            for (const [key] of entries) {
                const count = (next[key]?.count ?? 1) - 1
                if (count <= 0) delete next[key]
                else next[key] = { ...next[key], count }
            }
            return next
        })
    }, [])
    const notices = useMemo(() => Object.fromEntries(Object.entries(held).map(([key, value]) => [key, value.text])), [held])
    return (
        <RegisterContext.Provider value={register}>
            <NoticesContext.Provider value={notices}>{children}</NoticesContext.Provider>
        </RegisterContext.Provider>
    )
}

/** Registers the notices a response (or page of one) carries; renders nothing. */
export function LicenceNoticesFor({ response }: { response: unknown }) {
    useRegisterLicenceNotices(noticesOfPage(response))
    return null
}

/** One collapsed disclosure per notice the page's sections registered, with the notice text as plain paragraphs. */
export function LicenceNoticeList() {
    const notices = useContext(NoticesContext)
    const keys = Object.keys(notices).sort()
    if (keys.length === 0) return null
    return (
        <div className="licence-notices">
            {keys.map((key) => (
                <Disclosure key={key} id={noticeAnchorId(key)} summary={noticeWords(key).title}>
                    {noticeParagraphs(notices[key]).map((paragraph, index) => <p key={index} className="t-body licence-notice-text">{paragraph}</p>)}
                </Disclosure>
            ))}
        </div>
    )
}
