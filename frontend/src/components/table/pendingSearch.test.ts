import { afterEach, describe, expect, it } from "vitest"
import { baseSearch, forgetPendingSearch, recordSearch, settleSearch } from "./pendingSearch"

afterEach(forgetPendingSearch)

describe("pendingSearch", () => {
    it("starts a write from the one before it, for as long as the router has not rendered it", async () => {
        recordSearch("?a=1", "?a=1&b=2")
        await new Promise((resolve) => setTimeout(resolve, 20))
        expect(baseSearch("?a=1")).toBe("?a=1&b=2")
    })

    it("forgets a write once the router has rendered it, so a later visit to the old address is left alone", () => {
        recordSearch("?a=1", "?a=1&b=2")
        settleSearch("?a=1&b=2")
        expect(baseSearch("?a=1")).toBe("?a=1")
    })

    it("leaves a write alone when another address is rendered", () => {
        recordSearch("?a=1", "?a=1&b=2")
        settleSearch("?c=3")
        expect(baseSearch("?a=1")).toBe("?a=1&b=2")
    })

    it("builds the next write on the latest one", () => {
        recordSearch("?a=1", "?a=1&b=2")
        recordSearch("?a=1", "?a=1&b=2&c=3")
        expect(baseSearch("?a=1")).toBe("?a=1&b=2&c=3")
    })
})
