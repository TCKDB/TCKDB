import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { AuthApiError } from "./authApi"
import { CuratorTaskResponseError } from "./curatorTasksApi"
import { listRecordSourceTasks, resolveRecordSourceTask } from "./recordSourceTasksApi"
import { sourceTask, taskPage } from "../test/restsOnFixtures"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

const LIST = "/api/v1/record-source-tasks"

describe("listRecordSourceTasks", () => {
    it("asks for the open tasks by default, with paging", async () => {
        let url = new URL("http://x")
        server.use(http.get(LIST, ({ request }) => {
            url = new URL(request.url)
            return HttpResponse.json(taskPage([sourceTask()]))
        }))
        const page = await listRecordSourceTasks({ offset: 50, limit: 25 })
        expect(url.searchParams.get("state")).toBe("open")
        expect(url.searchParams.get("offset")).toBe("50")
        expect(url.searchParams.get("limit")).toBe("25")
        expect(page.items).toHaveLength(1)
        expect(page.total).toBe(1)
    })

    it("counts a row it cannot read and keeps the others", async () => {
        server.use(http.get(LIST, () => HttpResponse.json(taskPage([sourceTask(), { task_ref: 5 }, sourceTask({ task_ref: "rst_b" })]))))
        const page = await listRecordSourceTasks()
        expect(page.items.map((t) => t.task_ref)).toEqual([sourceTask().task_ref, "rst_b"])
        expect(page.unreadable).toBe(1)
    })

    it("reads a task whose outcome the server does not send", async () => {
        const bare: Record<string, unknown> = sourceTask()
        delete bare.outcome
        server.use(http.get(LIST, () => HttpResponse.json(taskPage([bare]))))
        expect((await listRecordSourceTasks()).items[0].outcome).toBeNull()
    })
})

describe("resolveRecordSourceTask", () => {
    function capture() {
        const seen: { path: string; body: unknown } = { path: "", body: null }
        server.use(http.post(`${LIST}/:ref/resolve`, async ({ request, params }) => {
            seen.path = String(params.ref)
            seen.body = await request.json()
            return HttpResponse.json(sourceTask({ state: "resolved", outcome: "stands" }))
        }))
        return seen
    }

    it("sends only the outcome when there is no note", async () => {
        const seen = capture()
        await resolveRecordSourceTask("rst_a", "stands")
        expect(seen.path).toBe("rst_a")
        expect(seen.body).toEqual({ outcome: "stands" })
    })

    it("sends the trimmed note, and drops a blank one", async () => {
        const seen = capture()
        await resolveRecordSourceTask("rst_a", "affected", "  checked by hand  ")
        expect(seen.body).toEqual({ outcome: "affected", note: "checked by hand" })
        await resolveRecordSourceTask("rst_a", "affected", "   ")
        expect(seen.body).toEqual({ outcome: "affected" })
    })

    it("throws the refusal with its code", async () => {
        server.use(http.post(`${LIST}/:ref/resolve`, () => HttpResponse.json({ code: "domain_error", detail: "no" }, { status: 409 })))
        const error = await resolveRecordSourceTask("rst_a", "stands").catch((e: unknown) => e)
        expect(error).toBeInstanceOf(AuthApiError)
        expect((error as AuthApiError).code).toBe("domain_error")
    })

    it("says the change was saved when a 2xx reply cannot be read", async () => {
        server.use(http.post(`${LIST}/:ref/resolve`, () => HttpResponse.json({ nonsense: true })))
        const error = await resolveRecordSourceTask("rst_a", "stands").catch((e: unknown) => e)
        expect(error).toBeInstanceOf(CuratorTaskResponseError)
        expect((error as Error).message).toMatch(/saved/)
    })
})
