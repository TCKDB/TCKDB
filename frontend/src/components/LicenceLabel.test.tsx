import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import { LicenceLabel } from "./LicenceLabel"

afterEach(cleanup)

const BY = { identifier: "CC-BY-4.0", notice_key: null, derived_from_programs: [] }
const NC = { identifier: "CC-BY-NC-4.0", notice_key: "orca-eula-2025-06", derived_from_programs: ["ORCA"] }

describe("LicenceLabel", () => {
    it("reads CC BY 4.0 and links to the licence page", () => {
        render(<LicenceLabel license={BY} />)
        const link = screen.getByRole("link", { name: "CC BY 4.0" })
        expect(link).toHaveAttribute("href", "https://creativecommons.org/licenses/by/4.0/")
        expect(link).toHaveAttribute("rel", expect.stringContaining("license"))
    })

    it("reads CC BY-NC 4.0 as non-commercial and links to its page", () => {
        render(<LicenceLabel license={{ ...NC, notice_key: null }} />)
        expect(screen.getByRole("link", { name: "CC BY-NC 4.0 (non-commercial)" })).toHaveAttribute("href", "https://creativecommons.org/licenses/by-nc/4.0/")
    })

    it("says Contains ORCA data only when a notice key is set, linking in-page to the notice", () => {
        const { rerender } = render(<LicenceLabel license={BY} />)
        expect(screen.queryByText("Contains ORCA data")).toBeNull()
        rerender(<LicenceLabel license={NC} />)
        expect(screen.getByRole("link", { name: "Contains ORCA data" })).toHaveAttribute("href", "#licence-notice-orca-eula-2025-06")
    })

    it("renders nothing for an identifier it does not know, and never prints the identifier", () => {
        const { container } = render(<LicenceLabel license={{ identifier: "Proprietary-X", notice_key: null, derived_from_programs: [] }} />)
        expect(container).toBeEmptyDOMElement()
        expect(document.body.textContent).not.toContain("Proprietary-X")
    })

    it("renders nothing without a licence block", () => {
        const { container } = render(<LicenceLabel license={null} />)
        expect(container).toBeEmptyDOMElement()
        const again = render(<LicenceLabel license={undefined} />)
        expect(again.container).toBeEmptyDOMElement()
    })
})
