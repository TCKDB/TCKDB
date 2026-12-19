import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import MachineReviewJobPage from "./MachineReviewJobPage"
import { AuthProvider } from "../components/AuthProvider"
import * as fx from "../test/machineReviewFixtures"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { vi.useRealTimers(); server.resetHandlers(); server.events.removeAllListeners(); cleanup() })
afterAll(() => server.close())

// Fake timers that also follow the real clock, so the mock server still answers; the page's poll interval is moved by hand.
async function advance(ms: number) { await act(async () => { await vi.advanceTimersByTimeAsync(ms) }) }

const admin = { id: 1, username: "ada", email: "ada@example.com", full_name: "Ada Example", role: "admin", is_active: true }
const curator = { ...admin, id: 3, username: "cora", role: "curator" }

const STEPS = `/api/v1/admin/machine-review/jobs/${fx.JOB_ID}`
const NOT_STORED = "This instance does not keep review details (operators enable LLM_PRECHECK_STORE_FULL_CONTEXT)."

function renderPage(who: Record<string, unknown> = admin, path = `/admin/machine-review-jobs/${fx.JOB_ID}`) {
    server.use(http.get("/api/v1/auth/me", () => HttpResponse.json(who)))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return render(
        <AuthProvider>
            <MemoryRouter initialEntries={[path]}>
                <QueryClientProvider client={client}>
                    <Routes>
                        <Route path="/admin/machine-review-jobs/:jobId" element={<MachineReviewJobPage />} />
                    </Routes>
                </QueryClientProvider>
            </MemoryRouter>
        </AuthProvider>,
    )
}

function serveSteps(body: Record<string, unknown>) {
    server.use(http.get(STEPS, () => HttpResponse.json(body)))
}

const GUIDANCE = { topic: "units", entries: ["GUIDANCE_TEXT"] }

function storedJob(over: Record<string, unknown> = {}) {
    return fx.adminJobDetail({
        details_stored: true,
        record_locations: {
            [fx.THERMO_REF_REVIEWED]: { container_type: "species_entry", container_ref: fx.SPECIES_ENTRY_REF },
        },
        events: [
            fx.adminJobEvent({ seq: 1, kind: "claimed" }),
            ...fx.toolStepEvents("reference_enthalpy", { record_type: "thermo", record_ref: "7" }, fx.referenceEnthalpyOutput(), 2),
            ...fx.toolStepEvents("search_guidance", { topic: "units" }, GUIDANCE, 4),
            fx.adminJobEvent({ seq: 6, kind: "final_output" }),
        ],
        ...over,
    })
}

describe("the job steps page", () => {
    it("shows each tool step with its arguments and its result", async () => {
        serveSteps(storedJob())
        renderPage()
        expect(await screen.findByRole("heading", { level: 2, name: /looking something up \(reference_enthalpy\)/ })).toBeInTheDocument()
        const table = await screen.findByRole("table", { name: /reference enthalpy comparison/i })
        const link = within(table).getByRole("link", { name: new RegExp(fx.THERMO_REF_REVIEWED) })
        expect(link).toHaveAttribute("href", `/species-entries/${fx.SPECIES_ENTRY_REF}/thermo#thermo-heading-${fx.THERMO_REF_REVIEWED}`)
        expect(screen.getByText("Source: TEST-TABLE ver. 0.0")).toBeInTheDocument()
        expect(screen.queryByText(NOT_STORED)).toBeNull()
        expect(document.body.textContent).not.toContain(fx.THERMO_ID_INTERNAL)
        // The other steps stay in order as plain lines.
        expect(screen.getByText(/Step 1: picked up by a reviewer/)).toBeInTheDocument()
        expect(screen.getByText(/Step 6: writing the answer/)).toBeInTheDocument()
    })

    it("shows an optimisation check as labelled facts with a link to the source calculation, not as JSON", async () => {
        serveSteps(
            storedJob({
                events: fx.toolStepEvents(
                    "optimization_check",
                    { record_type: "calculation", record_ref: "7" },
                    fx.optimizationCheckOutput(),
                    1,
                ),
            }),
        )
        renderPage()
        const card = (await screen.findByRole("heading", { level: 2, name: /looking something up \(optimization_check\)/ })).closest("li") as HTMLElement
        expect(within(card).getByText("Verdict", { selector: "dt" })).toBeInTheDocument()
        const link = within(card).getByRole("link", { name: new RegExp(fx.CALCULATION_REF_SOURCE) })
        expect(link).toHaveAttribute("href", `/calculations/${fx.CALCULATION_REF_SOURCE}`)
        expect(within(card).queryByText("Result", { selector: "summary" })).toBeNull()
        expect(document.body.textContent).not.toContain(fx.CALCULATION_ID_INTERNAL)
    })

    it("falls back to the JSON disclosure for an optimisation check that does not parse", async () => {
        serveSteps(
            storedJob({
                events: fx.toolStepEvents("optimization_check", { record_type: "calculation", record_ref: "7" }, { verdict: "ok", n_steps: "x" }, 1),
            }),
        )
        renderPage()
        const card = (await screen.findByRole("heading", { level: 2, name: /optimization_check/ })).closest("li") as HTMLElement
        expect(within(card).getByText("Result", { selector: "summary" })).toBeInTheDocument()
        expect(within(card).queryByText("Verdict", { selector: "dt" })).toBeNull()
    })

    it("shows another tool's output as formatted JSON in a disclosure that starts closed", async () => {
        const user = userEvent.setup()
        serveSteps(storedJob())
        renderPage()
        await screen.findByRole("table", { name: /reference enthalpy comparison/i })
        const card = screen.getByRole("heading", { level: 2, name: /search_guidance/ }).closest("li") as HTMLElement
        const summary = within(card).getByText("Result")
        const details = summary.closest("details") as HTMLDetailsElement
        expect(details.open).toBe(false)
        await user.click(summary)
        expect(details.open).toBe(true)
        expect(within(details).getByText(/GUIDANCE_TEXT/).closest("pre")?.textContent).toBe(JSON.stringify(GUIDANCE, null, 2))
        const args = within(card).getByText("Arguments").closest("details") as HTMLDetailsElement
        expect(args.querySelector("pre")?.textContent).toBe(JSON.stringify({ topic: "units" }, null, 2))
    })

    it("shows clipped arguments as the stored text", async () => {
        const clipped = '{"record_type": "thermo", "record_ref": "7", "no'
        serveSteps(
            storedJob({ events: fx.toolStepEvents("get_record", {}, { ok: true }, 1, { argumentsText: clipped }) }),
        )
        renderPage()
        const card = (await screen.findByRole("heading", { level: 2, name: /get_record/ })).closest("li") as HTMLElement
        expect(card.querySelector("pre")?.textContent).toBe(clipped)
    })

    it("says once, in one sentence, that the instance keeps no details, and shows no empty blocks", async () => {
        serveSteps(
            fx.adminJobDetail({
                details_stored: false,
                events: [
                    fx.adminJobEvent({ seq: 1, kind: "model_turn" }),
                    fx.adminJobEvent({ seq: 2, kind: "tool_call", tool_name: "reference_enthalpy", status_code: "ok" }),
                    fx.adminJobEvent({ seq: 3, kind: "tool_result", tool_name: "reference_enthalpy", status_code: "ok" }),
                ],
            }),
        )
        renderPage()
        expect(await screen.findByText(NOT_STORED)).toBeInTheDocument()
        expect(screen.getAllByText(NOT_STORED)).toHaveLength(1)
        expect(screen.queryByText("Arguments")).toBeNull()
        expect(screen.queryByText("Result")).toBeNull()
        expect(screen.queryByRole("table")).toBeNull()
        expect(screen.getByText(/Step 2: looking something up \(reference_enthalpy\)/)).toBeInTheDocument()
        expect(screen.getByText(/Step 3: reading what the lookup returned \(reference_enthalpy\)/)).toBeInTheDocument()
    })

    it("says the review called no tools when it made none and details were kept", async () => {
        serveSteps(fx.adminJobDetail({ details_stored: true, events: [fx.adminJobEvent({ seq: 1, kind: "model_turn", detail_stored: true, detail: { messages: [] } })] }))
        renderPage()
        expect(await screen.findByText("The review called no tools.")).toBeInTheDocument()
        expect(screen.queryByText(NOT_STORED)).toBeNull()
    })

    it("links back to the submission's inspection", async () => {
        serveSteps(storedJob())
        renderPage()
        const back = await screen.findByRole("link", { name: /all reviews of this submission/i })
        expect(back).toHaveAttribute("href", `/admin/machine-review-inspection?submission=${fx.SUBMISSION_ID}`)
    })

    it("tells a curator the page is for administrators and asks the admin route for nothing", async () => {
        const requested: string[] = []
        server.events.on("request:start", ({ request }) => requested.push(new URL(request.url).pathname))
        renderPage(curator)
        expect(await screen.findByText("This page is for administrators.")).toBeInTheDocument()
        await new Promise((r) => setTimeout(r, 50))
        expect(requested.filter((p) => p.includes("/machine-review/"))).toEqual([])
    })

    it("says so when the job is not found, and for a link that is not an id", async () => {
        server.use(http.get(STEPS, () => HttpResponse.json({ code: "machine_review_job_not_found", detail: "x", context: {} }, { status: 404 })))
        renderPage()
        expect(await screen.findByText("No review job was found for this link.")).toBeInTheDocument()
        cleanup()
        renderPage(admin, "/admin/machine-review-jobs/abc")
        expect(await screen.findByText("That link does not name a review job.")).toBeInTheDocument()
    })

    it("stops asking once the job is not found, and keeps saying so", async () => {
        let calls = 0
        server.use(
            http.get(STEPS, () => {
                calls += 1
                return HttpResponse.json({ code: "machine_review_job_not_found", detail: "x", context: {} }, { status: 404 })
            }),
        )
        vi.useFakeTimers({ shouldAdvanceTime: true })
        renderPage()
        expect(await screen.findByText("No review job was found for this link.")).toBeInTheDocument()
        await advance(4100) // two poll intervals
        expect(screen.getByText("No review job was found for this link.")).toBeInTheDocument()
        expect(calls).toBe(1)
    }, 10000)

    it("words the status of each tool step and lets a long block be focused", async () => {
        serveSteps(
            storedJob({
                events: [
                    ...fx.toolStepEvents("get_record", { record_type: "thermo", record_ref: "7" }, { error: "refused" }, 1, { resultStatus: "refused" }),
                    ...fx.toolStepEvents("search_guidance", { query: "x" }, GUIDANCE, 3, { resultStatus: "not_available" }),
                ],
            }),
        )
        renderPage()
        expect(await screen.findByText(/status: refused/)).toBeInTheDocument()
        expect(screen.getByText(/status: no value available/)).toBeInTheDocument()
        expect(document.body.textContent).not.toMatch(/not_available/)
        const args = screen.getByRole("region", { name: "Arguments of step 1" })
        expect(args).toHaveAttribute("tabindex", "0")
    })

    it("says a call is waiting for its result while the job is open, and not recorded once it is over", async () => {
        const call = fx.toolStepEvents("reference_enthalpy", { record_type: "thermo", record_ref: "7" }, {}, 1)[0]
        serveSteps(storedJob({ status: "running", finished_at: null, events: [call] }))
        renderPage()
        expect(await screen.findByText("Waiting for the result…")).toBeInTheDocument()
        expect(screen.queryByText("No result was recorded for this call.")).toBeNull()
        cleanup()
        serveSteps(storedJob({ events: [call] }))
        renderPage()
        expect(await screen.findByText("No result was recorded for this call.")).toBeInTheDocument()
    })

    it("announces the step count and status in a live region", async () => {
        serveSteps(storedJob())
        renderPage()
        await screen.findByRole("table", { name: /reference enthalpy comparison/i })
        const live = screen.getAllByRole("status").find((n) => n.getAttribute("aria-live") === "polite") as HTMLElement
        expect(live).toHaveTextContent(/6 steps so far/)
    })

    it("asks only for the steps after the last one it has while the job is open", async () => {
        const afters: string[] = []
        const open = storedJob({ status: "running", finished_at: null })
        server.use(
            http.get(STEPS, ({ request }) => {
                const after = new URL(request.url).searchParams.get("after_seq") ?? ""
                afters.push(after)
                return HttpResponse.json(after === "0" ? open : { ...open, events: [] })
            }),
        )
        vi.useFakeTimers({ shouldAdvanceTime: true })
        renderPage()
        await screen.findByRole("table", { name: /reference enthalpy comparison/i })
        await advance(2100) // one poll interval
        await waitFor(() => expect(afters.length).toBeGreaterThan(1), { timeout: 5000 })
        expect(afters[0]).toBe("0")
        expect(afters[1]).toBe("6")
        // The steps already seen stay on the page after a poll that returns none.
        expect(screen.getByRole("table", { name: /reference enthalpy comparison/i })).toBeInTheDocument()
    }, 10000)
})
