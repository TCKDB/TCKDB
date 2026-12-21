import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it } from "vitest"
import type { ReactionFamilyDisplayData } from "../api/reactionFamilyDerivationSchema"
import { ReactionFamilyDisplay, ReactionFamilyNote } from "./ReactionFamilyDisplay"

afterEach(cleanup)

/** The explanation a mark opens; always in the page, open or not. */
const tip = () => screen.getByRole("tooltip", { hidden: true })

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
        const button = screen.getByRole("button", { name: "Why Hydrogen Abstraction is marked" })
        await userEvent.click(button)
        expect(tip()).toHaveTextContent("TCKDB derived this family from the structures of this reaction because the depositor did not state one.")
    })

    it("lists every derived family joined with 'or' in the server's order, and says TCKDB does not choose", async () => {
        const display = derived(["H_Abstraction", "Hydrogen Abstraction"], ["R_Recombination", "Radical Recombination"])
        const { container } = render(<ReactionFamilyDisplay display={display} depositorSupplied={null} />)
        expect(container.textContent).toContain("Hydrogen Abstraction or Radical Recombination*")
        await userEvent.click(screen.getByRole("button", { name: "Why Hydrogen Abstraction or Radical Recombination are listed" }))
        expect(tip()).toHaveTextContent("fit more than one family")
        expect(tip()).toHaveTextContent("does not choose between them")
    })

    it("shows an absent marker that names how many families were checked when none fit", async () => {
        const display = none({ reason: "no_family_fits", checked_family_count: 85 })
        const { container } = render(<ReactionFamilyDisplay display={display} depositorSupplied={null} absent="family not recorded" />)
        expect(container.querySelector(".absent")?.textContent).toBe("family not recorded")
        await userEvent.click(screen.getByRole("button", { name: "Why no family is shown for this reaction" }))
        expect(tip()).toHaveTextContent("None of the 85 families TCKDB checks fits")
    })

    it("does not say a family is ruled out when its check could not be completed, whatever stopped it", async () => {
        const display = none({ reason: "no_family_fits", checked_family_count: 85, inconclusive_families: [name("Intra_R_Add_Endocyclic", "Intra Radical Addition Endocyclic")] })
        render(<ReactionFamilyDisplay display={display} depositorSupplied={null} />)
        await userEvent.click(screen.getByRole("button", { name: "Why no family is shown for this reaction" }))
        expect(tip()).toHaveTextContent("The check for Intra Radical Addition Endocyclic could not be completed, so that family is not ruled out.")
    })

    it("names every family left open when there are several", async () => {
        const labels = ["Retroene", "Intra Radical Addition Endocyclic", "Intra Radical Addition Exocyclic", "Radical Addition Multiple Bond", "Aromatic Diels Alder Addition"]
        const display = none({ reason: "no_family_fits", checked_family_count: 85, inconclusive_families: labels.map((label) => name(label, label)) })
        render(<ReactionFamilyDisplay display={display} depositorSupplied={null} />)
        await userEvent.click(screen.getByRole("button", { name: "Why no family is shown for this reaction" }))
        expect(tip()).toHaveTextContent(`The checks for ${labels.join(", ")} could not be completed, so those families are not ruled out.`)
    })

    it.each([
        ["structures_missing", "a participant of this reaction has no structure"],
        ["structures_unreadable", "could not be read"],
        ["not_derived_yet", "has not derived a family for this reaction yet"],
    ] as const)("explains %s", async (reason, text) => {
        render(<ReactionFamilyDisplay display={none({ reason })} depositorSupplied={null} />)
        await userEvent.click(screen.getByRole("button", { name: "Why no family is shown for this reaction" }))
        expect(tip()).toHaveTextContent(text)
    })

    it("shows the absent marker alone when the response says nothing", () => {
        const { container } = render(<ReactionFamilyDisplay depositorSupplied={null} />)
        expect(container.textContent).toBe("not recorded")
        expect(screen.queryByRole("button")).toBeNull()
    })
})

describe("ReactionFamilyDisplay: the explanation is reachable without a mouse", () => {
    const setup = () => render(<ReactionFamilyDisplay display={derived(["H_Abstraction", "Hydrogen Abstraction"])} depositorSupplied={null} />)

    it("is a button the Tab key reaches, closed, named for the family it explains, with its text in the page", async () => {
        setup()
        const button = screen.getByRole("button", { name: "Why Hydrogen Abstraction is marked" })
        expect(tip()).toHaveAttribute("data-open", "false")
        expect(button.getAttribute("aria-describedby")).toBe(tip().id)
        expect(button).toHaveAttribute("type", "button")
        expect(button.getAttribute("title")).toBeNull()
        await userEvent.tab()
        expect(button).toHaveFocus()
    })

    it("opens on a keyboard visit, and closes with Escape with focus kept on the button", async () => {
        setup()
        await userEvent.tab()
        const button = screen.getByRole("button", { name: "Why Hydrogen Abstraction is marked" })
        expect(tip()).toHaveAttribute("data-open", "true")
        await userEvent.keyboard("{Escape}")
        expect(tip()).toHaveAttribute("data-open", "false")
        expect(button).toHaveFocus()
    })

    it("toggles with Enter, and closes when focus moves away", async () => {
        render(<><ReactionFamilyDisplay display={derived(["H_Abstraction", "Hydrogen Abstraction"])} depositorSupplied={null} /><button type="button">elsewhere</button></>)
        await userEvent.tab()
        await userEvent.keyboard("{Enter}")
        expect(tip()).toHaveAttribute("data-open", "false")
        await userEvent.keyboard("{Enter}")
        expect(tip()).toHaveAttribute("data-open", "true")
        await userEvent.tab()
        await new Promise((resolve) => setTimeout(resolve, 250))
        expect(tip()).toHaveAttribute("data-open", "false")
    })

    it("opens on a tap and closes on a press elsewhere", async () => {
        setup()
        const button = screen.getByRole("button", { name: "Why Hydrogen Abstraction is marked" })
        await userEvent.pointer([{ keys: "[TouchA>]", target: button }, { keys: "[/TouchA]", target: button }])
        expect(tip()).toHaveAttribute("data-open", "true")
        await userEvent.click(document.body)
        expect(tip()).toHaveAttribute("data-open", "false")
    })

    it("floats over the page: the explanation is the site's popover, not a block inside the row", () => {
        setup()
        expect(tip().className).toContain("term-popover")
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

describe("ReactionFamilyDisplay: a family TCKDB defines", () => {
    const own = (family: string, label: string) => ({ family, display_name: label, origin: "tckdb" as const })
    const eliminationOf = own("TCKDB_1,2_H2_elimination", "1,2-Elimination of H2")
    const shown = (families: ReactionFamilyDisplayData["families"], inconclusive: ReactionFamilyDisplayData["families"] = []): ReactionFamilyDisplayData => ({
        source: "derived", families, inconclusive_families: inconclusive, stored_copy: "current",
    })

    it("says it is TCKDB's own and that no checked RMG family fits", async () => {
        render(<ReactionFamilyDisplay display={shown([eliminationOf])} depositorSupplied={null} />)
        await userEvent.click(screen.getByRole("button", { name: "Why 1,2-Elimination of H2 is marked" }))
        expect(tip()).toHaveTextContent("TCKDB's own family, derived from the structures of this reaction because the depositor did not state one. None of the RMG families TCKDB checks fits.")
    })

    it("does not say RMG has none when an RMG check could not be completed", async () => {
        const retroene = { family: "Retroene", display_name: "Retro-ene reaction", origin: "rmg" as const }
        render(<ReactionFamilyDisplay display={shown([eliminationOf], [retroene])} depositorSupplied={null} />)
        await userEvent.click(screen.getByRole("button", { name: "Why 1,2-Elimination of H2 is marked" }))
        expect(tip()).toHaveTextContent("The check for Retro-ene reaction, an RMG family, could not be completed, so it is not ruled out.")
        expect(tip()).not.toHaveTextContent("None of the RMG families")
    })

    it("does not call a list that holds an RMG family TCKDB's own", async () => {
        const retroene = { family: "Retroene", display_name: "Retro-ene reaction", origin: "rmg" as const }
        render(<ReactionFamilyDisplay display={shown([retroene, eliminationOf])} depositorSupplied={null} />)
        await userEvent.click(screen.getByRole("button", { name: "Why Retro-ene reaction or 1,2-Elimination of H2 are listed" }))
        expect(tip()).toHaveTextContent("The structures of this reaction fit more than one family, so all are listed.")
        expect(tip()).not.toHaveTextContent("TCKDB's own")
        expect(tip()).not.toHaveTextContent("None of the RMG families")
    })

    it("says so for several of TCKDB's families", async () => {
        const both = [own("TCKDB_1,1_H2_elimination", "1,1-Elimination of H2"), eliminationOf]
        render(<ReactionFamilyDisplay display={shown(both)} depositorSupplied={null} />)
        await userEvent.click(screen.getByRole("button", { name: "Why 1,1-Elimination of H2 or 1,2-Elimination of H2 are listed" }))
        expect(tip()).toHaveTextContent("more than one of TCKDB's own families")
        expect(tip()).toHaveTextContent("does not choose between them")
        expect(tip()).toHaveTextContent("None of the RMG families TCKDB checks fits.")
    })

    it("leaves a declared TCKDB family unmarked", () => {
        const display: ReactionFamilyDisplayData = { source: "declared", families: [eliminationOf], inconclusive_families: [] }
        render(<ReactionFamilyDisplay display={display} depositorSupplied={null} />)
        expect(screen.queryByRole("button")).toBeNull()
    })
})
