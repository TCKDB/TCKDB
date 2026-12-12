import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { RequiredSourcesRefusal, WaitingOnMarker } from "./RequiredSourcesRefusal"
import { CALC_REF, STATMECH_REF, refusalContext } from "../test/restsOnFixtures"

afterEach(cleanup)

describe("RequiredSourcesRefusal", () => {
    it("says approval was refused and waits on 2 sources for 3 entries over 2 sources", () => {
        render(
            <MemoryRouter>
                <RequiredSourcesRefusal context={refusalContext()} />
            </MemoryRouter>,
        )
        expect(screen.getByText("Approval refused")).toBeInTheDocument()
        expect(screen.getByText("Waiting on 2 sources")).toBeInTheDocument()
        const items = screen.getAllByRole("listitem")
        expect(items).toHaveLength(2)
    })

    it("lists each source with type, linked ref, role words and status words", () => {
        render(
            <MemoryRouter>
                <RequiredSourcesRefusal context={refusalContext()} />
            </MemoryRouter>,
        )
        const [calc, statmech] = screen.getAllByRole("listitem")
        expect(within(calc).getByRole("link", { name: CALC_REF })).toHaveAttribute("href", `/calculations/${CALC_REF}`)
        expect(calc).toHaveTextContent(/calculation/i)
        expect(calc).toHaveTextContent("not reviewed")
        expect(calc.textContent).toMatch(/optimis/i)
        expect(calc.textContent).toMatch(/frequenc/i)
        expect(statmech).toHaveTextContent(STATMECH_REF)
        expect(within(statmech).queryByRole("link")).toBeNull()
        expect(statmech).toHaveTextContent("under review")
        expect(document.body.textContent).not.toMatch(/[a-z]+_[a-z]+/)
    })

    it("shows no server detail", () => {
        render(
            <MemoryRouter>
                <RequiredSourcesRefusal context={refusalContext()} />
            </MemoryRouter>,
        )
        expect(document.body.textContent).not.toContain("DETAIL_SENTINEL")
    })
})

describe("WaitingOnMarker", () => {
    it("reads the count", () => {
        render(<WaitingOnMarker count={3} />)
        expect(screen.getByText("Waiting on 3 sources")).toBeInTheDocument()
    })
})
