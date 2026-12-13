import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { listRecordReviewEvents } from "./recordReviewsApi"
import * as fx from "../test/machineReviewFixtures"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

describe("a record's review history", () => {
    it("reads every page, so the newest events are not left out", async () => {
        const skips: string[] = []
        server.use(
            http.get("/api/v1/record-reviews/thermo/5/events", ({ request }) => {
                const url = new URL(request.url)
                const skip = Number(url.searchParams.get("skip"))
                skips.push(`${skip}/${url.searchParams.get("limit")}`)
                const count = skip === 0 ? 200 : skip === 200 ? 200 : 3
                return HttpResponse.json(Array.from({ length: count }, (_, i) => fx.recordReviewEvent({ note: `n${skip + i}` })))
            }),
        )
        const events = await listRecordReviewEvents({ recordType: "thermo", recordId: 5 })
        expect(events).toHaveLength(403)
        expect(events[402].note).toBe("n402")
        expect(skips).toEqual(["0/200", "200/200", "400/200"])
    })

    it("stops after one page when it is short", async () => {
        let reads = 0
        server.use(
            http.get("/api/v1/record-reviews/thermo/5/events", () => {
                reads += 1
                return HttpResponse.json([fx.recordReviewEvent()])
            }),
        )
        expect(await listRecordReviewEvents({ recordType: "thermo", recordId: 5 })).toHaveLength(1)
        expect(reads).toBe(1)
    })
})
