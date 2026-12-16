import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import AccountRequestsPage from "./AccountRequestsPage"
import { AuthProvider } from "../components/AuthProvider"
import { expectNoAxeViolations } from "../test/axe"
import { recordWebStorage } from "../test/recordingStorage"
import { expectPlanted, plantSentinels } from "../test/depositorSentinel"
import {
    TOKEN, adminGroup, adminMe, adminRequest, approveResponse, curatorMe, inviteIssued, page, proposalRequest,
    notFound, refusal, userMe,
} from "../test/accountRequestFixtures"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup(); vi.unstubAllGlobals() })
afterAll(() => server.close())

type Row = Record<string, unknown>
type Calls = { approve: { ref: string; body: Record<string, unknown> }[]; decline: { ref: string; body: Record<string, unknown> }[]; reissue: string[]; revoke: string[]; queueReads: string[]; adminReads: number }

/** A queue that remembers: approving moves a row out of `pending`, so the refetch shows what the server would. */
function backend(options: {
    me?: Row | null
    pending?: Row[]
    approved?: Row[]
    declined?: Row[]
    groups?: Row[]
    approve?: (ref: string) => Response | undefined
    /** The link each approval hands back, when a test needs them told apart. */
    approvedAs?: (ref: string) => Record<string, unknown>
    decline?: (ref: string) => Response | undefined
    reissue?: (username: string) => Response | undefined
    revoke?: (username: string) => Response | undefined
    /** A request refused as already decided or gone is no longer pending, as the server has it. */
    leavesOnRefusal?: boolean
} = {}) {
    const rows: Record<string, Row[]> = {
        pending: options.pending ?? [adminRequest()],
        approved: options.approved ?? [],
        declined: options.declined ?? [],
    }
    const calls: Calls = { approve: [], decline: [], reissue: [], revoke: [], queueReads: [], adminReads: 0 }
    const groups = options.groups ?? [adminGroup(), adminGroup({ group_ref: "grp_blue", name: "Blue group", member_count: 0 })]
    server.use(
        http.get("/api/v1/auth/me", () =>
            options.me === null ? new HttpResponse(null, { status: 401 }) : HttpResponse.json(options.me ?? adminMe)),
        http.get("/api/v1/admin/account-requests", ({ request }) => {
            calls.adminReads += 1
            const status = new URL(request.url).searchParams.get("status") ?? "pending"
            calls.queueReads.push(status)
            return HttpResponse.json(page(rows[status] ?? []))
        }),
        http.get("/api/v1/admin/groups", ({ request }) => {
            calls.adminReads += 1
            const status = new URL(request.url).searchParams.get("status")
            const items = status ? groups.filter((g) => g.status === status) : groups
            return HttpResponse.json(page(items, { limit: 200 }))
        }),
        http.post("/api/v1/admin/account-requests/:ref/approve", async ({ params, request }) => {
            const ref = String(params.ref)
            calls.approve.push({ ref, body: (await request.json()) as Record<string, unknown> })
            const refused = options.approve?.(ref)
            if (refused) {
                if (options.leavesOnRefusal) rows.pending = rows.pending.filter((r) => r.request_ref !== ref)
                return refused
            }
            const moved = rows.pending.find((r) => r.request_ref === ref)
            rows.pending = rows.pending.filter((r) => r.request_ref !== ref)
            if (moved) rows.approved.push({ ...moved, status: "approved", created_username: String(moved.requested_username), invite_status: "live" })
            return HttpResponse.json(approveResponse({ request_ref: ref, ...options.approvedAs?.(ref) }), { status: 201, headers: { "Cache-Control": "no-store" } })
        }),
        http.post("/api/v1/admin/account-requests/:ref/decline", async ({ params, request }) => {
            const ref = String(params.ref)
            calls.decline.push({ ref, body: (await request.json()) as Record<string, unknown> })
            const refused = options.decline?.(ref)
            if (refused) {
                if (options.leavesOnRefusal) rows.pending = rows.pending.filter((r) => r.request_ref !== ref)
                return refused
            }
            rows.pending = rows.pending.filter((r) => r.request_ref !== ref)
            return HttpResponse.json({ request_ref: ref, status: "declined" })
        }),
        http.post("/api/v1/admin/accounts/:username/invite", ({ params }) => {
            const username = String(params.username)
            calls.reissue.push(username)
            return options.reissue?.(username) ?? HttpResponse.json(inviteIssued({ username }), { status: 201 })
        }),
        http.delete("/api/v1/admin/accounts/:username/invite", ({ params }) => {
            const username = String(params.username)
            calls.revoke.push(username)
            return options.revoke?.(username) ?? new HttpResponse(null, { status: 204 })
        }),
    )
    return { rows, calls }
}

function renderPage(search = "") {
    return render(
        <AuthProvider>
            <MemoryRouter initialEntries={[`/admin/account-requests${search}`]}>
                <Routes>
                    <Route path="/admin/account-requests" element={<AccountRequestsPage />} />
                    <Route path="/login" element={<div>Login page</div>} />
                </Routes>
            </MemoryRouter>
        </AuthProvider>,
    )
}

// A card is found by the reference it prints under its heading; the heading itself says when it was submitted.
const cardOf = (ref: string) => screen.queryByText(ref, { selector: ".queue-ref code" })?.closest("article") ?? null
const card = (ref: string) => waitFor(() => {
    const found = cardOf(ref)
    if (found === null) throw new Error(`no card for ${ref}`)
    return found
})

describe("who can open the queue", () => {
    it("sends a signed-out visitor to sign-in, and asks the archive for nothing", async () => {
        const { calls } = backend({ me: null })
        renderPage()
        expect(await screen.findByText("Login page")).toBeInTheDocument()
        expect(calls.adminReads).toBe(0)
    })

    it.each([["a user", userMe], ["a curator", curatorMe]])("tells %s the area is for administrators and requests nothing from /admin", async (_who, me) => {
        const { calls } = backend({ me })
        renderPage()
        expect(await screen.findByRole("alert")).toHaveTextContent(/for administrators/i)
        expect(screen.queryByRole("article")).not.toBeInTheDocument()
        // Handlers exist for every admin read, so a request would be counted; none may have been made.
        expect(calls.adminReads).toBe(0)
    })

    it("does not render an outage as 'you are not an administrator'", async () => {
        server.use(http.get("/api/v1/auth/me", () => HttpResponse.json({ detail: "boom" }, { status: 500 })))
        renderPage()
        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent(/could not reach the archive/i)
        expect(alert).not.toHaveTextContent(/administrators/i)
    })
})

describe("the pending list", () => {
    it("shows each request's details, with everything the requester typed under a label that says so", async () => {
        const planted = plantSentinels(
            adminRequest({ orcid: "0000-0002-1825-0097", affiliation: "x", message: "x", requested_group: null, proposed_group_name: "x" }),
            ["requested_username", "full_name", "email", "orcid", "affiliation", "message", "proposed_group_name"],
        )
        expectPlanted(planted)
        backend({ pending: [planted.value] })
        renderPage()

        const article = await card("areq_one")
        for (const sentinel of planted.planted) {
            const value = within(article).getByText(sentinel)
            const term = value.closest("dd")?.previousElementSibling
            expect(term?.tagName, `${sentinel} is not in a dd`).toBe("DT")
            expect(term?.textContent, `${sentinel} label`).toMatch(/as typed|claimed/i)
        }
        expect(within(article).getByText(planted.byKey.orcid[0]).closest("dd")?.previousElementSibling).toHaveTextContent(/not verified/i)
        expect(within(article).queryByRole("link")).not.toBeInTheDocument()
        expect(within(article).getByText("2026-02-01", { selector: "dd" })).toBeInTheDocument()
    })

    it("names the group a request chose from the list, in the list's own wording", async () => {
        backend()
        renderPage()
        const article = await card("areq_one")
        expect(within(article).getByText("Green group")).toBeInTheDocument()
    })

    it("shows the checks against existing accounts and earlier requests in the archive's own words", async () => {
        backend({
            pending: [adminRequest({
                submit_count: 3,
                email_matches_existing_account: true,
                orcid_matches_existing_account: true,
                orcid_matches_other_request: true,
                username_matches_existing_account: true,
                prior_requests: [{ request_ref: "areq_old", status: "declined", decided_at: "2026-01-02T00:00:00" }],
            })],
        })
        renderPage()
        const article = await card("areq_one")
        expect(within(article).getByText(/account already uses this email address/i)).toBeInTheDocument()
        expect(within(article).getByText(/account already records this ORCID iD/i)).toBeInTheDocument()
        expect(within(article).getByText(/another request carries the same ORCID iD/i)).toBeInTheDocument()
        expect(within(article).getByText(/account already has the requested username/i)).toBeInTheDocument()
        expect(within(article).getByText(/earlier request from the same address or ORCID iD was declined on 2026-01-02/i)).toBeInTheDocument()
        expect(within(article).queryByText(/areq_old/)).not.toBeInTheDocument()
        expect(within(article).getByText(/submitted 3 times/i)).toBeInTheDocument()
    })

    it("says personal fields were cleared for a purged record", async () => {
        backend({ declined: [adminRequest({
            status: "declined", personal_data_purged: true, full_name: null, email: null, requested_username: null,
            requested_group: null, decided_at: "2026-02-02T00:00:00", decided_by_username: "boss",
        })] })
        renderPage("?status=declined")
        const article = await card("areq_one")
        expect(within(article).getByText(/personal fields cleared/i)).toBeInTheDocument()
    })

    it("says so when nothing is waiting", async () => {
        backend({ pending: [] })
        renderPage()
        expect(await screen.findByText(/no pending requests/i)).toBeInTheDocument()
    })
})

describe("approving", () => {
    it("sends use_requested for a request that named a group, then shows the invite link once", async () => {
        const { calls } = backend()
        const user = userEvent.setup()
        renderPage()

        const article = await card("areq_one")
        await user.click(within(article).getByRole("button", { name: "Approve" }))
        await user.click(within(article).getByRole("button", { name: "Approve and create account" }))

        const reveal = await screen.findByRole("region", { name: /invite link/i })
        expect(calls.approve).toEqual([{ ref: "areq_one", body: { group_action: "use_requested" } }])
        expect(within(reveal).getByText(`${window.location.origin}/invite#${TOKEN}`)).toBeInTheDocument()
        expect(within(reveal).getByRole("button", { name: /copy invite link/i })).toBeInTheDocument()
        expect(reveal).toHaveTextContent(/shown once/i)
        expect(reveal).toHaveTextContent(/only way/i)
        expect(reveal).toHaveTextContent(/does not send email/i)
        expect(reveal).toHaveTextContent(/do not open it yourself/i)
        // The approved request has left the pending list.
        await waitFor(() => expect(cardOf("areq_one")).not.toBeInTheDocument())
    })

    it("forgets the token on dismiss, on a tab change and on unmount, and never stores it", async () => {
        backend()
        const storage = recordWebStorage()
        const user = userEvent.setup()
        const first = renderPage()
        await user.click(within(await card("areq_one")).getByRole("button", { name: "Approve" }))
        await user.click(screen.getByRole("button", { name: "Approve and create account" }))
        await screen.findByRole("region", { name: /invite link/i })
        storage.expectNeverStored(TOKEN)

        await user.click(screen.getByRole("button", { name: "Hide this link" }))
        expect(document.body.textContent).not.toContain(TOKEN)

        // Again, then leave through the tabs.
        first.unmount()
        backend({ pending: [adminRequest({ request_ref: "areq_x" })] })
        const second = renderPage()
        await user.click(within(await card("areq_x")).getByRole("button", { name: "Approve" }))
        await user.click(screen.getByRole("button", { name: "Approve and create account" }))
        await screen.findByRole("region", { name: /invite link/i })
        await user.click(screen.getByRole("link", { name: "Approved" }))
        await waitFor(() => expect(screen.queryByRole("region", { name: /invite link/i })).not.toBeInTheDocument())
        expect(document.body.textContent).not.toContain(TOKEN)

        // And a remount starts clean.
        second.unmount()
        backend()
        renderPage()
        await card("areq_one")
        expect(document.body.textContent).not.toContain(TOKEN)
    })

    it("announces a refusal about the group the requester chose, which has no control of its own", async () => {
        backend({ approve: () => refusal(409, "group_not_active", "The group is no longer active.") })
        const user = userEvent.setup()
        renderPage()
        await user.click(within(await card("areq_one")).getByRole("button", { name: "Approve" }))
        await user.click(screen.getByRole("button", { name: "Approve and create account" }))
        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent("The group is no longer active.")
        expect(screen.getByRole("form", { name: "Approve request areq_one" })).toContainElement(alert)
    })

    describe("a request that proposed a group", () => {
        async function openApprove(user: ReturnType<typeof userEvent.setup>) {
            const article = await card("areq_two")
            await user.click(within(article).getByRole("button", { name: "Approve" }))
            return article
        }

        it("accept sends accept_proposed with the edited name", async () => {
            const { calls } = backend({ pending: [proposalRequest()] })
            const user = userEvent.setup()
            renderPage()
            await openApprove(user)
            await user.click(screen.getByRole("radio", { name: "Accept the proposal as a new group" }))
            await user.type(screen.getByLabelText(/^Name for the new group/), "Blue Group Edited")
            await user.click(screen.getByRole("button", { name: "Approve and create account" }))
            await screen.findByRole("region", { name: /invite link/i })
            expect(calls.approve[0].body).toEqual({ group_action: "accept_proposed", accepted_name: "Blue Group Edited" })
        })

        it("accept without an edited name sends no accepted_name", async () => {
            const { calls } = backend({ pending: [proposalRequest()] })
            const user = userEvent.setup()
            renderPage()
            await openApprove(user)
            await user.click(screen.getByRole("radio", { name: "Accept the proposal as a new group" }))
            await user.click(screen.getByRole("button", { name: "Approve and create account" }))
            await screen.findByRole("region", { name: /invite link/i })
            expect(calls.approve[0].body).toEqual({ group_action: "accept_proposed" })
        })

        it("merge cannot be submitted without a group, and sends merge_proposed with the chosen one", async () => {
            const { calls } = backend({ pending: [proposalRequest()] })
            const user = userEvent.setup()
            renderPage()
            await openApprove(user)
            await user.click(screen.getByRole("radio", { name: "Merge into an existing group" }))
            const submit = screen.getByRole("button", { name: "Approve and create account" })
            // The button stays live; asking with no group chosen says what is missing and sends nothing.
            await user.click(submit)
            const select = screen.getByLabelText("Merge into")
            expect(select).toHaveAccessibleDescription("Choose a group to merge into.")
            expect(select).toHaveFocus()
            expect(calls.approve).toEqual([])
            await user.selectOptions(select, "Blue group")
            expect(select).not.toHaveAttribute("aria-invalid")
            await user.click(submit)
            await screen.findByRole("region", { name: /invite link/i })
            expect(calls.approve[0].body).toEqual({ group_action: "merge_proposed", group_ref: "grp_blue" })
        })

        it("decline_proposed sends the other groups as extras", async () => {
            const { calls } = backend({ pending: [proposalRequest()] })
            const user = userEvent.setup()
            renderPage()
            await openApprove(user)
            await user.click(screen.getByRole("radio", { name: "Decline the proposal" }))
            await user.click(screen.getByRole("checkbox", { name: "Green group" }))
            await user.click(screen.getByRole("button", { name: "Approve and create account" }))
            await screen.findByRole("region", { name: /invite link/i })
            expect(calls.approve[0].body).toEqual({ group_action: "decline_proposed", extra_group_refs: ["grp_green"] })
        })

        it("the proposal's name shows as typed by the requester", async () => {
            backend({ pending: [proposalRequest()] })
            renderPage()
            const article = await card("areq_two")
            expect(within(article).getByText("Blue group").closest("dd")?.previousElementSibling).toHaveTextContent(/proposed group \(as typed\)/i)
        })
    })

    it("sends a username override only when one is typed", async () => {
        const { calls } = backend()
        const user = userEvent.setup()
        renderPage()
        await user.click(within(await card("areq_one")).getByRole("button", { name: "Approve" }))
        await user.type(screen.getByLabelText(/^Username/), "other.name")
        await user.click(screen.getByRole("button", { name: "Approve and create account" }))
        await screen.findByRole("region", { name: /invite link/i })
        expect(calls.approve[0].body).toEqual({ group_action: "use_requested", username: "other.name" })
    })

    describe("refusals", () => {
        async function approveWith(answer: () => Response, request: Row = adminRequest(), leavesOnRefusal = false) {
            const view = backend({ pending: [request], approve: () => answer(), leavesOnRefusal })
            const user = userEvent.setup()
            renderPage()
            const article = await card(String(request.request_ref))
            await user.click(within(article).getByRole("button", { name: "Approve" }))
            return { ...view, user, article }
        }
        const submit = (user: ReturnType<typeof userEvent.setup>) =>
            user.click(screen.getByRole("button", { name: "Approve and create account" }))

        it("409 username_taken goes on the username field and the request stays pending", async () => {
            const { user } = await approveWith(() => refusal(409, "username_taken", "That username is already in use."))
            await submit(user)
            const field = await screen.findByLabelText(/^Username/)
            await waitFor(() => expect(field).toHaveAttribute("aria-invalid", "true"))
            expect(field).toHaveAccessibleDescription(/That username is already in use/)
            // Focus is on the control the refusal named, so the sentence is read to someone who cannot see it.
            expect(field).toHaveFocus()
            expect(cardOf("areq_one")).toBeInTheDocument()
            expect(screen.queryByRole("region", { name: /invite link/i })).not.toBeInTheDocument()
        })

        it.each([
            ["email_taken", "That email address is already in use."],
            ["orcid_taken", "That ORCID iD is already in use."],
            ["unique_conflict", "Username, email or ORCID iD already in use."],
        ])("409 %s shows at form level", async (code, sentence) => {
            const { user } = await approveWith(() => refusal(409, code, sentence))
            await submit(user)
            const alert = await screen.findByRole("alert")
            expect(alert).toHaveTextContent(sentence)
            expect(cardOf("areq_one")).toBeInTheDocument()
        })

        it("409 group_name_taken goes on the accepted name", async () => {
            const { user } = await approveWith(
                () => refusal(409, "group_name_taken", "A group with this name exists; names are compared ignoring case."),
                proposalRequest(),
            )
            await user.click(screen.getByRole("radio", { name: "Accept the proposal as a new group" }))
            await submit(user)
            const field = await screen.findByLabelText(/^Name for the new group/)
            await waitFor(() => expect(field).toHaveAttribute("aria-invalid", "true"))
            expect(field).toHaveAccessibleDescription(/A group with this name exists/)
        })

        it.each([
            ["409 group_not_active", () => refusal(409, "group_not_active", "The group is retired, not active.")],
            ["404 group_not_found", () => notFound("group_not_found", "group not found (group_ref='grp_blue')")],
        ])("%s goes on the group choice", async (_name, answer) => {
            const { user } = await approveWith(answer, proposalRequest())
            await user.click(screen.getByRole("radio", { name: "Merge into an existing group" }))
            await user.selectOptions(screen.getByLabelText("Merge into"), "Blue group")
            await submit(user)
            const select = await screen.findByLabelText("Merge into")
            await waitFor(() => expect(select).toHaveAttribute("aria-invalid", "true"))
            expect(select).toHaveAccessibleDescription(/retired|not on the list any more/)
        })

        it.each([
            ["account_request_group_action_invalid", "This request named an existing group; use use_requested."],
            ["account_request_group_required", "An account needs at least one group."],
        ])("422 %s goes on the group fieldset", async (code, sentence) => {
            const { user } = await approveWith(() => refusal(422, code, sentence), proposalRequest())
            await user.click(screen.getByRole("radio", { name: "Decline the proposal" }))
            await submit(user)
            const fieldset = await screen.findByRole("radiogroup", { name: "Answer to the proposed group" })
            await waitFor(() => expect(fieldset).toHaveAttribute("aria-invalid", "true"))
            expect(fieldset).toHaveAccessibleDescription(sentence)
        })

        it.each([
            [409, "account_request_not_pending", "This request has already been decided."],
            [404, "account_request_not_found", "That request no longer exists."],
        ])("%i %s: the request leaves the queue and the page still says why", async (status, code, sentence) => {
            const { user, calls } = await approveWith(() => status === 404
                ? notFound(code, "account request not found (account request_ref='areq_one')")
                : refusal(status, code, "This request has already been decided."), adminRequest(), true)
            const readsBefore = calls.queueReads.length
            await submit(user)
            await waitFor(() => expect(calls.queueReads.length).toBeGreaterThan(readsBefore))
            await waitFor(() => expect(cardOf("areq_one")).not.toBeInTheDocument())
            // The card is gone, so the sentence has to be the page's own polite notice.
            const notice = document.querySelector(".queue-notice")
            expect(notice).toHaveAttribute("role", "status")
            expect(notice).toHaveTextContent(sentence)
            expect(screen.getByText(sentence)).toBeInTheDocument()
        })

        it("422 on a field shows under that field", async () => {
            const { user } = await approveWith(() => HttpResponse.json({
                code: "request_validation_error",
                detail: [{ loc: ["body", "username"], msg: "String should match pattern '^[A-Za-z0-9._-]+$'", type: "string_pattern_mismatch" }],
                context: {},
            }, { status: 422 }))
            await user.type(screen.getByLabelText(/^Username/), "bad name")
            await submit(user)
            const field = await screen.findByLabelText(/^Username/)
            await waitFor(() => expect(field).toHaveAttribute("aria-invalid", "true"))
            expect(field).toHaveAccessibleDescription(/should match pattern/)
        })
    })
})

describe("answering the proposal", () => {
    it("asks for an answer rather than leaving the button dead, and focuses the choice", async () => {
        const { calls } = backend({ pending: [proposalRequest()] })
        const user = userEvent.setup()
        renderPage()
        await user.click(within(await card("areq_two")).getByRole("button", { name: "Approve" }))
        const submit = screen.getByRole("button", { name: "Approve and create account" })
        expect(submit).toBeEnabled()
        await user.click(submit)
        const group = screen.getByRole("radiogroup", { name: "Answer to the proposed group" })
        expect(group).toHaveAccessibleDescription("Choose how to answer the proposed group.")
        expect(within(group).getAllByRole("radio")[0]).toHaveFocus()
        expect(calls.approve).toEqual([])
    })
})

describe("the card", () => {
    it("is headed by when the request was submitted, with the reference as a quiet line below", async () => {
        backend()
        renderPage()
        const article = await card("areq_one")
        expect(within(article).getByRole("heading", { name: "Request submitted 2026-02-01" })).toBeInTheDocument()
        expect(article).toHaveAccessibleName("Request submitted 2026-02-01 Reference areq_one")
        expect(within(article).getByText("areq_one").closest("p")).toHaveClass("queue-ref")
    })

    it("tells two requests from the same day apart by name, on the cards and on their open forms", async () => {
        backend({ pending: [adminRequest({ request_ref: "areq_a" }), adminRequest({ request_ref: "areq_b" })] })
        const user = userEvent.setup()
        renderPage()
        const a = await card("areq_a")
        const b = await card("areq_b")
        expect(a).toHaveAccessibleName("Request submitted 2026-02-01 Reference areq_a")
        expect(b).toHaveAccessibleName("Request submitted 2026-02-01 Reference areq_b")
        await user.click(within(a).getByRole("button", { name: "Approve" }))
        await user.click(within(b).getByRole("button", { name: "Approve" }))
        expect(within(a).getByRole("form")).toHaveAccessibleName("Approve request areq_a")
        expect(within(b).getByRole("form")).toHaveAccessibleName("Approve request areq_b")
        await user.click(within(a).getByRole("button", { name: "Decline" }))
        expect(within(a).getByRole("form", { name: "Decline request areq_a" })).toBeInTheDocument()
    })

    it("shows when a repeated request was last submitted", async () => {
        backend({ pending: [adminRequest({ submit_count: 3, last_submitted_at: "2026-03-09T08:00:00" })] })
        renderPage()
        const article = await card("areq_one")
        expect(within(article).getByText("Last submitted").nextElementSibling).toHaveTextContent("2026-03-09")
    })

    it("does not show a last-submitted date for a request sent once", async () => {
        backend({ pending: [adminRequest({ submit_count: 1, last_submitted_at: "2026-02-01T10:30:00" })] })
        renderPage()
        const article = await card("areq_one")
        expect(within(article).queryByText("Last submitted")).not.toBeInTheDocument()
    })
})

describe("the invite links on screen", () => {
    const two = () => [
        adminRequest({ request_ref: "areq_a", requested_username: "ada.l", created_at: "2026-02-01T10:30:00" }),
        adminRequest({ request_ref: "areq_b", requested_username: "grace", created_at: "2026-02-02T10:30:00" }),
    ]
    const linkAs = (ref: string) => ({ username: ref === "areq_a" ? "ada.l" : "grace", invite: { token: `tckinv_${ref}`, expires_at: "2026-02-15T10:30:00" } })

    async function approve(user: ReturnType<typeof userEvent.setup>, ref: string) {
        const article = await card(ref)
        await user.click(within(article).getByRole("button", { name: "Approve" }))
        await user.click(within(article).getByRole("button", { name: "Approve and create account" }))
    }

    it("takes focus when it appears, so it is read out and found", async () => {
        backend({ pending: two(), approvedAs: linkAs })
        const user = userEvent.setup()
        renderPage()
        await approve(user, "areq_a")
        const reveal = await screen.findByRole("region", { name: "Invite link for ada.l" })
        await waitFor(() => expect(reveal).toHaveFocus())
    })

    it("keeps the first link when a second request is approved, and focuses the new one", async () => {
        backend({ pending: two(), approvedAs: linkAs })
        const user = userEvent.setup()
        renderPage()
        await approve(user, "areq_a")
        await screen.findByRole("region", { name: "Invite link for ada.l" })
        await approve(user, "areq_b")
        const second = await screen.findByRole("region", { name: "Invite link for grace" })
        await waitFor(() => expect(second).toHaveFocus())
        const first = screen.getByRole("region", { name: "Invite link for ada.l" })
        expect(within(first).getByText(`${window.location.origin}/invite#tckinv_areq_a`)).toBeInTheDocument()
        expect(within(second).getByText(`${window.location.origin}/invite#tckinv_areq_b`)).toBeInTheDocument()
    })

    it("hides one link without hiding the other, and puts focus back on the list heading", async () => {
        backend({ pending: two(), approvedAs: linkAs })
        const user = userEvent.setup()
        renderPage()
        await approve(user, "areq_a")
        await screen.findByRole("region", { name: "Invite link for ada.l" })
        await approve(user, "areq_b")
        const second = await screen.findByRole("region", { name: "Invite link for grace" })
        await user.click(within(second).getByRole("button", { name: "Hide this link" }))
        expect(screen.queryByRole("region", { name: "Invite link for grace" })).not.toBeInTheDocument()
        expect(screen.getByRole("region", { name: "Invite link for ada.l" })).toBeInTheDocument()
        expect(screen.getByRole("heading", { name: "Pending requests" })).toHaveFocus()
    })

    it("stays when another request is declined", async () => {
        backend({ pending: two(), approvedAs: linkAs })
        const user = userEvent.setup()
        renderPage()
        await approve(user, "areq_a")
        await screen.findByRole("region", { name: "Invite link for ada.l" })
        await user.click(within(await card("areq_b")).getByRole("button", { name: "Decline" }))
        await user.click(screen.getByRole("button", { name: "Confirm decline" }))
        await waitFor(() => expect(cardOf("areq_b")).not.toBeInTheDocument())
        expect(screen.getByText("Request declined.")).toBeInTheDocument()
        const kept = screen.getByRole("region", { name: "Invite link for ada.l" })
        expect(within(kept).getByText(`${window.location.origin}/invite#tckinv_areq_a`)).toBeInTheDocument()
    })

    it("stays when the link of a different account is revoked, and goes when its own is", async () => {
        const row = (ref: string, username: string) => adminRequest({
            request_ref: ref, status: "approved", created_username: username, invite_status: "live",
        })
        backend({ approved: [row("areq_carl", "carl"), row("areq_mary", "mary")] })
        const user = userEvent.setup()
        renderPage("?status=approved")
        await user.click(within(await card("areq_carl")).getByRole("button", { name: "Issue a new invite link" }))
        await screen.findByRole("region", { name: "Invite link for carl" })
        await user.click(within(await card("areq_mary")).getByRole("button", { name: "Revoke link" }))
        await screen.findByText("Invite link revoked.")
        expect(screen.getByRole("region", { name: "Invite link for carl" })).toBeInTheDocument()

        await user.click(within(await card("areq_carl")).getByRole("button", { name: "Issue a new invite link" }))
        await screen.findByRole("region", { name: "Invite link for carl" })
        await user.click(within(await card("areq_carl")).getByRole("button", { name: "Revoke link" }))
        await waitFor(() => expect(screen.queryByRole("region", { name: "Invite link for carl" })).not.toBeInTheDocument())
    })

    it("stays when the queue is read again after the approval that produced it", async () => {
        const { calls } = backend({ pending: two(), approvedAs: linkAs })
        const user = userEvent.setup()
        renderPage()
        await card("areq_a")
        const before = calls.queueReads.length
        await approve(user, "areq_a")
        await waitFor(() => expect(calls.queueReads.length).toBeGreaterThan(before))
        await waitFor(() => expect(cardOf("areq_a")).not.toBeInTheDocument())
        expect(screen.getByRole("region", { name: "Invite link for ada.l" })).toBeInTheDocument()
    })

    it("replaces an earlier link for the same account when a new one is issued", async () => {
        backend({ approved: [adminRequest({ status: "approved", created_username: "newperson", invite_status: "live" })] })
        const user = userEvent.setup()
        renderPage("?status=approved")
        const article = await card("areq_one")
        await user.click(within(article).getByRole("button", { name: "Issue a new invite link" }))
        await screen.findByRole("region", { name: "Invite link for newperson" })
        await user.click(within(article).getByRole("button", { name: "Issue a new invite link" }))
        await waitFor(() => expect(screen.getAllByRole("region", { name: "Invite link for newperson" })).toHaveLength(1))
    })

    it("reads the groups again after an approval, so a group it created is offered on the other cards", async () => {
        const groups = [adminGroup()]
        backend({ pending: [proposalRequest(), adminRequest({ request_ref: "areq_b", requested_username: "other" })], groups, approvedAs: linkAs })
        const user = userEvent.setup()
        renderPage()
        await user.click(within(await card("areq_b")).getByRole("button", { name: "Approve" }))
        expect(screen.queryByRole("checkbox", { name: "Fresh group" })).not.toBeInTheDocument()
        groups.push(adminGroup({ group_ref: "grp_fresh", name: "Fresh group", member_count: 1 }))
        await user.click(within(await card("areq_two")).getByRole("button", { name: "Approve" }))
        await user.click(screen.getByRole("radio", { name: "Accept the proposal as a new group" }))
        await user.click(within(await card("areq_two")).getByRole("button", { name: "Approve and create account" }))
        await waitFor(() => expect(screen.getByRole("checkbox", { name: "Fresh group" })).toBeInTheDocument())
    })
})

describe("saying what an action did", () => {
    it("announces a decline in a polite status region and puts focus on the list heading", async () => {
        backend()
        const user = userEvent.setup()
        renderPage()
        await user.click(within(await card("areq_one")).getByRole("button", { name: "Decline" }))
        await user.click(screen.getByRole("button", { name: "Confirm decline" }))
        await waitFor(() => expect(screen.getByText("Request declined.")).toBeInTheDocument())
        expect(screen.getByText("Request declined.")).toHaveAttribute("role", "status")
        expect(screen.getByRole("heading", { name: "Pending requests" })).toHaveFocus()
    })

    it("announces a revoked link", async () => {
        backend({ approved: [adminRequest({ status: "approved", created_username: "newperson", invite_status: "live" })] })
        const user = userEvent.setup()
        renderPage("?status=approved")
        await card("areq_one")
        await user.click(screen.getByRole("button", { name: "Revoke link" }))
        await waitFor(() => expect(screen.getByText("Invite link revoked.")).toHaveAttribute("role", "status"))
    })
})

describe("declining", () => {
    it("sends the note, says it is not sent to the requester, and the row leaves the list", async () => {
        const { calls } = backend()
        const user = userEvent.setup()
        renderPage()
        const article = await card("areq_one")
        await user.click(within(article).getByRole("button", { name: "Decline" }))
        const note = screen.getByLabelText("Note for maintainers (not sent to the requester)")
        await user.type(note, "Not a TCKDB group")
        await user.click(screen.getByRole("button", { name: "Confirm decline" }))

        await waitFor(() => expect(cardOf("areq_one")).not.toBeInTheDocument())
        expect(calls.decline).toEqual([{ ref: "areq_one", body: { note: "Not a TCKDB group" } }])
    })

    it("sends an empty body without a note", async () => {
        const { calls } = backend()
        const user = userEvent.setup()
        renderPage()
        await user.click(within(await card("areq_one")).getByRole("button", { name: "Decline" }))
        await user.click(screen.getByRole("button", { name: "Confirm decline" }))
        await waitFor(() => expect(calls.decline).toHaveLength(1))
        expect(calls.decline[0].body).toEqual({})
    })

    it("409 account_request_not_pending: the request leaves the queue and the page still says why", async () => {
        const { calls } = backend({ decline: () => refusal(409, "account_request_not_pending", "This request has already been decided."), leavesOnRefusal: true })
        const user = userEvent.setup()
        renderPage()
        await user.click(within(await card("areq_one")).getByRole("button", { name: "Decline" }))
        const readsBefore = calls.queueReads.length
        await user.click(screen.getByRole("button", { name: "Confirm decline" }))
        await waitFor(() => expect(calls.queueReads.length).toBeGreaterThan(readsBefore))
        await waitFor(() => expect(cardOf("areq_one")).not.toBeInTheDocument())
        const notice = screen.getByText("This request has already been decided.")
        expect(notice).toHaveAttribute("role", "status")
    })
})

describe("the approved tab", () => {
    const approvedRow = (over: Row = {}) => adminRequest({
        status: "approved", requested_username: "wanted", created_username: "newperson", invite_status: "live", decided_at: "2026-02-02T00:00:00",
        decided_by_username: "boss", group_outcome: "requested_existing", ...over,
    })

    it("lists the account made and the state of its invite link", async () => {
        backend({ approved: [approvedRow()] })
        renderPage("?status=approved")
        const article = await card("areq_one")
        expect(within(article).getByText("newperson", { selector: "dd" })).toBeInTheDocument()
        expect(within(article).getByText(/invite link is waiting to be used/i)).toBeInTheDocument()
    })

    it("issues a new link with the same one-time reveal", async () => {
        const { calls } = backend({ approved: [approvedRow({ invite_status: "expired" })] })
        const user = userEvent.setup()
        renderPage("?status=approved")
        const article = await card("areq_one")
        expect(within(article).queryByRole("button", { name: "Revoke link" })).not.toBeInTheDocument()
        await user.click(within(article).getByRole("button", { name: "Issue a new invite link" }))

        const reveal = await screen.findByRole("region", { name: /invite link/i })
        expect(calls.reissue).toEqual(["newperson"])
        expect(within(reveal).getByText(`${window.location.origin}/invite#${TOKEN}`)).toBeInTheDocument()
        expect(reveal).toHaveTextContent(/shown once/i)
    })

    it.each([
        ["account_has_credential", "This account already has a credential."],
        ["account_inactive", "This account is inactive."],
        ["account_role_not_invitable", "Only a contributor account gets an invite link."],
    ])("409 %s is shown on the request", async (code, sentence) => {
        backend({ approved: [approvedRow({ invite_status: "revoked" })], reissue: () => refusal(409, code, sentence) })
        const user = userEvent.setup()
        renderPage("?status=approved")
        await user.click(within(await card("areq_one")).getByRole("button", { name: "Issue a new invite link" }))
        expect(await screen.findByRole("alert")).toHaveTextContent(sentence)
        expect(screen.queryByRole("region", { name: /invite link/i })).not.toBeInTheDocument()
    })

    it("404 user_not_found on re-issue is shown", async () => {
        backend({ approved: [approvedRow()], reissue: () => refusal(404, "user_not_found", "No such account.") })
        const user = userEvent.setup()
        renderPage("?status=approved")
        await user.click(within(await card("areq_one")).getByRole("button", { name: "Issue a new invite link" }))
        expect(await screen.findByRole("alert")).toHaveTextContent("No such account.")
    })

    it("revokes a live link and reads the list again", async () => {
        const { calls } = backend({ approved: [approvedRow()] })
        const user = userEvent.setup()
        renderPage("?status=approved")
        const readsBefore = () => calls.queueReads.length
        await card("areq_one")
        const before = readsBefore()
        await user.click(screen.getByRole("button", { name: "Revoke link" }))
        await waitFor(() => expect(calls.revoke).toEqual(["newperson"]))
        await waitFor(() => expect(calls.queueReads.length).toBeGreaterThan(before))
    })

    it("404 invite_not_found on revoke is shown", async () => {
        backend({ approved: [approvedRow()], revoke: () => refusal(404, "invite_not_found", "The account has no live invite link.") })
        const user = userEvent.setup()
        renderPage("?status=approved")
        await user.click(await screen.findByRole("button", { name: "Revoke link" }))
        expect(await screen.findByRole("alert")).toHaveTextContent("The account has no live invite link.")
    })
})

describe("the declined tab", () => {
    it("shows the maintainers' note and who decided", async () => {
        backend({ declined: [adminRequest({
            status: "declined", decided_at: "2026-02-02T00:00:00", decided_by_username: "boss", decision_note: "Not a TCKDB group",
        })] })
        renderPage("?status=declined")
        const article = await card("areq_one")
        expect(within(article).getByText("Not a TCKDB group").closest("dd")?.previousElementSibling).toHaveTextContent(/note/i)
        expect(within(article).getByText("boss")).toBeInTheDocument()
    })
})

describe("accessibility", () => {
    it("has no axe violations on the list, the approve form, the invite reveal and the declined tab", async () => {
        backend({ pending: [adminRequest(), proposalRequest()] })
        const user = userEvent.setup()
        const { container } = renderPage()
        const first = await card("areq_one")
        await expectNoAxeViolations(container)

        await user.click(within(await card("areq_two")).getByRole("button", { name: "Approve" }))
        await expectNoAxeViolations(container)

        await user.click(within(first).getByRole("button", { name: "Decline" }))
        await expectNoAxeViolations(container)
        await user.click(within(first).getByRole("button", { name: "Approve" }))
        await user.click(within(first).getByRole("button", { name: "Approve and create account" }))
        await screen.findByRole("region", { name: /invite link/i })
        await expectNoAxeViolations(container)

        await user.click(screen.getByRole("link", { name: "Declined" }))
        await screen.findByText(/no declined requests/i)
        await expectNoAxeViolations(container)
    })
})
