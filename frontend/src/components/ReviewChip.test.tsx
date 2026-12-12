import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { ReviewChip } from "./ReviewChip"
import { GLOSSARY } from "../domain/glossary"

afterEach(cleanup)

function mark() {
    return document.querySelector(".review-chip-mark circle") as SVGCircleElement
}

describe("ReviewChip", () => {
    it.each([
        ["approved", "approved"],
        ["not_reviewed", "not reviewed"],
        ["under_review", "under review"],
        ["rejected", "rejected"],
        ["deprecated", "deprecated"],
    ])("shows %s as the word %s", (status, word) => {
        render(<ReviewChip status={status} />)
        expect(document.querySelector(".review-chip")).toHaveTextContent(word)
    })

    it("fills the mark for approved and outlines it for every other status", () => {
        const { rerender } = render(<ReviewChip status="approved" />)
        expect(mark().getAttribute("fill")).toBe("currentColor")
        for (const status of ["not_reviewed", "under_review", "rejected", "deprecated"]) {
            rerender(<ReviewChip status={status} />)
            expect(mark().getAttribute("fill")).toBe("none")
        }
    })

    it("hides the mark from assistive technology and still shows an unfamiliar status as a word", () => {
        render(<ReviewChip status="needs_second_look" />)
        expect(document.querySelector(".review-chip-mark")).toHaveAttribute("aria-hidden", "true")
        expect(document.querySelector(".review-chip")).toHaveTextContent("needs second look")
    })

    it("explains review through a glossary term that opens on Tab and closes on Esc", async () => {
        const user = userEvent.setup()
        render(<ReviewChip status="not_reviewed" />)
        await user.tab()
        const term = screen.getByRole("button", { name: "What review status means" })
        expect(term).toHaveFocus()
        const popover = screen.getByRole("tooltip", { hidden: true })
        expect(popover).toHaveTextContent(GLOSSARY["review-status"].definition)
        expect(popover).toHaveAttribute("data-open", "true")
        await user.keyboard("{Escape}")
        expect(popover).toHaveAttribute("data-open", "false")
        expect(term).toHaveFocus()
    })

    it("leaves out the term when explain is false", () => {
        render(<ReviewChip status="approved" explain={false} />)
        expect(screen.queryByRole("button")).toBeNull()
    })
})

describe("ReviewChip rests-on label", () => {
    it("shows the label after the chip when given what the record rests on", async () => {
        const { restsOnSchema } = await import("../types/restsOn")
        const { restsOnWithdrawn } = await import("../test/restsOnFixtures")
        const { MemoryRouter } = await import("react-router-dom")
        render(
            <MemoryRouter>
                <ReviewChip status="approved" restsOn={restsOnSchema.parse(restsOnWithdrawn([]))} />
            </MemoryRouter>,
        )
        const chip = document.querySelector(".review-chip") as HTMLElement
        const label = screen.getByText("A source was withdrawn")
        expect(chip.compareDocumentPosition(label) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    })

    it("leaves the markup as it was when no restsOn is given", () => {
        const { container } = render(<ReviewChip status="approved" />)
        expect(container.querySelector("[data-rests-on]")).toBeNull()
    })
})
