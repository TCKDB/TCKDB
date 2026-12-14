import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render } from "@testing-library/react"
import { ReviewMark, ReviewMarkGlyph } from "./ReviewMark"
import { reviewMarkShape } from "../domain/reviewWords"

afterEach(cleanup)

const CASES: [string, string, string][] = [
    ["approved", "approved", "approved"],
    ["under_review", "under review", "under_review"],
    ["not_reviewed", "not reviewed", "not_reviewed"],
    ["rejected", "rejected", "rejected"],
    ["deprecated", "deprecated", "deprecated"],
    ["needs_second_look", "needs second look", "unknown"],
]

describe("ReviewMark", () => {
    it.each(CASES)("shows %s as a mark with the word %s as hidden text and a title", (status, word, shape) => {
        render(<ReviewMark status={status} />)
        const mark = document.querySelector(".review-mark") as HTMLElement
        expect(mark).toHaveAttribute("data-status", status)
        expect(mark).toHaveAttribute("data-shape", shape)
        expect(mark).toHaveAttribute("title", word)
        expect(mark.textContent).toBe(`Review status: ${word}`)
        expect(mark.querySelector(".record-table-visually-hidden")).toHaveTextContent(`Review status: ${word}`)
        expect(mark.querySelector("svg")).toHaveAttribute("aria-hidden", "true")
        expect(document.querySelector(".review-chip")).toBeNull()
    })

    it("gives every status a different shape", () => {
        expect(new Set(CASES.map(([status]) => reviewMarkShape(status))).size).toBe(CASES.length)
    })

    it("draws the glyph alone without any words", () => {
        render(<ReviewMarkGlyph status="approved" />)
        expect(document.querySelector("svg")).toHaveAttribute("aria-hidden", "true")
        expect(document.body.textContent).toBe("")
    })
})
