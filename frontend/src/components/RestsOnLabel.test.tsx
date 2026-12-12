import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { RestsOnLabel } from "./RestsOnLabel"
import { restsOnSchema } from "../types/restsOn"
import { CALC_REF, FAR_CALC_REF, STATMECH_REF, restsOn, restsOnNotApproved, restsOnWithdrawn } from "../test/restsOnFixtures"

afterEach(cleanup)

function show(raw: Record<string, unknown> | null) {
    return render(
        <MemoryRouter>
            <RestsOnLabel restsOn={raw === null ? null : restsOnSchema.parse(raw)} />
        </MemoryRouter>,
    )
}

function noSnakeCase() {
    expect(document.body.textContent ?? "").not.toMatch(/[a-z]+_[a-z]+/)
}

describe("RestsOnLabel", () => {
    it("shows nothing for a record with no rests_on", () => {
        const { container } = show(null)
        expect(container).toBeEmptyDOMElement()
    })

    it("shows nothing when every source is approved", () => {
        const { container } = show(restsOn())
        expect(container).toBeEmptyDOMElement()
    })

    it("says how many sources are not approved, by status, and never says withdrawn", () => {
        show(restsOnNotApproved())
        const label = screen.getByText(/Rests on 2 sources not yet approved/)
        expect(label).toHaveTextContent("1 not reviewed, 1 under review")
        expect(document.body.textContent).not.toMatch(/withdrawn/i)
        expect(label.closest("[data-rests-on]")).toHaveAttribute("data-rests-on", "unapproved")
        noSnakeCase()
    })

    it("says 'source' for one", () => {
        show(restsOn({ required: { approved: 0, under_review: 0, not_reviewed: 1, rejected: 0, deprecated: 0, withheld: 0 }, not_approved_required: 1 }))
        expect(screen.getByText(/Rests on 1 source not yet approved/)).toBeInTheDocument()
    })

    it("names a rejected calculation root, linked to its page, with the word rejected", () => {
        show(restsOnWithdrawn([{ ref: CALC_REF, kind: "calculation", status: "rejected", direct: true }]))
        expect(screen.getByText("A source was withdrawn")).toBeInTheDocument()
        const link = screen.getByRole("link", { name: CALC_REF })
        expect(link).toHaveAttribute("href", `/calculations/${CALC_REF}`)
        expect(link.closest("li")).toHaveTextContent(/calculation/i)
        expect(link.closest("li")).toHaveTextContent("rejected")
        expect(screen.queryByText(/further down the chain/i)).toBeNull()
        noSnakeCase()
    })

    it("shows a deprecated statmech root as plain text, since it has no page", () => {
        show(restsOnWithdrawn([{ ref: STATMECH_REF, kind: "statmech", status: "deprecated" }]))
        expect(screen.queryByRole("link", { name: STATMECH_REF })).toBeNull()
        const item = screen.getByText(STATMECH_REF).closest("li")
        expect(item).toHaveTextContent("deprecated")
        expect(item).toHaveTextContent(/statmech/i)
    })

    it("marks a root that is not the direct source as further down the chain", () => {
        show(restsOnWithdrawn([
            { ref: CALC_REF, kind: "calculation", status: "rejected", direct: true },
            { ref: FAR_CALC_REF, kind: "calculation", status: "rejected", direct: false },
        ]))
        expect(screen.getByText(CALC_REF).closest("li")).not.toHaveTextContent(/further down the chain/i)
        expect(screen.getByText(FAR_CALC_REF).closest("li")).toHaveTextContent(/further down the chain/i)
    })

    it("never claims a deprecated or unmarked root is further down", () => {
        show(restsOnWithdrawn([
            { ref: CALC_REF, kind: "calculation", status: "deprecated", direct: false },
            { ref: FAR_CALC_REF, kind: "calculation", status: "rejected" },
        ]))
        expect(screen.queryByText(/further down the chain/i)).toBeNull()
    })

    it("names nothing when a source was withdrawn but no roots are given", () => {
        show(restsOnWithdrawn([], { not_approved_required: 0 }))
        expect(screen.getByText("A source was withdrawn")).toBeInTheDocument()
        expect(screen.queryByRole("listitem")).toBeNull()
    })

    it("shows an unfamiliar kind and status as words", () => {
        show(restsOnWithdrawn([{ ref: "zz_1", kind: "new_kind", status: "new_status" }]))
        const item = screen.getByText("zz_1").closest("li")
        expect(item).toHaveTextContent("new kind")
        expect(item).toHaveTextContent("new status")
    })
})
