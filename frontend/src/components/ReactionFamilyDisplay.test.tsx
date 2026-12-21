import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it } from "vitest"
import type { ReactionFamilyDisplayData } from "../api/reactionFamilyDerivationSchema"
import { ReactionFamilyDisplay, ReactionFamilyNote } from "./ReactionFamilyDisplay"

afterEach(cleanup)

const raw = { reaction_family: "My Own family", reaction_family_source_note: "named in our group notes" }

const name = (family: string, display_name: string) => ({ family, display_name })
const derived = (...families: Array<[string, string]>): ReactionFamilyDisplayData => ({
    source: "derived", families: families.map(([family, label]) => name(family, label)), inconclusive_families: [], stored_copy: "current",
})
const none = (extra: Partial<ReactionFamilyDisplayData>): ReactionFamilyDisplayData => ({
    source: "none", families: [], inconclusive_families: [], stored_copy: "current", ...extra,
})

describe("ReactionFamilyDisplay: what each situation shows", () => {
    it("shows a declared family by the server's display name, with no mark and no button", () => {
        const display: ReactionFamilyDisplayData = { source: "declared", families: [name("H_Abstraction", "Hydrogen Abstraction")], inconclusive_families: [] }
        const { container } = render(<ReactionFamilyDisplay display={display} family="H_Abstraction" depositorSupplied={null} />)
        expect(container.textContent).toBe("Hydrogen Abstraction")
        expect(screen.queryByRole("button")).toBeNull()
    })

    it("falls back to the served declared name when the response carries no family_display", () => {
        const { container } = render(<ReactionFamilyDisplay family="H_Abstraction" familyDisplayName="Hydrogen Abstraction" depositorSupplied={null} />)
        expect(container.textContent).toBe("Hydrogen Abstraction")
    })

    it("never rewrites an identifier itself", () => {
        const { container } = render(<ReactionFamilyDisplay family="H_Abstraction" depositorSupplied={null} />)
        expect(container.textContent).toBe("H_Abstraction")
    })

    it("quotes a family outside TCKDB's own as the depositor's, as typed, and never says not recorded", () => {
        const display: ReactionFamilyDisplayData = { source: "declared", families: [], inconclusive_families: [] }
        const { container } = render(<ReactionFamilyDisplay display={display} depositorSupplied={raw} />)
        const marked = container.querySelector(".depositor-stated") as HTMLElement
        expect(marked.textContent).toBe("Stated by the depositor: My Own family")
        expect(marked.querySelector("q")?.textContent).toBe("My Own family")
        expect(container.textContent).not.toMatch(/not recorded/i)
        expect(screen.queryByRole("button")).toBeNull()
    })

    it("shows one derived family with an asterisk that says TCKDB derived it", async () => {
        const { container } = render(<ReactionFamilyDisplay display={derived(["H_Abstraction", "Hydrogen Abstraction"])} depositorSupplied={null} />)
        expect(container.textContent).toContain("Hydrogen Abstraction*")
        const button = screen.getByRole("button", { name: "Why this family is marked" })
        await userEvent.click(button)
        expect(screen.getByRole("note")).toHaveTextContent("TCKDB derived this family from the structures of this reaction because the depositor did not state one.")
    })

    it("lists every derived family joined with 'or' in the server's order, and says TCKDB does not choose", async () => {
        const display = derived(["H_Abstraction", "Hydrogen Abstraction"], ["R_Recombination", "Radical Recombination"])
        const { container } = render(<ReactionFamilyDisplay display={display} depositorSupplied={null} />)
        expect(container.textContent).toContain("Hydrogen Abstraction or Radical Recombination*")
        await userEvent.click(screen.getByRole("button", { name: "Why several families are shown" }))
        expect(screen.getByRole("note")).toHaveTextContent("fit more than one family")
        expect(screen.getByRole("note")).toHaveTextContent("does not choose between them")
    })

    it("shows an absent marker that names how many families were checked when none fit", async () => {
        const display = none({ reason: "no_family_fits", checked_family_count: 12 })
        const { container } = render(<ReactionFamilyDisplay display={display} depositorSupplied={null} absent="family not recorded" />)
        expect(container.querySelector(".absent")?.textContent).toBe("family not recorded")
        await userEvent.click(screen.getByRole("button", { name: "Why no family is shown" }))
        expect(screen.getByRole("note")).toHaveTextContent("None of the 12 families TCKDB checks fits")
    })

    it("does not say a family is ruled out when its search stopped at the limit", async () => {
        const display = none({ reason: "no_family_fits", checked_family_count: 12, inconclusive_families: [name("Intra_R_Add_Endocyclic", "Intra Radical Addition Endocyclic")] })
        render(<ReactionFamilyDisplay display={display} depositorSupplied={null} />)
        await userEvent.click(screen.getByRole("button", { name: "Why no family is shown" }))
        expect(screen.getByRole("note")).toHaveTextContent("The search for Intra Radical Addition Endocyclic stopped at its limit, so that family is not ruled out.")
    })

    it.each([
        ["structures_missing", "a participant of this reaction has no structure"],
        ["structures_unreadable", "could not be read"],
        ["not_derived_yet", "has not derived a family for this reaction yet"],
    ] as const)("explains %s", async (reason, text) => {
        render(<ReactionFamilyDisplay display={none({ reason })} depositorSupplied={null} />)
        await userEvent.click(screen.getByRole("button", { name: "Why no family is shown" }))
        expect(screen.getByRole("note")).toHaveTextContent(text)
    })

    it("shows the absent marker alone when the response says nothing", () => {
        const { container } = render(<ReactionFamilyDisplay depositorSupplied={null} />)
        expect(container.textContent).toBe("not recorded")
        expect(screen.queryByRole("button")).toBeNull()
    })
})

describe("ReactionFamilyDisplay: the explanation is reachable without a mouse", () => {
    const setup = () => render(<ReactionFamilyDisplay display={derived(["H_Abstraction", "Hydrogen Abstraction"])} depositorSupplied={null} />)

    it("is a button the Tab key reaches, collapsed, and named by what it explains", async () => {
        setup()
        await userEvent.tab()
        const button = screen.getByRole("button", { name: "Why this family is marked" })
        expect(button).toHaveFocus()
        expect(button).toHaveAttribute("type", "button")
        expect(button).toHaveAttribute("aria-expanded", "false")
        expect(button.getAttribute("aria-controls")).toBeTruthy()
        expect(button.getAttribute("title")).toBeNull()
    })

    it("opens and closes with Enter and Space and keeps its text in the page for a screen reader", async () => {
        setup()
        const button = screen.getByRole("button", { name: "Why this family is marked" })
        const panelId = button.getAttribute("aria-controls") as string
        const panel = document.getElementById(panelId) as HTMLElement
        expect(panel).toHaveAttribute("hidden")
        expect(button.getAttribute("aria-describedby")).toBe(panelId)
        await userEvent.tab()
        await userEvent.keyboard("{Enter}")
        expect(button).toHaveAttribute("aria-expanded", "true")
        expect(panel).not.toHaveAttribute("hidden")
        await userEvent.keyboard(" ")
        expect(button).toHaveAttribute("aria-expanded", "false")
        expect(panel).toHaveAttribute("hidden")
    })

    it("closes with Escape and returns focus to the button", async () => {
        setup()
        const button = screen.getByRole("button", { name: "Why this family is marked" })
        await userEvent.click(button)
        expect(button).toHaveAttribute("aria-expanded", "true")
        await userEvent.keyboard("{Escape}")
        expect(button).toHaveAttribute("aria-expanded", "false")
        expect(button).toHaveFocus()
    })

    it("closes on a press elsewhere and opens on a tap", async () => {
        setup()
        const button = screen.getByRole("button", { name: "Why this family is marked" })
        await userEvent.pointer([{ keys: "[TouchA>]", target: button }, { keys: "[/TouchA]", target: button }])
        expect(button).toHaveAttribute("aria-expanded", "true")
        await userEvent.click(document.body)
        expect(button).toHaveAttribute("aria-expanded", "false")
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
