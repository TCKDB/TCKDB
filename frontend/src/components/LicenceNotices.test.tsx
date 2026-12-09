import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { useState } from "react"
import { afterEach, describe, expect, it } from "vitest"
import { LicenceLabel } from "./LicenceLabel"
import { LicenceNoticeList, LicenceNoticesProvider } from "./LicenceNotices"
import { useRegisterLicenceNotices } from "./licenceNoticesContext"

afterEach(cleanup)

const KEY = "orca-eula-2025-06"
const TEXT = "This record contains data from the ORCA quantum chemistry program.\n\nCommercial use needs a separate licence."
const NC = { identifier: "CC-BY-NC-4.0", notice_key: KEY, derived_from_programs: ["ORCA"] }

function Section({ notices, count = 1 }: { notices: Record<string, string> | null; count?: number }) {
    useRegisterLicenceNotices(notices)
    return <>{Array.from({ length: count }, (_unused, i) => <p key={i}><LicenceLabel license={NC} /></p>)}</>
}

function Page({ children }: { children: React.ReactNode }) {
    return <LicenceNoticesProvider>{children}<LicenceNoticeList /></LicenceNoticesProvider>
}

describe("licence notices", () => {
    it("shows the notice once however many ORCA records there are", () => {
        render(<Page><Section notices={{ [KEY]: TEXT }} count={3} /></Page>)
        expect(screen.getAllByText(/ORCA quantum chemistry program/)).toHaveLength(1)
        expect(screen.getAllByRole("link", { name: "Contains ORCA data" })).toHaveLength(3)
    })

    it("shows it once when two sections register the same notice", () => {
        render(<Page><Section notices={{ [KEY]: TEXT }} /><Section notices={{ [KEY]: TEXT }} /></Page>)
        expect(screen.getAllByText(/ORCA quantum chemistry program/)).toHaveLength(1)
    })

    it("renders the text as two paragraphs", () => {
        render(<Page><Section notices={{ [KEY]: TEXT }} /></Page>)
        const first = screen.getByText("This record contains data from the ORCA quantum chemistry program.")
        expect(first.tagName).toBe("P")
        expect(screen.getByText("Commercial use needs a separate licence.").tagName).toBe("P")
    })

    it("renders the text as text, never as markup", () => {
        render(<Page><Section notices={{ [KEY]: "Use <b>bold</b> terms." }} /></Page>)
        expect(document.querySelector("b")).toBeNull()
        expect(screen.getByText("Use <b>bold</b> terms.")).toBeInTheDocument()
    })

    it("has no notice when there are no notices", () => {
        render(<Page><Section notices={null} /></Page>)
        expect(screen.queryByText("ORCA notice")).toBeNull()
    })

    it("starts collapsed, and the label opens it", () => {
        render(<Page><Section notices={{ [KEY]: TEXT }} /></Page>)
        const details = screen.getByText("ORCA notice", { selector: "summary" }).closest("details") as HTMLDetailsElement
        expect(details.open).toBe(false)
        expect(details.id).toBe(`licence-notice-${KEY}`)
        fireEvent.click(screen.getByRole("link", { name: "Contains ORCA data" }))
        expect(details.open).toBe(true)
    })

    it("drops the notice when the only section that registered it unmounts", () => {
        function Toggle() {
            const [on, setOn] = useState(true)
            return <><button onClick={() => setOn(false)}>remove</button>{on && <Section notices={{ [KEY]: TEXT }} />}</>
        }
        render(<Page><Toggle /></Page>)
        expect(screen.getByText("ORCA notice", { selector: "summary" })).toBeInTheDocument()
        fireEvent.click(screen.getByText("remove"))
        expect(screen.queryByText("ORCA notice")).toBeNull()
    })

    it("is a no-op outside a provider", () => {
        render(<Section notices={{ [KEY]: TEXT }} />)
        expect(screen.queryByText(/ORCA quantum chemistry program/)).toBeNull()
    })
})
