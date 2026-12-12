import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import CuratorQueuePage from "./CuratorQueuePage"
import { AuthProvider } from "../components/AuthProvider"
import * as fx from "../test/machineReviewFixtures"
import { CALC_REF, sourceTask, taskPage } from "../test/restsOnFixtures"

/**
 * Machine findings is the first surface in this app where a person acts
 * on machine-review findings, and the thing it must never do is imply it
 * touched the science. These tests pin four groups of behaviour:
 *
 * 1. Who gets in (admin only, and an unreachable backend is not "not an
 *    admin").
 * 2. What a row says -- the record is named by its PUBLIC ref and linked
 *    only when a page exists for that type, never by any row id.
 * 3. What an action sends, and that everything a row owns stays with that
 *    row: its typed reason, its in-flight state, its refusal.
 * 4. What happens when the archive says something this build does not
 *    understand.
 *
 * **Most tests here use TWO rows on purpose.** A single-row table cannot
 * tell "this belongs to the row" from "this is a page-level value", and
 * the page-level version of the close form silently attached one record's
 * written justification to another record's audit trail.
 */

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    cleanup()
    server.resetHandlers()
    server.events.removeAllListeners()
})
afterAll(() => server.close())

const QUEUE = "/api/v1/admin/machine-review/curator-tasks"
const SOURCE_TASKS = "/api/v1/record-source-tasks"

const admin = {
    id: 1,
    username: "ada",
    email: "ada@example.com",
    full_name: "Ada Example",
    role: "admin",
    is_active: true,
}
const plainUser = { ...admin, id: 2, username: "noah", full_name: null, role: "user" }

const OVERVIEW = "/api/v1/submissions/machine-review-overview"
const USERS = "/api/v1/admin/users"
const bea = { ...admin, id: 5, username: "bea", email: "bea@example.com" }

/** Sign in as `who`; also serve the lists and the submission the filters read, which a test may override. */
function meIs(who: Record<string, unknown>) {
    server.use(
        http.get(OVERVIEW, () => HttpResponse.json(fx.overviewPage([fx.overviewRow()]))),
        http.get(USERS, () => HttpResponse.json({ items: [admin, bea].map((u) => ({ ...u, affiliation: null, created_at: "2026-01-01T00:00:00Z" })), total: 2, skip: 0, limit: 200 })),
        http.get("/api/v1/auth/me", () => HttpResponse.json(who)),
        http.get(SOURCE_TASKS, () => HttpResponse.json(taskPage([]))),
        http.get("/api/v1/submissions/:id", ({ params }) => HttpResponse.json(fx.submission({ id: Number(params.id) }))),
    )
}

/**
 * One task, shaped like `AdminCuratorTaskResponse`.
 *
 * `record_id` and `submission_id` are deliberately large and unlike any
 * other number on the page, so a test asserting they are absent cannot be
 * satisfied by coincidence with a findings count.
 */
function task(over: Record<string, unknown> = {}) {
    return {
        id: 41,
        submission_id: 123456,
        record_type: "species",
        record_public_ref: "spc_vu7cuk4s37szxaudjpf355tqda",
        record_id: 987654,
        finding_fingerprint: "abc123",
        workflow_state: "needs_curator_review",
        machine_review_status: "machine_screened_warning",
        highest_severity: "warning",
        findings_count: 2,
        source_audit_event_id: 11,
        assigned_to: null,
        created_at: "2026-09-14T10:00:00Z",
        updated_at: "2026-09-14T10:00:00Z",
        resolved_at: null,
        resolved_by: null,
        resolution_note: null,
        ...over,
    }
}

/** The second row of every two-row test. */
function otherTask(over: Record<string, unknown> = {}) {
    return task({
        id: 42,
        record_type: "calculation",
        record_public_ref: "calc_7k2mq9x4ta8ndrwe5hvzcbj6y1",
        ...over,
    })
}

const OPEN = ["untriaged", "needs_curator_review", "in_curator_review"]

/** Serve a fixed queue, filtering and paging the way the route does. Returns a counter of reads. */
function queueIs(items: Record<string, unknown>[]): { reads: number } {
    const counter = { reads: 0 }
    server.use(
        http.get(QUEUE, ({ request }) => {
            counter.reads += 1
            const q = new URL(request.url).searchParams
            const states = q.getAll("workflow_state")
            const group = q.get("state_group")
            const kept = items.filter((t) => {
                const state = t.workflow_state as string
                if (states.length > 0 && !states.includes(state)) return false
                if (group === "open" && !OPEN.includes(state)) return false
                if (group === "terminal" && OPEN.includes(state)) return false
                return true
            })
            const skip = Number(q.get("offset") ?? 0)
            const limit = Number(q.get("limit") ?? 50)
            return HttpResponse.json({ items: kept.slice(skip, skip + limit), total: kept.length, skip, limit })
        }),
    )
    return counter
}

function renderPage(path = "/admin/curator-queue") {
    return render(
        <AuthProvider>
            <MemoryRouter initialEntries={[path]}>
                <CuratorQueuePage />
            </MemoryRouter>
        </AuthProvider>,
    )
}

/** All body rows, as arrays of cell text in column order. */
function bodyRows(): string[][] {
    const table = screen.getByRole("table")
    return within(table)
        .getAllByRole("row")
        .slice(1)
        .map((row) =>
            within(row)
                .getAllByRole("cell")
                .map((c) => (c.textContent ?? "").trim()),
        )
}

/**
 * The state cell of the row whose record ref is `ref`.
 *
 * Found by ref rather than by position, and scoped to the table: every
 * state label also appears as an `<option>` in the filter, so a bare
 * `getByText("needs review")` matches the dropdown too and cannot tell a
 * changed row from an unchanged one.
 */
async function rowStateFor(ref: string): Promise<string> {
    const table = await screen.findByRole("table")
    const row = within(table)
        .getAllByRole("row")
        .find((r) => (r.textContent ?? "").includes(ref))
    if (row === undefined) throw new Error(`no row for ${ref}`)
    return (within(row).getAllByRole("cell")[3].textContent ?? "").trim()
}

/** The buttons inside the row whose record ref is `ref`. */
function rowButtons(ref: string): HTMLElement[] {
    const table = screen.getByRole("table")
    const row = within(table)
        .getAllByRole("row")
        .find((r) => (r.textContent ?? "").includes(ref))
    if (row === undefined) throw new Error(`no row for ${ref}`)
    return within(row).getAllByRole("button")
}

function rowButton(ref: string, name: string): HTMLElement {
    const found = rowButtons(ref).find((b) => (b.childNodes[0]?.textContent ?? "").trim() === name)
    if (found === undefined) throw new Error(`no "${name}" button in row ${ref}`)
    return found
}

/** The task details region once the task has been read: the region is there from the first click, saying it is loading. */
async function loadedDetail(): Promise<HTMLElement> {
    const detail = await screen.findByRole("region", { name: /^Details for / })
    await waitFor(() => expect(detail).not.toHaveTextContent("Loading the details"))
    return detail
}

/** `rowButton`, once the row has been (re)drawn: a changed filter replaces the table. */
function findRowButton(ref: string, name: string): Promise<HTMLElement> {
    return waitFor(() => rowButton(ref, name))
}

/**
 * A promise the test releases by hand.
 *
 * Holding a request open with `setTimeout` makes a test a race between
 * that delay and however long the rest of the interaction takes. Under
 * the full parallel suite this file lost that race: "a row still waiting
 * on its own write is not re-enabled by another row finishing" failed
 * about two runs in three while passing every time on its own. A gate
 * the test opens deliberately takes the timing out of the question.
 */
function gate(): { held: Promise<void>; release: () => void } {
    let release: () => void = () => {}
    const held = new Promise<void>((resolve) => {
        release = resolve
    })
    return { held, release }
}

describe("who can open the queue", () => {
    it("a signed-in non-admin is told, and the queue is never fetched", async () => {
        meIs(plainUser)
        // Every request is recorded: `onUnhandledRequest: "error"` only logs and turns the fetch into a network error,
        // so it cannot tell a page that asked from one that did not.
        const requested: string[] = []
        server.events.on("request:start", ({ request }) => requested.push(new URL(request.url).pathname))
        renderPage()

        expect(await screen.findByRole("alert")).toHaveTextContent(/for administrators/i)
        expect(requested.filter((path) => path.includes("machine-review"))).toEqual([])
        expect(screen.queryByRole("table")).not.toBeInTheDocument()
    })

    it("a backend outage does not render as 'you are not an admin'", async () => {
        server.use(http.get("/api/v1/auth/me", () => HttpResponse.error()))
        renderPage()

        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent(/could not be reached/i)
        expect(alert).not.toHaveTextContent(/for administrators/i)
    })
})

describe("what the page says it is", () => {
    it("is titled Machine findings, and never by its old name", async () => {
        /**
         * The page is told apart from `/review-queue` by a name that states a
         * subject, not an audience.
         *
         * Both halves are asserted. The heading alone would still pass with
         * the old name left lying in the lede or an empty state, and a
         * half-renamed pair is exactly as unreadable as the original one.
         */
        meIs(admin)
        queueIs([])
        renderPage()

        expect(await screen.findByRole("heading", { name: "Machine findings", level: 1 })).toBeInTheDocument()
        expect(screen.queryByText(/curator queue/i)).not.toBeInTheDocument()
    })

    it("states on the page that closing a task approves no science", async () => {
        meIs(admin)
        queueIs([])
        renderPage()

        // The separation between findings and endorsement, said where a curator reads it rather than
        // only in a doc. A button labelled "Close" on a list of findings
        // invites the opposite reading.
        expect(
            await screen.findByText(/nothing\s+here endorses any science/i),
        ).toBeInTheDocument()
        // And the same sentence has to say what closing one DOES mean,
        // since "advisory" alone leaves the reader to guess.
        expect(
            screen.getByText(/never that the record is good/i),
        ).toBeInTheDocument()
    })

    it("an empty queue reads as 'nothing waiting', not as a failure", async () => {
        meIs(admin)
        queueIs([])
        renderPage()

        expect(await screen.findByText(/Nothing is waiting/i)).toBeInTheDocument()
        expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    })

    it("counts from the server total, with the range on screen", async () => {
        meIs(admin)
        server.use(
            http.get(QUEUE, () => HttpResponse.json({ items: [task()], total: 132, skip: 0, limit: 50 })),
        )
        renderPage()

        expect(await screen.findByText("Showing 1–1 of 132 tasks")).toBeInTheDocument()
        expect(screen.queryByText(/there may be more/i)).not.toBeInTheDocument()
    })
})

describe("how a row names the record it concerns", () => {
    it("links a linkable type to its page, by public ref, in a new tab", async () => {
        meIs(admin)
        queueIs([task()])
        renderPage()

        const link = await screen.findByRole("link", {
            name: /spc_vu7cuk4s37szxaudjpf355tqda/,
        })
        expect(link).toHaveAttribute("href", "/species/spc_vu7cuk4s37szxaudjpf355tqda")
        // The queue holds a filter, an offset and a half-typed reason that
        // no URL captures, so every link out of it opens in a new tab
        // rather than navigating away from all three.
        expect(link).toHaveAttribute("target", "_blank")
        expect(link).toHaveAttribute("rel", "noopener noreferrer")
    })

    it("puts no internal row id anywhere in the table", async () => {
        meIs(admin)
        // Includes the row that cannot be named: that is where a row id is
        // most tempting as a fallback.
        // Also includes a container-shaped row: the sweep otherwise
        // only ever exercises the plain shape, which would hide a
        // seed omission.
        queueIs([
            task(),
            otherTask(),
            task({
                id: 43,
                record_type: "applied_energy_correction",
                record_public_ref: null,
                record_id: 987654,
            }),
            task({
                id: 44,
                record_type: "kinetics",
                record_public_ref: null,
                container_type: "reaction_entry",
                container_ref: "rxe_screenshot",
                record_id: 987654,
            }),
        ])
        renderPage()

        const table = await screen.findByRole("table")
        // The whole table, markup included: a row id must not reach a cell,
        // a link, a title, or an aria-label. Scanning outerHTML rather than
        // textContent is what makes the attribute cases count.
        const markup = table.outerHTML
        expect(markup).not.toContain("987654") // record_id
        expect(markup).not.toContain("123456") // submission_id, also a row id
    })

    it("shows the ref as plain text for a type with no page, and no container either", async () => {
        meIs(admin)
        queueIs([task({ record_type: "thermo", record_public_ref: "thm_abc" })])
        renderPage()

        expect(await screen.findByText("thm_abc")).toBeInTheDocument()
        // A guessed link that 404s is worse than no link: a curator who
        // lands nowhere learns to stop clicking.
        expect(screen.queryByRole("link", { name: "thm_abc" })).not.toBeInTheDocument()
        // The sentence itself, not just its absence of a link: "container"
        // is this codebase's word for the resolver, not a chemist's word
        // for anything, and it must not leak into user-facing copy.
        expect(
            await screen.findByText(
                /no page for this record type, and nothing it is shown on either/i,
            ),
        ).toBeInTheDocument()
        expect(screen.queryByText(/\bcontainer\b/i)).not.toBeInTheDocument()
    })

    it("says so when the backend could not name the record, without saying \"cannot be named\"", async () => {
        // "cannot be named" must not appear on this page.
        meIs(admin)
        queueIs([task({ record_type: "applied_energy_correction", record_public_ref: null })])
        renderPage()

        expect(
            await screen.findByText(/no reference for this record/i),
        ).toBeInTheDocument()
        expect(screen.queryByText(/cannot be named/i)).not.toBeInTheDocument()
    })

    it("opens the container when the record's own type has no page but its container does", async () => {
        meIs(admin)
        queueIs([
            task({
                record_type: "thermo",
                record_public_ref: "thm_abc",
                container_type: "species_entry",
                container_ref: "spe_xyz",
            }),
        ])
        renderPage()

        // The record's own ref is still shown, distinguishable from the
        // container it is opened through.
        expect(await screen.findByText("thm_abc")).toBeInTheDocument()
        const link = await screen.findByRole("link", { name: /spe_xyz/ })
        expect(link).toHaveAttribute("href", "/species-entries/spe_xyz")
        expect(link).toHaveAttribute("target", "_blank")
        // Same guarantee as the own-page link: `rel="noopener noreferrer"`
        // stops the new tab from getting a handle back to this one. Removing `rel`
        // from the container link would leave every other assertion passing.
        expect(link).toHaveAttribute("rel", "noopener noreferrer")
        expect(link).toHaveTextContent(/shown on species entry/i)
    })

    it("says a correction has no reference of its own, but still names its container", async () => {
        meIs(admin)
        queueIs([
            task({
                record_type: "applied_energy_correction",
                record_public_ref: null,
                container_type: "species_entry",
                container_ref: "spe_xyz",
            }),
        ])
        renderPage()

        expect(await screen.findByText(/no reference of its own/i)).toBeInTheDocument()
        const link = await screen.findByRole("link", { name: /spe_xyz/ })
        expect(link).toHaveAttribute("href", "/species-entries/spe_xyz")
    })

    it("carries severity and finding count, which is what the queue is scanned for", async () => {
        meIs(admin)
        queueIs([task({ highest_severity: "critical", findings_count: 3 })])
        renderPage()

        await screen.findByRole("table")
        const cells = bodyRows()[0]
        expect(cells[1]).toBe("critical")
        expect(cells[2]).toBe("3")
    })

    it("gives each terminal state its own words, and never collapses them", async () => {
        meIs(admin)
        queueIs([
            task({ id: 41, record_public_ref: "spc_a", workflow_state: "resolved_no_action" }),
            task({ id: 42, record_public_ref: "spc_b", workflow_state: "resolved_human_reviewed" }),
            task({ id: 43, record_public_ref: "spc_c", workflow_state: "dismissed_machine_finding" }),
        ])
        const user = userEvent.setup()
        renderPage()
        await user.selectOptions(await screen.findByLabelText("State"), "all")

        // Three distinct labels, each asserted by value. Collapsing any two
        // of them loses the difference between "the machine was wrong" and
        // "a person reviewed the record".
        await waitFor(async () => expect(await rowStateFor("spc_a")).toBe("closed: no action"))
        expect(await rowStateFor("spc_b")).toBe("closed: reviewed elsewhere")
        expect(await rowStateFor("spc_c")).toBe("dismissed")
    })
})

describe("the default view is the work, not the history", () => {
    it("hides terminal tasks until asked for them", async () => {
        meIs(admin)
        queueIs([
            task({ id: 41, record_public_ref: "spc_open" }),
            task({
                id: 42,
                record_public_ref: "spc_closed",
                workflow_state: "resolved_no_action",
            }),
        ])
        renderPage()

        expect(await screen.findByText("spc_open")).toBeInTheDocument()
        expect(screen.queryByText("spc_closed")).not.toBeInTheDocument()

        const user = userEvent.setup()
        await user.selectOptions(screen.getByLabelText("State"), "all")
        expect(await screen.findByText("spc_closed")).toBeInTheDocument()
    })

    it("asks the backend to filter when one exact state is chosen", async () => {
        meIs(admin)
        const asked: string[] = []
        server.use(
            http.get(QUEUE, ({ request }) => {
                asked.push(new URL(request.url).searchParams.get("workflow_state") ?? "")
                return HttpResponse.json({ items: [], total: 0, skip: 0, limit: 50 })
            }),
        )
        renderPage()
        await screen.findByText(/Nothing is waiting/i)

        const user = userEvent.setup()
        await user.selectOptions(screen.getByLabelText("State"), "in_curator_review")
        await screen.findByText(/No tasks match/i)

        // "open" is three states and the route filters on one, so only an
        // exact state becomes a query parameter. Sending `workflow_state=open`
        // would be a 422, and filtering client-side for a single state would
        // quietly drop work past the page limit.
        expect(asked).toEqual(["", "in_curator_review"])
    })
})

describe("acting on a task", () => {
    it("starting a review sends no actor, and shows the state the server returned", async () => {
        meIs(admin)
        queueIs([task()])
        let body: unknown = "not called"
        server.use(
            http.post(`${QUEUE}/41/start-review`, async ({ request }) => {
                body = await request.json()
                server.use(
                    http.get(QUEUE, () =>
                        HttpResponse.json({
                            items: [task({ workflow_state: "in_curator_review" })],
                            total: 1,
                            skip: 0,
                            limit: 50,
                        }),
                    ),
                )
                return HttpResponse.json(task({ workflow_state: "in_curator_review" }))
            }),
        )
        renderPage()

        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /^Start review/ }))

        await waitFor(async () =>
            expect(await rowStateFor("spc_vu7cuk4s37szxaudjpf355tqda")).toBe("in review"),
        )
        // Empty on purpose: the backend defaults the actor to the
        // authenticated admin. Letting the page name an `actor_user_id`
        // would let it claim somebody else did the work.
        expect(body).toEqual({})
        // A task already in review has nothing to start.
        expect(screen.queryByRole("button", { name: /^Start review/ })).not.toBeInTheDocument()
    })

    it("announces what a row action did and puts focus back on the row's Details button", async () => {
        meIs(admin)
        let started = false
        server.use(
            http.post(/\/curator-tasks\/\d+\/start-review$/, () => {
                started = true
                return HttpResponse.json(task({ workflow_state: "in_curator_review" }))
            }),
            http.get(QUEUE, () =>
                HttpResponse.json({
                    items: [task({ workflow_state: started ? "in_curator_review" : "needs_curator_review" })],
                    total: 1,
                    skip: 0,
                    limit: 50,
                }),
            ),
        )
        renderPage()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /^Start review/ }))
        await waitFor(() => expect(document.body).toHaveTextContent("Review started."))
        await waitFor(() => expect(screen.getByRole("button", { name: /^Details/ })).toHaveFocus())
    })

    it("labels a row's record type in words, not as the raw token", async () => {
        meIs(admin)
        queueIs([task({ record_type: "applied_energy_correction" })])
        renderPage()
        await screen.findByRole("table")
        expect(bodyRows()[0][0]).toContain("Energy correction")
        expect(bodyRows()[0][0]).not.toContain("applied_energy_correction")
    })

    it("re-reads the queue from the server after a write", async () => {
        meIs(admin)
        const counter = queueIs([task()])
        server.use(http.post(`${QUEUE}/41/start-review`, () => HttpResponse.json(task())))
        renderPage()
        await screen.findByRole("table")
        const before = counter.reads

        const user = userEvent.setup()
        await user.click(screen.getByRole("button", { name: /^Start review/ }))

        // The server, not the page, decides whether the row still belongs
        // in this view. Patching the row locally duplicated that judgement
        // at the write site, where it read a filter captured before the
        // request went out.
        await waitFor(() => expect(counter.reads).toBeGreaterThan(before))
    })

    it("will not close a task without a reason", async () => {
        meIs(admin)
        queueIs([task()])
        renderPage()

        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /^Close…/ }))

        // No `/resolve` handler is registered: if the disabled button were
        // clickable the request would fail the unhandled-request guard.
        expect(screen.getByRole("button", { name: "Close task" })).toBeDisabled()
        await user.type(screen.getByLabelText(/Why/), "   ")
        expect(screen.getByRole("button", { name: "Close task" })).toBeDisabled()
    })

    it("sends the chosen resolution and the note, and drops the row from the open queue", async () => {
        meIs(admin)
        queueIs([task()])
        let body: Record<string, unknown> = {}
        server.use(
            http.post(`${QUEUE}/41/resolve`, async ({ request }) => {
                body = (await request.json()) as Record<string, unknown>
                server.use(
                    http.get(QUEUE, () =>
                        HttpResponse.json({
                            // The server drops a closed task from the open view.
                            items: [],
                            total: 0,
                            skip: 0,
                            limit: 50,
                        }),
                    ),
                )
                return HttpResponse.json(task({ workflow_state: "dismissed_machine_finding" }))
            }),
        )
        renderPage()

        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /^Close…/ }))
        await user.selectOptions(
            screen.getByLabelText(/How it was settled/),
            "dismissed_machine_finding",
        )
        await user.type(screen.getByLabelText(/Why/), "the machine misread the geometry")
        await user.click(screen.getByRole("button", { name: "Close task" }))

        await screen.findByText(/Nothing is waiting/i)
        expect(body).toEqual({
            resolution_state: "dismissed_machine_finding",
            resolution_note: "the machine misread the geometry",
        })
    })

    it("closes the form once the task is closed", async () => {
        meIs(admin)
        queueIs([task({ workflow_state: "needs_curator_review" })])
        server.use(
            http.post(`${QUEUE}/41/resolve`, () => {
                server.use(
                    http.get(QUEUE, () =>
                        HttpResponse.json({
                            items: [task()],
                            total: 1,
                            skip: 0,
                            limit: 50,
                        }),
                    ),
                )
                return HttpResponse.json(task({ workflow_state: "resolved_no_action" }))
            }),
        )
        renderPage()

        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /^Close…/ }))
        await user.type(screen.getByLabelText(/Why/), "fine as deposited")
        await user.click(screen.getByRole("button", { name: "Close task" }))

        // Leaving a filled-in form open under a task that has just been
        // closed invites a second submission of the same reason.
        await waitFor(() =>
            expect(screen.queryByLabelText(/Why/)).not.toBeInTheDocument(),
        )
    })

    it("spells out what each way of closing a task asserts", async () => {
        meIs(admin)
        queueIs([task()])
        renderPage()

        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /^Close…/ }))
        const choice = screen.getByLabelText(/How it was settled/)

        expect(screen.getByText(/nothing needs changing/i)).toBeInTheDocument()
        await user.selectOptions(choice, "resolved_human_reviewed")
        // The trap this wording exists for: "reviewed" here NOTES that a
        // review happened elsewhere. It writes no `record_review` and
        // endorses nothing.
        expect(screen.getByText(/does not record that review/i)).toBeInTheDocument()
        await user.selectOptions(choice, "dismissed_machine_finding")
        expect(screen.getByText(/false positive, or not actionable/i)).toBeInTheDocument()
    })

    it("a terminal task can be reopened", async () => {
        meIs(admin)
        queueIs([task({ workflow_state: "resolved_no_action" })])
        server.use(
            http.post(`${QUEUE}/41/reopen`, () => {
                server.use(
                    http.get(QUEUE, () =>
                        HttpResponse.json({
                            items: [task({ workflow_state: "needs_curator_review" })],
                            total: 1,
                            skip: 0,
                            limit: 50,
                        }),
                    ),
                )
                return HttpResponse.json(task({ workflow_state: "needs_curator_review" }))
            }),
        )
        renderPage()

        const user = userEvent.setup()
        await user.selectOptions(await screen.findByLabelText("State"), "all")
        await user.click(await screen.findByRole("button", { name: /^Reopen…/ }))
        await user.click(await screen.findByRole("button", { name: "Reopen task" }))

        await waitFor(async () =>
            expect(await rowStateFor("spc_vu7cuk4s37szxaudjpf355tqda")).toBe("needs review"),
        )
    })
})

describe("a view changed mid-flight is the view that wins", () => {
    it("re-reads under the filter in force when the write lands, not the one it started under", async () => {
        meIs(admin)
        const asked: (string | null)[] = []
        server.use(
            http.get(QUEUE, ({ request }) => {
                asked.push(new URL(request.url).searchParams.get("workflow_state"))
                return HttpResponse.json({ items: [task()], total: 1, skip: 0, limit: 50 })
            }),
            http.post(`${QUEUE}/41/start-review`, async () => {
                await new Promise((resolve) => setTimeout(resolve, 150))
                return HttpResponse.json(task({ workflow_state: "in_curator_review" }))
            }),
        )
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        // Start a slow write under "open", then change the view while it
        // is still out. The refresh that follows must ask about the view
        // the curator is actually looking at.
        await user.click(await findRowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Start review"))
        await user.selectOptions(screen.getByLabelText("State"), "untriaged")

        await waitFor(() => expect(asked.length).toBeGreaterThanOrEqual(3))
        expect(asked.at(-1)).toBe("untriaged")
    })

    it("a superseded answer that FAILS does not replace the view that replaced it", async () => {
        meIs(admin)
        const abandoned = gate()
        let call = 0
        server.use(
            http.get(QUEUE, async ({ request }) => {
                call += 1
                const state = new URL(request.url).searchParams.get("workflow_state")
                if (call === 1) {
                    // The abandoned "open" view answers last, and answers 500.
                    await abandoned.held
                    return HttpResponse.json(
                        { code: "internal_error", detail: "Backend is down." },
                        { status: 500 },
                    )
                }
                return HttpResponse.json({
                    items: [task({ record_public_ref: "spc_current", workflow_state: state === null ? "untriaged" : "untriaged" })],
                    total: 1,
                    skip: 0,
                    limit: 50,
                })
            }),
        )
        renderPage()

        const user = userEvent.setup()
        await user.selectOptions(await screen.findByLabelText("State"), "untriaged")
        expect(await screen.findByText("spc_current")).toBeInTheDocument()

        // The failure half of the sequence guard. Without it, a slow 500 on a
        // view nobody is looking at replaces a good table with "Could not
        // load the machine findings." Released deliberately rather than slept
        // past, so the assertion cannot run before the damage would land.
        abandoned.release()
        await waitFor(() => expect(screen.getByText("spc_current")).toBeInTheDocument())
        expect(screen.queryByText(/Could not load/i)).not.toBeInTheDocument()
    })

    it("a slow answer does not overwrite the view that replaced it", async () => {
        meIs(admin)
        let call = 0
        server.use(
            http.get(QUEUE, async ({ request }) => {
                call += 1
                const state = new URL(request.url).searchParams.get("workflow_state")
                // The first request (the "open" view) answers last.
                if (call === 1) await new Promise((r) => setTimeout(r, 200))
                return HttpResponse.json({
                    items: [
                        task({
                            record_public_ref: state === null ? "spc_stale" : "spc_current",
                            workflow_state: state === null ? "untriaged" : "untriaged",
                        }),
                    ],
                    total: 1,
                    skip: 0,
                    limit: 50,
                })
            }),
        )
        renderPage()

        const user = userEvent.setup()
        await user.selectOptions(await screen.findByLabelText("State"), "untriaged")
        expect(await screen.findByText("spc_current")).toBeInTheDocument()

        // Give the superseded request time to come back and do damage.
        await new Promise((r) => setTimeout(r, 300))
        expect(screen.queryByText("spc_stale")).not.toBeInTheDocument()
        expect(screen.getByText("spc_current")).toBeInTheDocument()
    })
})

describe("everything a row owns stays with that row", () => {
    it("does not carry one record's reason over to another record", async () => {
        meIs(admin)
        queueIs([task(), otherTask()])
        let sent: Record<string, unknown> = {}
        server.use(
            http.post(`${QUEUE}/42/resolve`, async ({ request }) => {
                sent = (await request.json()) as Record<string, unknown>
                return HttpResponse.json(otherTask({ workflow_state: "resolved_no_action" }))
            }),
        )
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        await user.click(await findRowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Close…"))
        await user.type(
            screen.getByLabelText(/Why/),
            "the species geometry is fine, the machine misread it",
        )

        // Change of mind: close that form, open the other row's.
        await user.click(await findRowButton("calc_7k2mq9x4ta8ndrwe5hvzcbj6y1", "Close…"))

        // The reason written about the species must not be sitting in the
        // calculation's form, already submittable. `resolution_note` is the
        // record of why THIS finding stopped mattering.
        expect(screen.getByLabelText(/Why/)).toHaveValue("")
        expect(screen.getByRole("button", { name: "Close task" })).toBeDisabled()

        await user.type(screen.getByLabelText(/Why/), "the calculation converged")
        await user.click(screen.getByRole("button", { name: "Close task" }))
        await waitFor(() => expect(sent.resolution_note).toBe("the calculation converged"))
    })

    it("does not carry one row's chosen resolution over either", async () => {
        meIs(admin)
        queueIs([task(), otherTask()])
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        await user.click(await findRowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Close…"))
        await user.selectOptions(
            screen.getByLabelText(/How it was settled/),
            "dismissed_machine_finding",
        )
        await user.click(await findRowButton("calc_7k2mq9x4ta8ndrwe5hvzcbj6y1", "Close…"))

        expect(screen.getByLabelText(/How it was settled/)).toHaveValue("resolved_no_action")
    })

    it("only one row's form is open at a time", async () => {
        meIs(admin)
        queueIs([task(), otherTask()])
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        await user.click(await findRowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Close…"))
        expect(screen.getAllByLabelText(/Why/)).toHaveLength(1)
        await user.click(await findRowButton("calc_7k2mq9x4ta8ndrwe5hvzcbj6y1", "Close…"))
        expect(screen.getAllByLabelText(/Why/)).toHaveLength(1)
    })

    it("a refusal is shown under the row it refused, and nowhere else", async () => {
        meIs(admin)
        queueIs([task(), otherTask()])
        server.use(
            http.post(`${QUEUE}/41/start-review`, () =>
                HttpResponse.json(
                    { code: "domain_error", detail: "Task is already resolved." },
                    { status: 400 },
                ),
            ),
        )
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        await user.click(await findRowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Start review"))

        expect(await screen.findByRole("alert")).toHaveTextContent("Task is already resolved.")
        expect(screen.getAllByRole("alert")).toHaveLength(1)
    })

    it("re-reads a refused row, because a refusal usually means it moved", async () => {
        meIs(admin)
        // The other admin's dismissal becomes visible only once our write
        // has been refused -- which is exactly the ordering that produces
        // the stale row.
        let refused = false
        server.use(
            http.get(QUEUE, () =>
                HttpResponse.json({
                    items: [
                        refused
                            ? task({ workflow_state: "dismissed_machine_finding" })
                            : task(),
                    ],
                    total: 1,
                    skip: 0,
                    limit: 50,
                }),
            ),
            http.post(`${QUEUE}/41/start-review`, () => {
                refused = true
                return HttpResponse.json(
                    {
                        code: "domain_error",
                        detail: "Cannot start review on a resolved curator task.",
                    },
                    { status: 400 },
                )
            }),
        )
        const user = userEvent.setup()
        renderPage()
        await user.selectOptions(await screen.findByLabelText("State"), "all")
        await user.click(await findRowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Start review"))

        // The row must not keep reading "needs review" with a live
        // "Start review" button under a task the server has already closed.
        // A state conflict is precisely
        // the case where the row on screen is the row that is now wrong.
        expect(await screen.findByRole("alert")).toHaveTextContent(/Cannot start review/)
        await waitFor(async () =>
            expect(await rowStateFor("spc_vu7cuk4s37szxaudjpf355tqda")).toBe("dismissed"),
        )
    })

    it("keeps each row's own refusal, instead of one slot they overwrite", async () => {
        meIs(admin)
        queueIs([task(), otherTask()])
        server.use(
            http.post(`${QUEUE}/41/start-review`, () =>
                HttpResponse.json(
                    { code: "domain_error", detail: "Species task is stuck." },
                    { status: 400 },
                ),
            ),
            http.post(`${QUEUE}/42/start-review`, () =>
                HttpResponse.json(
                    { code: "domain_error", detail: "Calculation task is stuck." },
                    { status: 400 },
                ),
            ),
        )
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        await user.click(await findRowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Start review"))
        await screen.findByText("Species task is stuck.")
        await user.click(await findRowButton("calc_7k2mq9x4ta8ndrwe5hvzcbj6y1", "Start review"))
        await screen.findByText("Calculation task is stuck.")

        // Acting on the second row must not silently erase the first row's
        // refusal, which is still true and still unaddressed.
        expect(screen.getByText("Species task is stuck.")).toBeInTheDocument()
    })

    it("clears a refusal once the same row succeeds", async () => {
        meIs(admin)
        queueIs([task()])
        let attempts = 0
        server.use(
            http.post(`${QUEUE}/41/start-review`, () => {
                attempts += 1
                if (attempts === 1) {
                    return HttpResponse.json(
                        { code: "domain_error", detail: "Someone else has it." },
                        { status: 400 },
                    )
                }
                return HttpResponse.json(task({ workflow_state: "in_curator_review" }))
            }),
        )
        renderPage()

        const user = userEvent.setup()
        const ref = "spc_vu7cuk4s37szxaudjpf355tqda"
        await user.click(await screen.findByRole("button", { name: /^Start review/ }))
        expect(await screen.findByRole("alert")).toHaveTextContent("Someone else has it.")

        // The row is re-enabled only once its re-read has landed.
        await waitFor(() => expect(rowButton(ref, "Start review")).not.toHaveAttribute("aria-disabled", "true"))
        await user.click(rowButton(ref, "Start review"))

        // A refusal left on screen under a row that has since succeeded
        // tells the curator the opposite of what happened.
        await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument())
    })

    it("a row still waiting on its own write is not re-enabled by another row finishing", async () => {
        meIs(admin)
        queueIs([task(), otherTask()])
        const slow = gate()
        let slowHits = 0
        server.use(
            http.post(`${QUEUE}/41/start-review`, () => HttpResponse.json(task())),
            http.post(`${QUEUE}/42/start-review`, async () => {
                slowHits += 1
                await slow.held
                return HttpResponse.json(otherTask({ workflow_state: "in_curator_review" }))
            }),
        )
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        const slowRow = "calc_7k2mq9x4ta8ndrwe5hvzcbj6y1"
        await user.click(await findRowButton(slowRow, "Start review"))
        await user.click(await findRowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Start review"))

        // The fast row's write has landed. If in-flight state were a single
        // page-level slot, that would have re-enabled the slow row's button
        // and a second click would send a second write.
        await waitFor(() => expect(rowButton(slowRow, "Start review")).toHaveAttribute("aria-disabled", "true"))
        expect(slowHits).toBe(1)

        // Release, so nothing is left in flight when the test ends.
        slow.release()
        await waitFor(() => expect(rowButton(slowRow, "Start review")).not.toHaveAttribute("aria-disabled", "true"))
    })

    it("disables a row's own buttons while its write is in flight", async () => {
        meIs(admin)
        queueIs([task()])
        const write = gate()
        server.use(
            http.post(`${QUEUE}/41/start-review`, async () => {
                await write.held
                return HttpResponse.json(task({ workflow_state: "in_curator_review" }))
            }),
        )
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        const ref = "spc_vu7cuk4s37szxaudjpf355tqda"
        await user.click(await findRowButton(ref, "Start review"))
        expect(rowButton(ref, "Close…")).toHaveAttribute("aria-disabled", "true")

        write.release()
        await waitFor(() => expect(rowButton(ref, "Close…")).not.toHaveAttribute("aria-disabled", "true"))
    })
})

describe("the buttons say what is actually happening", () => {
    it("keeps a row disabled until the re-read lands, not merely until the write returns", async () => {
        meIs(admin)
        let slowReads = 0
        server.use(
            http.get(QUEUE, async () => {
                slowReads += 1
                // Only the post-write read is slow.
                if (slowReads > 1) await new Promise((r) => setTimeout(r, 150))
                return HttpResponse.json({ items: [task()], total: 1, skip: 0, limit: 50 })
            }),
            http.post(`${QUEUE}/41/start-review`, () => HttpResponse.json(task())),
        )
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        const ref = "spc_vu7cuk4s37szxaudjpf355tqda"
        await user.click(await findRowButton(ref, "Start review"))

        // Between the write returning and the list being re-read, the row on
        // screen is stale. Re-enabling there offers a button whose label
        // describes a state the server has already left.
        expect(rowButton(ref, "Start review")).toHaveAttribute("aria-disabled", "true")
        await waitFor(() => expect(rowButton(ref, "Start review")).not.toHaveAttribute("aria-disabled", "true"))
    })

    it("does not blank the table while a write is being re-read", async () => {
        meIs(admin)
        server.use(
            http.get(QUEUE, async () => {
                await new Promise((r) => setTimeout(r, 80))
                return HttpResponse.json({ items: [task()], total: 1, skip: 0, limit: 50 })
            }),
            http.post(`${QUEUE}/41/start-review`, () => HttpResponse.json(task())),
        )
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        await user.click(await findRowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Start review"))

        // Unmounting the table to "Loading..." after every action throws away
        // scroll position, focus, and any other row's open form.
        expect(screen.getByRole("table")).toBeInTheDocument()
    })

    it("disables Reopen while its own write is out", async () => {
        meIs(admin)
        queueIs([task({ workflow_state: "resolved_no_action" })])
        const write = gate()
        server.use(
            http.post(`${QUEUE}/41/reopen`, async () => {
                await write.held
                return HttpResponse.json(task())
            }),
        )
        const user = userEvent.setup()
        renderPage()
        await user.selectOptions(await screen.findByLabelText("State"), "all")

        const ref = "spc_vu7cuk4s37szxaudjpf355tqda"
        await user.click(await findRowButton(ref, "Reopen…"))
        await user.click(screen.getByRole("button", { name: "Reopen task" }))
        expect(screen.getByRole("button", { name: "Reopen task" })).toHaveAttribute("aria-disabled", "true")

        // Release and wait out the re-read, so no request from this test
        // lands in the next one's handlers.
        write.release()
        await waitFor(() => expect(rowButton(ref, "Reopen…")).not.toHaveAttribute("aria-disabled", "true"))
    })

    it("disables Close task while its own write is out", async () => {
        meIs(admin)
        const reads = queueIs([task()])
        const write = gate()
        server.use(
            http.post(`${QUEUE}/41/resolve`, async () => {
                await write.held
                return HttpResponse.json(task({ workflow_state: "resolved_no_action" }))
            }),
        )
        renderPage()

        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /^Close…/ }))
        await user.type(screen.getByLabelText(/Why/), "fine as deposited")
        await user.click(screen.getByRole("button", { name: "Close task" }))

        // Without this a second click files the same reason twice.
        expect(screen.getByRole("button", { name: "Close task" })).toHaveAttribute("aria-disabled", "true")

        // Release and wait out the re-read, as above. A saved resolve closes
        // the form; the row is re-enabled only once the re-read has landed.
        write.release()
        await waitFor(() => expect(screen.queryByRole("button", { name: "Close task" })).not.toBeInTheDocument())
        await waitFor(() => expect(rowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Close…")).not.toHaveAttribute("aria-disabled", "true"))
        expect(reads.reads).toBe(2)
    })

    it("Close… is a disclosure, and says so to a screen reader", async () => {
        meIs(admin)
        queueIs([task()])
        renderPage()

        const user = userEvent.setup()
        const close = await screen.findByRole("button", { name: /^Close…/ })
        expect(close).toHaveAttribute("aria-expanded", "false")
        await user.click(close)
        expect(close).toHaveAttribute("aria-expanded", "true")
        expect(close).toHaveAttribute("aria-controls", "resolve-form-41")
    })

    it("clicking Close… again collapses the form rather than blanking it", async () => {
        meIs(admin)
        queueIs([task()])
        renderPage()

        const user = userEvent.setup()
        const close = await screen.findByRole("button", { name: /^Close…/ })
        await user.click(close)
        await user.type(screen.getByLabelText(/Why/), "some reason")
        await user.click(close)

        expect(screen.queryByLabelText(/Why/)).not.toBeInTheDocument()
    })
})

describe("one row's action leaves the other rows alone", () => {
    it("does not close another row's open form", async () => {
        meIs(admin)
        queueIs([task(), otherTask()])
        server.use(http.post(`${QUEUE}/41/start-review`, () => HttpResponse.json(task())))
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        await user.click(await findRowButton("calc_7k2mq9x4ta8ndrwe5hvzcbj6y1", "Close…"))
        await user.type(screen.getByLabelText(/Why/), "the calculation converged")
        await user.click(await findRowButton("spc_vu7cuk4s37szxaudjpf355tqda", "Start review"))

        // The species row's write must not throw away the reason typed
        // against the calculation.
        await waitFor(() =>
            expect(screen.getByLabelText(/Why/)).toHaveValue("the calculation converged"),
        )
    })

    it("does not discard a typed reason when the same row is started first", async () => {
        meIs(admin)
        queueIs([task()])
        server.use(http.post(`${QUEUE}/41/start-review`, () => HttpResponse.json(task())))
        renderPage()
        await screen.findByRole("table")

        const user = userEvent.setup()
        const ref = "spc_vu7cuk4s37szxaudjpf355tqda"
        await user.click(await findRowButton(ref, "Close…"))
        await user.type(screen.getByLabelText(/Why/), "half-written reason")
        await user.click(await findRowButton(ref, "Start review"))

        // Only resolving is what the close form is for. Pressing the other
        // button first is not a reason to lose what was typed.
        await waitFor(() =>
            expect(screen.getByLabelText(/Why/)).toHaveValue("half-written reason"),
        )
    })
})

describe("when the archive says something this build does not understand", () => {
    it("shows a row whose severity token is unfamiliar rather than dropping it", async () => {
        meIs(admin)
        queueIs([
            task({
                highest_severity: "blocking",
                machine_review_status: "machine_screened_blocking_concern",
            }),
        ])
        renderPage()

        // Neither token drives behaviour, so an unfamiliar one is shown
        // as-is. Treating them as strict enums took the whole page down.
        await screen.findByRole("table")
        expect(bodyRows()[0][1]).toBe("blocking")
        // Shown, but not painted as one of the three this build knows:
        // guessing a colour would state a severity nobody asserted.
        const painted = screen.getByText("blocking")
        expect(painted.className).not.toMatch(/severity-/)
        expect(painted.tagName).toBe("CODE")
    })

    it("one unreadable row costs that row, not the queue", async () => {
        meIs(admin)
        server.use(
            http.get(QUEUE, () =>
                HttpResponse.json({
                    items: [
                        task({ id: 41, record_public_ref: "spc_readable" }),
                        // `workflow_state` IS strict: the page branches on it,
                        // so a value it cannot classify is unusable.
                        task({ id: 42, workflow_state: "awaiting_second_opinion" }),
                    ],
                    total: 2,
                    skip: 0,
                    limit: 50,
                }),
            ),
        )
        renderPage()

        expect(await screen.findByText("spc_readable")).toBeInTheDocument()
        // And it says so, rather than silently showing one row of two --
        // with the count, because "some rows are missing" is not actionable
        // and "1 task" is.
        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent(/could not be read/i)
        expect(alert).toHaveTextContent("1 task")
    })

    it("never reports a committed write as 'nothing was changed'", async () => {
        meIs(admin)
        queueIs([task()])
        let hits = 0
        server.use(
            http.post(`${QUEUE}/41/start-review`, () => {
                hits += 1
                // 2xx: the row HAS moved. Only the body is unreadable --
                // what happens the first time the backend returns an enum
                // member this build predates.
                return HttpResponse.json({ id: 41, workflow_state: "brand_new_state" })
            }),
        )
        renderPage()

        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /^Start review/ }))

        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent(/was saved/i)
        expect(alert).not.toHaveTextContent(/Nothing was changed/i)
        expect(hits).toBe(1)
    })

    it("closes the form when a resolve was saved but its reply was unreadable", async () => {
        meIs(admin)
        queueIs([task()])
        let hits = 0
        server.use(
            http.post(`${QUEUE}/41/resolve`, () => {
                hits += 1
                return HttpResponse.json({ id: 41, workflow_state: "brand_new_state" })
            }),
        )
        renderPage()

        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /^Close…/ }))
        await user.type(screen.getByLabelText(/Why/), "fine as deposited")
        await user.click(screen.getByRole("button", { name: "Close task" }))

        expect(await screen.findByRole("alert")).toHaveTextContent(/was saved/i)
        // The task IS closed. Leaving the filled-in form open beneath it
        // invites filing the same reason a second time.
        await waitFor(() =>
            expect(screen.queryByLabelText(/Why/)).not.toBeInTheDocument(),
        )
        expect(hits).toBe(1)
    })

    it("a queue that will not load is reported, not shown as empty", async () => {
        meIs(admin)
        server.use(
            http.get(QUEUE, () =>
                HttpResponse.json(
                    { code: "internal_error", detail: "Backend is down." },
                    { status: 500 },
                ),
            ),
        )
        renderPage()

        expect(await screen.findByRole("alert")).toHaveTextContent("Backend is down.")
        expect(screen.queryByText(/Nothing is waiting/i)).not.toBeInTheDocument()
    })
})

describe("the rubric a finding's review was made under", () => {
    const rubric = { rubric: "computed_kinetics", current_rubric: "computed_kinetics", inputs_checked: false }

    it("states current, stale and version 0 per row, and nothing for a row with no stored review", async () => {
        meIs(admin)
        queueIs([
            task({ id: 41, made_under: { ...rubric, assessed_version: 1, current_version: 1, state: "inputs_unchecked" } }),
            otherTask({
                id: 42,
                made_under: { ...rubric, assessed_version: 0, current_version: 1, state: "stale", stale_reason: "rubric_version" },
            }),
            task({ id: 43, record_public_ref: "spc_3rdrow3rdrow3rdrow3rdrow3r", made_under: null }),
        ])
        renderPage()
        const table = await screen.findByRole("table")
        const lines = Array.from(table.querySelectorAll('[data-component="made-under"]'))
        expect(lines.map((l) => l.getAttribute("data-state"))).toEqual(["inputs_unchecked", "stale"])
        expect(lines[0]).toHaveTextContent("Reviewed under rubric computed kinetics, version 1 (the current version).")
        expect(lines[0]).not.toHaveTextContent(/assess/i)
        expect(lines[1]).toHaveTextContent("Reviewed under rubric computed kinetics (no version recorded)")
        expect(lines[1]).toHaveTextContent("It has not been re-reviewed under the current version.")
        expect(within(table).getAllByText("stale")).toHaveLength(1)
    })

    it("still reads a queue from a server that does not send made_under", async () => {
        meIs(admin)
        queueIs([task()])
        renderPage()
        const table = await screen.findByRole("table")
        expect(table.querySelector('[data-component="made-under"]')).toBeNull()
    })
})

/* ------------------------------------------------------------------ *
 * Filters, paging and details
 * ------------------------------------------------------------------ */

/** Record every list request's query string, answering with `items` and `total`. */
function recordQueue(items: Record<string, unknown>[], total = items.length): URLSearchParams[] {
    const seen: URLSearchParams[] = []
    server.use(
        http.get(QUEUE, ({ request }) => {
            const q = new URL(request.url).searchParams
            seen.push(q)
            return HttpResponse.json({ items, total, skip: Number(q.get("offset") ?? 0), limit: 50 })
        }),
    )
    return seen
}

const REF = "kin_4k2mq9x4ta8ndrwe5hvzcbj6y1"

function serveTask(over: Record<string, unknown> = {}) {
    const asked: string[] = []
    server.use(
        http.get(`${QUEUE}/:id`, ({ params }) => {
            asked.push(String(params.id))
            return HttpResponse.json(fx.curatorTask({ id: Number(params.id), ...over }))
        }),
    )
    return asked
}

/** The task a link names is not there: the archive has no such task. */
function serveMissingTask() {
    server.use(http.get(`${QUEUE}/:id`, () => HttpResponse.json({ detail: "not found" }, { status: 404 })))
}

describe("paging and the exact total", () => {
    it("asks for the open group, fifty at a time, from the start", async () => {
        meIs(admin)
        const seen = recordQueue([fx.curatorTask()], 132)
        renderPage()
        await screen.findByRole("table")
        expect(seen[0].get("state_group")).toBe("open")
        expect(seen[0].get("limit")).toBe("50")
        expect(seen[0].get("offset")).toBe("0")
        expect(seen[0].get("workflow_state")).toBeNull()
        expect(screen.getByText("Showing 1–1 of 132 tasks")).toBeInTheDocument()
    })

    it("Next and Previous move the offset and the range line", async () => {
        meIs(admin)
        const rows = Array.from({ length: 50 }, (_, i) => fx.curatorTask({ id: 100 + i, record_public_ref: `kin_p1_${i}` }))
        const seen: URLSearchParams[] = []
        server.use(
            http.get(QUEUE, ({ request }) => {
                const q = new URL(request.url).searchParams
                seen.push(q)
                const offset = Number(q.get("offset"))
                return HttpResponse.json({
                    items: offset === 0 ? rows : [fx.curatorTask({ id: 900, record_public_ref: "kin_p2_0" })],
                    total: 51,
                    skip: offset,
                    limit: 50,
                })
            }),
        )
        const user = userEvent.setup()
        renderPage()
        expect(await screen.findByText("Showing 1–50 of 51 tasks")).toBeInTheDocument()
        expect(screen.getByRole("button", { name: "Previous" })).toHaveAttribute("aria-disabled", "true")

        await user.click(screen.getByRole("button", { name: "Next" }))
        expect(await screen.findByText("Showing 51–51 of 51 tasks")).toBeInTheDocument()
        expect(seen.at(-1)?.get("offset")).toBe("50")
        expect(screen.getByRole("button", { name: "Next" })).toHaveAttribute("aria-disabled", "true")

        await user.click(screen.getByRole("button", { name: "Previous" }))
        await screen.findByText("Showing 1–50 of 51 tasks")
        expect(seen.at(-1)?.get("offset")).toBe("0")
    })

    it("changing a filter goes back to the first page", async () => {
        meIs(admin)
        const seen: URLSearchParams[] = []
        server.use(
            http.get(QUEUE, ({ request }) => {
                const q = new URL(request.url).searchParams
                seen.push(q)
                return HttpResponse.json({ items: [fx.curatorTask()], total: 120, skip: Number(q.get("offset")), limit: 50 })
            }),
        )
        const user = userEvent.setup()
        renderPage()
        await screen.findByRole("table")
        await user.click(screen.getByRole("button", { name: "Next" }))
        await waitFor(() => expect(seen.at(-1)?.get("offset")).toBe("50"))
        await user.selectOptions(screen.getByLabelText("Severity"), "critical")
        await waitFor(() => expect(seen.at(-1)?.get("highest_severity")).toBe("critical"))
        expect(seen.at(-1)?.get("offset")).toBe("0")
    })
})

describe("filters", () => {
    it("severity, record type, submission and assignee are sent as the route names them", async () => {
        meIs(admin)
        const seen = recordQueue([fx.curatorTask()])
        const user = userEvent.setup()
        renderPage()
        await screen.findByRole("table")

        await user.selectOptions(screen.getByLabelText("Severity"), "warning")
        await user.selectOptions(screen.getByLabelText("Record type"), "kinetics")
        const submission = await screen.findByRole("combobox", { name: "Submission" })
        // The options are read from the queue, which is re-read after each change above.
        await waitFor(() => expect([...(submission as HTMLSelectElement).options].map((o) => o.value)).toContain(String(fx.SUBMISSION_ID)))
        await user.selectOptions(submission, String(fx.SUBMISSION_ID))
        await user.selectOptions(screen.getByLabelText("Assignee"), "me")

        await waitFor(() => {
            const q = seen.at(-1)!
            expect(q.get("highest_severity")).toBe("warning")
            expect(q.get("record_type")).toBe("kinetics")
            expect(q.get("submission_id")).toBe(String(fx.SUBMISSION_ID))
            expect(q.get("assigned_to")).toBe("1")
        })
        await user.selectOptions(screen.getByLabelText("Assignee"), "5")
        await waitFor(() => expect(seen.at(-1)?.get("assigned_to")).toBe("5"))
    })

    it("closed means the terminal group, every task sends neither", async () => {
        meIs(admin)
        const seen = recordQueue([])
        const user = userEvent.setup()
        renderPage()
        await screen.findByText(/Nothing is waiting/i)
        await user.selectOptions(screen.getByLabelText("State"), "closed")
        await waitFor(() => expect(seen.at(-1)?.get("state_group")).toBe("terminal"))
        await user.selectOptions(screen.getByLabelText("State"), "all")
        await waitFor(() => {
            expect(seen.at(-1)?.get("state_group")).toBeNull()
            expect(seen.at(-1)?.get("workflow_state")).toBeNull()
        })
    })

    it("a filter in the address is applied on load and shown in its control", async () => {
        meIs(admin)
        const seen = recordQueue([])
        renderPage(`/admin/curator-queue?submission=${fx.SUBMISSION_ID}&severity=critical&state=closed`)
        await screen.findByText(/No tasks match these filters/)
        expect(seen[0].get("submission_id")).toBe(String(fx.SUBMISSION_ID))
        expect(seen[0].get("highest_severity")).toBe("critical")
        expect(seen[0].get("state_group")).toBe("terminal")
        expect(screen.getByLabelText("Severity")).toHaveValue("critical")
        expect(await screen.findByRole("combobox", { name: "Submission" })).toHaveValue(String(fx.SUBMISSION_ID))
    })

    it("a submission outside the list the filter offers is still selectable", async () => {
        meIs(admin)
        const { held, release } = gate()
        server.use(
            http.get("/api/v1/submissions/:id", async ({ params }) => {
                await held
                return HttpResponse.json(fx.submission({ id: Number(params.id), public_ref: "sub_old_one" }))
            }),
        )
        recordQueue([])
        renderPage("/admin/curator-queue?submission=777")
        const select = await screen.findByRole("combobox", { name: "Submission" })
        await waitFor(() => expect(select).toHaveValue("777"))
        // Until the submission arrives it is offered under a placeholder label, already selected.
        expect(within(select).getByRole("option", { name: "this submission" })).toBeInTheDocument()

        release()
        expect(await within(select).findByRole("option", { name: /sub_old_one/ })).toBeInTheDocument()
        expect(select).toHaveValue("777")
    })

    it("a record in the address is a removable chip and is sent with its type", async () => {
        meIs(admin)
        const seen = recordQueue([fx.curatorTask()])
        serveTask()
        const user = userEvent.setup()
        renderPage("/admin/curator-queue?record_type=kinetics&record=9001&task=41")
        await screen.findByRole("table")
        expect(seen[0].get("record_type")).toBe("kinetics")
        expect(seen[0].get("record_id")).toBe("9001")
        expect(document.querySelector(".admin-hint")).toHaveTextContent(`Only ${REF}`)
        expect(await screen.findByRole("region", { name: /^Details for / })).toBeInTheDocument()

        await user.click(screen.getByRole("link", { name: "Show all records" }))
        await waitFor(() => expect(seen.at(-1)?.get("record_id")).toBeNull())
    })

    it("an empty filtered view does not say the queue is empty", async () => {
        meIs(admin)
        recordQueue([])
        renderPage("/admin/curator-queue?severity=info")
        expect(await screen.findByText("No tasks match these filters.")).toBeInTheDocument()
        expect(screen.queryByText(/Nothing is waiting/)).toBeNull()
    })
})

describe("a task's details", () => {
    it("fetches the task and shows the finding, how it was matched, dates and assignee", async () => {
        meIs(admin)
        queueIs([fx.curatorTask({ assigned_to: 5, assigned_to_username: "bea" })])
        const asked = serveTask({ assigned_to: 5, assigned_to_username: "bea" })
        const user = userEvent.setup()
        renderPage()

        const button = await screen.findByRole("button", { name: /^Details/ })
        expect(button).toHaveAttribute("aria-expanded", "false")
        await user.click(button)
        const detail = await loadedDetail()
        expect(button).toHaveAttribute("aria-expanded", "true")
        expect(button).toHaveAttribute("aria-controls", detail.id)
        expect(asked).toEqual(["41"])

        const text = detail.textContent ?? ""
        expect(text).toContain("REVIEWER_MESSAGE the rate constant is far above the collision limit")
        expect(text).toContain("kinetics.a")
        expect(text).toContain("REVIEWER_ACTION re-check the A factor units")
        expect(text).toContain("kinetics")
        expect(text).toContain("found in the review that raised the task")
        expect(text).toContain("screened: needs attention")
        expect(text).toContain("2026-09-14 10:00 UTC")
        expect(text).toContain("2026-09-15 11:45 UTC")
        expect(text).toContain("bea")
        expect(within(detail).getByRole("link", { name: /Open this submission's machine review/ })).toHaveAttribute(
            "href",
            `/admin/machine-review-inspection?submission=${fx.SUBMISSION_ID}`,
        )
    })

    it("says so when no stored review still holds the finding", async () => {
        meIs(admin)
        queueIs([fx.curatorTask()])
        serveTask({ finding: null, finding_match: "not_found", finding_audit_event_ids: [] })
        const user = userEvent.setup()
        renderPage()
        await user.click(await screen.findByRole("button", { name: /^Details/ }))
        expect(await screen.findByText("No stored review of this submission still contains this finding.")).toBeInTheDocument()
    })

    it("notes a finding found in another review of the same submission", async () => {
        meIs(admin)
        queueIs([fx.curatorTask()])
        serveTask({ finding_match: "submission_audit_events" })
        const user = userEvent.setup()
        renderPage()
        await user.click(await screen.findByRole("button", { name: /^Details/ }))
        expect(await screen.findByText(/found in another review of the same submission/)).toBeInTheDocument()
    })

    it("a closed task shows how it was settled, by whom and when", async () => {
        meIs(admin)
        const closed = {
            workflow_state: "dismissed_machine_finding",
            resolution_note: "RESOLUTION_NOTE the units were fine",
            resolved_by: 5,
            resolved_by_username: "bea",
            resolved_at: "2026-09-16T08:05:00Z",
        }
        queueIs([fx.curatorTask(closed)])
        serveTask(closed)
        const user = userEvent.setup()
        renderPage("/admin/curator-queue?state=closed")
        await user.click(await screen.findByRole("button", { name: /^Details/ }))
        const detail = await loadedDetail()
        expect(detail.textContent).toContain("dismissed")
        expect(detail.textContent).toContain("RESOLUTION_NOTE the units were fine")
        expect(detail.textContent).toContain("bea")
        expect(detail.textContent).toContain("2026-09-16 08:05 UTC")
    })

    it("shows no row id in words, and the submission id only in the link", async () => {
        meIs(admin)
        queueIs([fx.curatorTask()])
        serveTask()
        const user = userEvent.setup()
        renderPage()
        await user.click(await screen.findByRole("button", { name: /^Details/ }))
        await loadedDetail()
        const text = document.body.textContent ?? ""
        for (const id of [fx.SUBMISSION_ID, fx.KINETICS_RECORD_ID, 7001]) expect(text).not.toContain(String(id))
        // The submission filter's own option carries the id as its value; the link is the only other place.
        const carriers = Array.from(document.body.querySelectorAll("*")).filter(
            (el) =>
                el.tagName !== "OPTION" &&
                Array.from(el.attributes).some((a) => a.value.includes(String(fx.SUBMISSION_ID))),
        )
        expect(carriers).toHaveLength(1)
        expect(carriers[0].tagName).toBe("A")
    })

    it("a detail that will not load says so and leaves the row alone", async () => {
        meIs(admin)
        queueIs([fx.curatorTask()])
        server.use(http.get(`${QUEUE}/:id`, () => HttpResponse.json({ detail: "boom" }, { status: 500 })))
        const user = userEvent.setup()
        renderPage()
        await user.click(await screen.findByRole("button", { name: /^Details/ }))
        expect(await screen.findByText("Could not load this task's details.")).toBeInTheDocument()
        expect(screen.getByRole("table")).toBeInTheDocument()
    })
})

describe("assigning a task", () => {
    it("posts the chosen admin, then shows the new assignee", async () => {
        meIs(admin)
        let assignee: string | null = null
        server.use(
            http.get(QUEUE, () =>
                HttpResponse.json({
                    items: [fx.curatorTask(assignee ? { assigned_to: 5, assigned_to_username: assignee } : {})],
                    total: 1,
                    skip: 0,
                    limit: 50,
                }),
            ),
        )
        serveTask()
        const posted: unknown[] = []
        server.use(
            http.post(`${QUEUE}/41/assign`, async ({ request }) => {
                posted.push(await request.json())
                assignee = "bea"
                return HttpResponse.json(fx.curatorTask({ assigned_to: 5, assigned_to_username: "bea" }))
            }),
        )
        const user = userEvent.setup()
        renderPage()
        await user.click(await screen.findByRole("button", { name: /^Details/ }))
        await user.selectOptions(await screen.findByLabelText("Assign this task to"), "5")
        await user.click(screen.getByRole("button", { name: "Save assignee" }))

        await waitFor(() => expect(posted).toEqual([{ assignee_id: 5 }]))
        await waitFor(() => expect(bodyRows()[0].join(" ")).toContain("bea"))
    })

    it("unassigning posts null", async () => {
        meIs(admin)
        queueIs([fx.curatorTask({ assigned_to: 5, assigned_to_username: "bea" })])
        serveTask({ assigned_to: 5, assigned_to_username: "bea" })
        const posted: unknown[] = []
        server.use(
            http.post(`${QUEUE}/41/assign`, async ({ request }) => {
                posted.push(await request.json())
                return HttpResponse.json(fx.curatorTask())
            }),
        )
        const user = userEvent.setup()
        renderPage()
        await user.click(await screen.findByRole("button", { name: /^Details/ }))
        await user.selectOptions(await screen.findByLabelText("Assign this task to"), "")
        await user.click(screen.getByRole("button", { name: "Save assignee" }))
        await waitFor(() => expect(posted).toEqual([{ assignee_id: null }]))
    })

    it("a closed task offers no assignment", async () => {
        meIs(admin)
        queueIs([fx.curatorTask({ workflow_state: "resolved_no_action" })])
        serveTask({ workflow_state: "resolved_no_action" })
        const user = userEvent.setup()
        renderPage("/admin/curator-queue?state=closed")
        await user.click(await screen.findByRole("button", { name: /^Details/ }))
        await loadedDetail()
        expect(screen.queryByLabelText("Assign this task to")).toBeNull()
    })

    it("each row keeps its own choice", async () => {
        meIs(admin)
        queueIs([fx.curatorTask({ id: 41 }), fx.curatorTask({ id: 42, record_type: "calculation", record_public_ref: "calc_other" })])
        serveTask()
        const user = userEvent.setup()
        renderPage()
        const buttons = await screen.findAllByRole("button", { name: /^Details/ })
        await user.click(buttons[0])
        await user.selectOptions(await screen.findByLabelText("Assign this task to"), "5")
        await user.click(screen.getAllByRole("button", { name: /^Details/ })[1])
        await waitFor(() => expect(screen.getAllByLabelText("Assign this task to")).toHaveLength(2))
        const selects = screen.getAllByLabelText("Assign this task to")
        expect(selects[0]).toHaveValue("5")
        expect(selects[1]).toHaveValue("")
    })
})

describe("reopening a task", () => {
    it("asks for the target state and whether to clear the assignee", async () => {
        meIs(admin)
        queueIs([fx.curatorTask({ workflow_state: "resolved_no_action", assigned_to: 5, assigned_to_username: "bea" })])
        const posted: unknown[] = []
        server.use(
            http.post(`${QUEUE}/41/reopen`, async ({ request }) => {
                posted.push(await request.json())
                return HttpResponse.json(fx.curatorTask())
            }),
        )
        const user = userEvent.setup()
        renderPage("/admin/curator-queue?state=closed")
        const open = await screen.findByRole("button", { name: /^Reopen…/ })
        expect(open).toHaveAttribute("aria-expanded", "false")
        await user.click(open)
        expect(open).toHaveAttribute("aria-expanded", "true")

        const target = screen.getByLabelText("Reopen as")
        expect(target).toHaveValue("needs_curator_review")
        await user.selectOptions(target, "untriaged")
        await user.click(screen.getByLabelText("Also clear the assignee"))
        await user.click(screen.getByRole("button", { name: "Reopen task" }))
        await waitFor(() => expect(posted).toEqual([{ target_state: "untriaged", clear_assignment: true }]))
    })

    it("the default keeps the assignee and reopens as needs review", async () => {
        meIs(admin)
        queueIs([fx.curatorTask({ workflow_state: "resolved_no_action" })])
        const posted: unknown[] = []
        server.use(
            http.post(`${QUEUE}/41/reopen`, async ({ request }) => {
                posted.push(await request.json())
                return HttpResponse.json(fx.curatorTask())
            }),
        )
        const user = userEvent.setup()
        renderPage("/admin/curator-queue?state=closed")
        await user.click(await screen.findByRole("button", { name: /^Reopen…/ }))
        await user.click(screen.getByRole("button", { name: "Reopen task" }))
        await waitFor(() => expect(posted).toEqual([{ target_state: "needs_curator_review", clear_assignment: false }]))
    })

    it("drafts do not leak between rows", async () => {
        meIs(admin)
        queueIs([
            fx.curatorTask({ id: 41, workflow_state: "resolved_no_action" }),
            fx.curatorTask({ id: 42, workflow_state: "resolved_no_action", record_public_ref: "kin_other" }),
        ])
        const user = userEvent.setup()
        renderPage("/admin/curator-queue?state=closed")
        const opens = await screen.findAllByRole("button", { name: /^Reopen…/ })
        await user.click(opens[0])
        await user.click(screen.getByLabelText("Also clear the assignee"))
        await user.click(screen.getAllByRole("button", { name: /^Reopen…/ })[1])
        // Only one form is open at a time, and the new one starts from its defaults.
        expect(screen.getAllByLabelText("Also clear the assignee")).toHaveLength(1)
        expect(screen.getByLabelText("Also clear the assignee")).not.toBeChecked()
    })
})

describe("reading the view and acting without losing the place", () => {
    it("treats a fractional offset in the address as the first page", async () => {
        meIs(admin)
        const seen: string[] = []
        server.use(
            http.get(QUEUE, ({ request }) => {
                seen.push(new URL(request.url).searchParams.get("offset") ?? "")
                return HttpResponse.json({ items: [task()], total: 1, skip: 0, limit: 50 })
            }),
        )
        renderPage("/admin/curator-queue?offset=1.5")
        await screen.findByRole("table")
        expect(seen).toEqual(["0"])
    })

    it("names the record in every row button, so a list of buttons says which is which", async () => {
        meIs(admin)
        queueIs([task()])
        renderPage()
        await screen.findByRole("table")
        for (const verb of ["Details", "Start review", "Close…"]) {
            expect(screen.getByRole("button", { name: `${verb} for spc_vu7cuk4s37szxaudjpf355tqda` })).toBeInTheDocument()
        }
    })

    it("names a ref-less record's buttons by its kind and where it is shown", async () => {
        meIs(admin)
        const refless = {
            id: 43,
            record_type: "applied_energy_correction",
            record_public_ref: null,
            container_type: "species_entry",
            container_ref: "spe_abc",
        }
        queueIs([task(refless)])
        serveTask(refless)
        renderPage()
        await screen.findByRole("table")
        for (const verb of ["Details", "Close…"]) {
            expect(
                screen.getByRole("button", { name: `${verb} for applied energy correction on spe_abc` }),
            ).toBeInTheDocument()
        }
        await userEvent.click(screen.getByRole("button", { name: "Details for applied energy correction on spe_abc" }))
        expect(
            await screen.findByRole("region", { name: "Details for applied energy correction on spe_abc" }),
        ).toBeInTheDocument()
    })

    it("says the linked task is not in this view, and offers closed tasks", async () => {
        meIs(admin)
        queueIs([])
        serveMissingTask()
        renderPage("/admin/curator-queue?task=999")
        await screen.findByText(/The linked task is not in this view/)
        expect(screen.getByRole("link", { name: "Include closed tasks" })).toHaveAttribute("href", "/admin/curator-queue?state=all")
    })

    it.each(["all", "closed"])("does not offer closed tasks when the state filter is %s", async (state) => {
        meIs(admin)
        queueIs([])
        serveMissingTask()
        renderPage(`/admin/curator-queue?state=${state}&task=999`)
        await screen.findByText(/The linked task is not in this view/)
        expect(screen.queryByRole("link", { name: "Include closed tasks" })).toBeNull()
        expect(screen.queryByText(/Closed tasks are hidden/)).toBeNull()
    })

    it("keeps the count's live region mounted across a filter change", async () => {
        meIs(admin)
        queueIs([task()])
        renderPage()
        const region = (await screen.findByText(/^Showing 1–1 of 1 tasks/)).closest("[role=status]") as HTMLElement
        const user = userEvent.setup()
        await user.selectOptions(screen.getByLabelText("State"), "all")
        await waitFor(() => expect(region).toHaveTextContent("Showing 1–1 of 1 tasks"))
        expect(region.isConnected).toBe(true)
    })

    it("opens the close form in a full-width row, not in the Action cell", async () => {
        meIs(admin)
        queueIs([task()])
        renderPage()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /^Close…/ }))
        const form = document.getElementById("resolve-form-41") as HTMLElement
        const cell = form.closest("td") as HTMLElement
        expect(cell.getAttribute("colspan")).toBe("7")
    })

    it("moves focus to the next row when the row acted on leaves the view", async () => {
        meIs(admin)
        queueIs([task(), otherTask()])
        server.use(
            http.post(`${QUEUE}/41/resolve`, () => {
                server.use(
                    http.get(QUEUE, () => HttpResponse.json({ items: [otherTask()], total: 1, skip: 0, limit: 50 })),
                )
                return HttpResponse.json(task({ workflow_state: "resolved_no_action" }))
            }),
        )
        renderPage()
        const user = userEvent.setup()
        const closers = await screen.findAllByRole("button", { name: /^Close…/ })
        await user.click(closers[0])
        await user.type(screen.getByLabelText(/Why/), "dealt with")
        await user.click(screen.getByRole("button", { name: "Close task" }))
        await waitFor(() => expect(document.getElementById("task-details-btn-42")).toHaveFocus())
    })
})

describe("records resting on a withdrawn source", () => {
    const curator = { ...admin, id: 3, username: "cora", role: "curator" }
    const heading = () => screen.findByRole("heading", { name: "Records resting on a withdrawn source" })

    it("lists the open tasks for an admin, beside the machine findings", async () => {
        meIs(admin)
        queueIs([])
        server.use(http.get(SOURCE_TASKS, () => HttpResponse.json(taskPage([sourceTask()]))))
        renderPage()
        await heading()
        expect(await screen.findByRole("link", { name: CALC_REF })).toBeInTheDocument()
        expect(screen.getByRole("heading", { name: "Machine findings", level: 1 })).toBeInTheDocument()
    })

    it("puts the source tasks after the findings, so the findings filters stay under their own heading", async () => {
        meIs(admin)
        queueIs([])
        server.use(http.get(SOURCE_TASKS, () => HttpResponse.json(taskPage([sourceTask()]))))
        renderPage()
        const tasks = await heading()
        const filters = screen.getByLabelText("State")
        expect(filters.compareDocumentPosition(tasks) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
        expect(tasks.closest("section")?.contains(filters)).toBe(false)
    })

    it("shows the empty sentence for an admin when no task is open", async () => {
        meIs(admin)
        queueIs([])
        renderPage()
        await heading()
        expect(await screen.findByText(/No record rests on a withdrawn source/i)).toBeInTheDocument()
    })

    it("lets a curator in to the source tasks only, and never reads the machine findings", async () => {
        meIs(curator)
        server.use(http.get(SOURCE_TASKS, () => HttpResponse.json(taskPage([sourceTask()]))))
        const requested: string[] = []
        server.events.on("request:start", ({ request }) => requested.push(new URL(request.url).pathname))
        renderPage()
        await heading()
        expect(await screen.findByRole("link", { name: CALC_REF })).toBeInTheDocument()
        expect(screen.queryByRole("heading", { name: "Machine findings" })).toBeNull()
        expect(requested.filter((path) => path.includes("machine-review"))).toEqual([])
    })

    it("tells a plain user the queue is not theirs and never reads the source tasks", async () => {
        meIs(plainUser)
        const requested: string[] = []
        server.events.on("request:start", ({ request }) => requested.push(new URL(request.url).pathname))
        renderPage()
        expect(await screen.findByRole("alert")).toHaveTextContent(/for administrators/i)
        expect(screen.queryByRole("heading", { name: "Records resting on a withdrawn source" })).toBeNull()
        expect(requested.filter((path) => path.includes("record-source-tasks"))).toEqual([])
    })

    it("resolves a task from the page", async () => {
        meIs(admin)
        queueIs([])
        let items = [sourceTask()]
        let body: unknown = null
        server.use(
            http.get(SOURCE_TASKS, () => HttpResponse.json(taskPage(items))),
            http.post(`${SOURCE_TASKS}/:ref/resolve`, async ({ request }) => {
                body = await request.json()
                items = []
                return HttpResponse.json(sourceTask({ state: "resolved" }))
            }),
        )
        renderPage()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: "Resolve…" }))
        await user.click(screen.getByRole("radio", { name: /The record is affected/ }))
        await user.click(screen.getByRole("button", { name: "Resolve task" }))
        await waitFor(() => expect(body).toEqual({ outcome: "affected" }))
        expect(await screen.findByText(/No record rests on a withdrawn source/i)).toBeInTheDocument()
    })

    it("shows no integer id", async () => {
        meIs(admin)
        queueIs([])
        server.use(http.get(SOURCE_TASKS, () => HttpResponse.json(taskPage([sourceTask()]))))
        renderPage()
        await screen.findByRole("link", { name: CALC_REF })
        const section = screen.getByRole("heading", { name: "Records resting on a withdrawn source" }).closest("section") as HTMLElement
        expect(section.innerHTML).not.toMatch(/\b\d{5,}\b/)
    })
})
