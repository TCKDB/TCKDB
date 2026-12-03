import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import { ReactionFamilyNote, ReactionFamilyValue } from "./ReactionFamilyValue"

afterEach(cleanup)

const raw = { reaction_family: "My Own family", reaction_family_source_note: "named in our group notes" }

describe("ReactionFamilyValue", () => {
    it("shows a TCKDB family in TCKDB's words", () => {
        const { container } = render(<ReactionFamilyValue family="H_Abstraction" depositorSupplied={null} />)
        expect(container.textContent).toBe("H Abstraction")
        expect(container.querySelector(".depositor-stated")).toBeNull()
    })

    it("marks a family outside TCKDB's own as the depositor's, quoted as typed, and never says not recorded", () => {
        const { container } = render(<ReactionFamilyValue family={null} depositorSupplied={raw} />)
        const marked = container.querySelector(".depositor-stated") as HTMLElement
        expect(marked.textContent).toBe("Stated by the depositor: My Own family")
        expect(marked.querySelector("q")?.textContent).toBe("My Own family")
        expect(container.textContent).not.toMatch(/not recorded/i)
    })

    it("says not recorded only when the entry states no family at all", () => {
        const { container } = render(<ReactionFamilyValue family={null} depositorSupplied={null} />)
        expect(container.textContent).toBe("not recorded")
    })
})

describe("ReactionFamilyNote", () => {
    it("quotes the depositor's family and source note under a label that says whose words they are", () => {
        render(<ReactionFamilyNote depositorSupplied={raw} />)
        const note = screen.getByRole("group", { name: "Family stated by the depositor" })
        expect([...note.querySelectorAll("blockquote")].map((quote) => quote.textContent)).toEqual(["My Own family", "named in our group notes"])
        expect(note).toHaveTextContent("It is not one of TCKDB's reaction families.")
    })

    it("renders nothing for an entry with no depositor family", () => {
        const { container } = render(<ReactionFamilyNote depositorSupplied={null} />)
        expect(container.innerHTML).toBe("")
    })
})
