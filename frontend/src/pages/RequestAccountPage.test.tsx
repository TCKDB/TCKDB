import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import RequestAccountPage from "./RequestAccountPage"
import { AuthProvider } from "../components/AuthProvider"
import { expectNoAxeViolations } from "../test/axe"
import { invalid, notFound, page, publicGroup, rateLimited, refusal } from "../test/accountRequestFixtures"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup() })
afterAll(() => server.close())

type Registration = "open" | "by_request" | "closed"

/** The three reads the page makes; the POST is each test's own. */
function backend(options: { registration?: Registration; groups?: unknown[] } = {}) {
    const groups = options.groups ?? [publicGroup(), publicGroup({ group_ref: "grp_blue", name: "Blue group", description: null })]
    const counts = { groups: 0 }
    server.use(
        http.get("/api/v1/auth/me", () => new HttpResponse(null, { status: 401 })),
        http.get("/api/v1/meta", () => HttpResponse.json({
            server: "tckdb", minimum_supported_tckdb_client_version: "0.1.0",
            enforce_tckdb_client_version_on_writes: false, account_registration: options.registration ?? "by_request",
        })),
        http.get("/api/v1/groups", () => { counts.groups += 1; return HttpResponse.json(page(groups, { limit: 200 })) }),
    )
    return counts
}

function renderPage() {
    return render(<AuthProvider><MemoryRouter><RequestAccountPage /></MemoryRouter></AuthProvider>)
}

/** Resolves with the JSON body of the next POST to the form's route, and answers with `answer`. */
function capturePost(answer: () => Response = () => HttpResponse.json({ status: "received" }, { status: 202 })) {
    const seen: { body: Record<string, unknown> | null; url: string | null } = { body: null, url: null }
    server.use(http.post("/api/v1/account-requests", async ({ request }) => {
        seen.body = (await request.json()) as Record<string, unknown>
        seen.url = request.url
        return answer()
    }))
    return seen
}

async function fillRequired(user: ReturnType<typeof userEvent.setup>) {
    await user.type(await screen.findByLabelText(/^Username/), "newperson")
    await user.type(screen.getByLabelText(/^Full name/), "New Person")
    await user.type(screen.getByLabelText(/^Email/), "new.person@example.org")
}

async function pickGroup(user: ReturnType<typeof userEvent.setup>, name = "Green group") {
    await user.selectOptions(await screen.findByLabelText("Group from the list"), name)
}

const submit = (user: ReturnType<typeof userEvent.setup>) =>
    user.click(screen.getByRole("button", { name: "Request an account" }))

describe("the request form", () => {
    it("sends the typed fields with the chosen group_ref, and nothing else, then promises review only", async () => {
        backend()
        const seen = capturePost()
        const user = userEvent.setup()
        renderPage()

        await fillRequired(user)
        await pickGroup(user)
        await submit(user)

        await screen.findByRole("heading", { name: "Request received" })
        // Exactly the keys the backend accepts, optional empties left out, one group field.
        expect(seen.body).toEqual({
            requested_username: "newperson", full_name: "New Person",
            email: "new.person@example.org", group_ref: "grp_green",
        })
        const done = screen.getByRole("status")
        expect(done).toHaveTextContent(/maintainer will review/i)
        expect(done).toHaveTextContent(/if it is approved/i)
        expect(done).toHaveTextContent(/does not send email/i)
        // No promise that an answer will come.
        expect(done).not.toHaveTextContent(/you will receive/i)
        expect(screen.queryByLabelText(/^Username/)).not.toBeInTheDocument()
    })

    it("sends proposed_group_name and no group_ref when the requester proposes a group", async () => {
        backend()
        const seen = capturePost()
        const user = userEvent.setup()
        renderPage()

        await fillRequired(user)
        await user.click(await screen.findByRole("radio", { name: "Propose a new group" }))
        await user.type(screen.getByLabelText("Name of the new group"), "Red group")
        await submit(user)

        await screen.findByRole("heading", { name: "Request received" })
        expect(seen.body).toEqual({
            requested_username: "newperson", full_name: "New Person",
            email: "new.person@example.org", proposed_group_name: "Red group",
        })
    })

    it("sends the optional fields when they are filled, and the ORCID iD as typed", async () => {
        backend()
        const seen = capturePost()
        const user = userEvent.setup()
        renderPage()

        await fillRequired(user)
        await pickGroup(user)
        await user.type(screen.getByLabelText(/^ORCID iD/), "0000-0002-1825-0097")
        await user.type(screen.getByLabelText(/^Affiliation/), "Some University")
        await user.type(screen.getByLabelText(/^Message to the maintainers/), "Thermo for hydrazine")
        await submit(user)

        await screen.findByRole("heading", { name: "Request received" })
        expect(seen.body).toEqual({
            requested_username: "newperson", full_name: "New Person", email: "new.person@example.org",
            group_ref: "grp_green", orcid: "0000-0002-1825-0097", affiliation: "Some University",
            message: "Thermo for hydrazine",
        })
    })

    it("labels the ORCID iD as optional and not verified, and says affiliation does not choose the group", async () => {
        backend()
        renderPage()
        const orcid = await screen.findByLabelText(/^ORCID iD/)
        expect(orcid).not.toBeRequired()
        const label = document.querySelector(`label[for="${orcid.id}"]`)
        expect(label).toHaveTextContent(/optional/i)
        expect(label).toHaveTextContent(/not verified/i)
        expect(screen.getByLabelText(/^Affiliation/)).toHaveAccessibleDescription(/does not choose your group/i)
    })

    it("says nothing is sent when no group is chosen, without posting", async () => {
        backend()
        // No POST handler: onUnhandledRequest "error" fails the test if one is attempted.
        const user = userEvent.setup()
        renderPage()
        await fillRequired(user)
        await submit(user)
        expect(await screen.findByText(/choose a group from the list, or propose a new one/i)).toBeInTheDocument()
        // Keyboard and screen-reader users land on the control that is missing.
        expect(await screen.findByLabelText("Group from the list")).toHaveFocus()
    })

    it("puts focus on the first refused field after a refused submit, and the submit button never drops it", async () => {
        backend()
        capturePost(() => invalid(
            [["body", "email"], "not a valid email address"],
            [["body", "orcid"], "not a valid ORCID iD"],
        ))
        const user = userEvent.setup()
        renderPage()
        await fillRequired(user)
        await pickGroup(user)
        const button = screen.getByRole("button", { name: "Request an account" })
        button.focus()
        await user.keyboard("{Enter}")

        const email = await screen.findByLabelText(/^Email/)
        await waitFor(() => expect(email).toHaveFocus())
        expect(email).toHaveAccessibleDescription(/not a valid email address/)
        expect(screen.getByRole("button", { name: "Request an account" })).not.toBeDisabled()
    })

    it("moves focus to the confirmation when the request is received", async () => {
        backend()
        capturePost()
        const user = userEvent.setup()
        renderPage()
        await fillRequired(user)
        await pickGroup(user)
        await submit(user)
        const heading = await screen.findByRole("heading", { name: "Request received" })
        await waitFor(() => expect(heading).toHaveFocus())
    })

    it("offers only the proposal when the list is empty", async () => {
        backend({ groups: [] })
        renderPage()
        expect(await screen.findByLabelText("Name of the new group")).toBeInTheDocument()
        expect(screen.queryByLabelText("Group from the list")).not.toBeInTheDocument()
    })
})

describe("refusals shown field by field", () => {
    const FIELDS: [string, RegExp][] = [
        ["requested_username", /^Username/],
        ["full_name", /^Full name/],
        ["email", /^Email/],
        ["orcid", /^ORCID iD/],
        ["affiliation", /^Affiliation/],
        ["message", /^Message to the maintainers/],
    ]

    it.each(FIELDS)("a 422 on %s puts the message under that field", async (field, label) => {
        backend()
        capturePost(() => invalid([["body", field], "Value error, the server's sentence for this field"]))
        const user = userEvent.setup()
        renderPage()
        await fillRequired(user)
        await pickGroup(user)
        await submit(user)

        const input = await screen.findByLabelText(label)
        await waitFor(() => expect(input).toHaveAttribute("aria-invalid", "true"))
        expect(input).toHaveAccessibleDescription(/the server's sentence for this field/)
        // The prefix pydantic adds is not shown.
        expect(screen.queryByText(/Value error/)).not.toBeInTheDocument()
    })

    it("a 422 on proposed_group_name puts the message under the proposal field", async () => {
        backend()
        capturePost(() => invalid([["body", "proposed_group_name"], "Value error, a group name is 1 to 120 characters"]))
        const user = userEvent.setup()
        renderPage()
        await fillRequired(user)
        await user.click(await screen.findByRole("radio", { name: "Propose a new group" }))
        await user.type(screen.getByLabelText("Name of the new group"), "x")
        await submit(user)

        const input = await screen.findByLabelText("Name of the new group")
        await waitFor(() => expect(input).toHaveAttribute("aria-invalid", "true"))
        expect(input).toHaveAccessibleDescription(/a group name is 1 to 120 characters/)
    })

    it("a 422 on the body as a whole goes on the group fieldset", async () => {
        backend()
        capturePost(() => invalid([["body"], "Value error, name exactly one of group_ref and proposed_group_name"]))
        const user = userEvent.setup()
        renderPage()
        await fillRequired(user)
        await pickGroup(user)
        await submit(user)

        const group = await screen.findByRole("radiogroup", { name: "Group" })
        await waitFor(() => expect(group).toHaveAttribute("aria-invalid", "true"))
        expect(group).toHaveAccessibleDescription(/name exactly one of/)
    })

    it("404 group_not_found goes on the group control and fetches the list again", async () => {
        const counts = backend()
        capturePost(() => notFound("group_not_found", "group not found (group_ref='grp_green')"))
        const user = userEvent.setup()
        renderPage()
        await fillRequired(user)
        await pickGroup(user)
        await submit(user)

        const select = await screen.findByLabelText("Group from the list")
        await waitFor(() => expect(select).toHaveAttribute("aria-invalid", "true"))
        expect(select).toHaveAccessibleDescription(/not on the list any more/)
        // The refusal quotes the ref it was given; the page does not repeat it.
        expect(document.body.textContent).not.toContain("grp_green'")
        await waitFor(() => expect(counts.groups).toBe(2))
    })

    it.each([
        [403, "account_requests_closed", "Account requests are closed here.", () => refusal(403, "account_requests_closed", "Account requests are closed here.")],
        [429, "rate_limit_exceeded", "30 minutes", () => rateLimited(1800)],
        [503, "account_request_queue_full", "Too many requests are waiting for review; try again later.", () => refusal(503, "account_request_queue_full", "Too many requests are waiting for review; try again later.")],
        [503, "account_request_unavailable", "Database temporarily unavailable. Retry shortly.", () => refusal(503, "account_request_unavailable", "Database temporarily unavailable. Retry shortly.")],
        [500, "account_request_failed", "nothing from it was saved", () => refusal(500, "account_request_failed", "The database refused this request and nothing from it was saved.")],
    ])("%i %s shows one alert and keeps what was typed", async (_status, _code, text, answer) => {
        backend()
        capturePost(answer)
        const user = userEvent.setup()
        renderPage()
        await fillRequired(user)
        await pickGroup(user)
        await submit(user)

        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent(text)
        expect(screen.getAllByRole("alert")).toHaveLength(1)
        expect(screen.getByLabelText(/^Username/)).toHaveValue("newperson")
        expect(screen.getByLabelText(/^Email/)).toHaveValue("new.person@example.org")
        expect(screen.getByLabelText("Group from the list")).toHaveValue("grp_green")
        expect(screen.getByRole("button", { name: "Request an account" })).toBeEnabled()
    })

    it("a username that is taken is answered with the same 202, so the page shows success and never says it is in use", async () => {
        backend()
        // The archive answers a taken username exactly as it answers any request, so nothing can be learned from it.
        const seen = capturePost(() => HttpResponse.json({ status: "received" }, { status: 202 }))
        const user = userEvent.setup()
        renderPage()
        await fillRequired(user)
        await pickGroup(user)
        await submit(user)

        await screen.findByRole("heading", { name: "Request received" })
        expect(seen.body).toMatchObject({ requested_username: "newperson" })
        expect(screen.queryByRole("alert")).not.toBeInTheDocument()
        expect(document.body.textContent).not.toMatch(/already in use|already taken/i)
    })
})

describe("what the form shows for each way accounts are had", () => {
    it("shows a plain notice and no form when requests are closed, and posts nothing", async () => {
        backend({ registration: "closed" })
        renderPage()
        expect(await screen.findByText(/account requests are closed/i)).toBeInTheDocument()
        expect(screen.queryByLabelText(/^Username/)).not.toBeInTheDocument()
    })

    it("points to sign-in when accounts are created directly", async () => {
        backend({ registration: "open" })
        renderPage()
        const link = await screen.findByRole("link", { name: /create an account/i })
        expect(link).toHaveAttribute("href", "/login")
        expect(screen.queryByLabelText(/^Username/)).not.toBeInTheDocument()
    })

    it("still shows the form when the archive's metadata cannot be read", async () => {
        backend()
        server.use(http.get("/api/v1/meta", () => HttpResponse.json({ detail: "boom" }, { status: 500 })))
        renderPage()
        expect(await screen.findByLabelText(/^Username/)).toBeInTheDocument()
    })
})

describe("the hidden field and accessibility", () => {
    it("keeps the honeypot out of the tab order and away from assistive technology", async () => {
        backend()
        const user = userEvent.setup()
        renderPage()
        await screen.findByLabelText(/^Username/)
        const honeypot = document.querySelector<HTMLInputElement>('input[name="website"]')
        expect(honeypot).not.toBeNull()
        expect(honeypot).toHaveAttribute("tabindex", "-1")
        expect(honeypot).toHaveAttribute("autocomplete", "off")
        expect(honeypot!.closest('[aria-hidden="true"]')).not.toBeNull()

        const visited = new Set<Element>()
        for (let step = 0; step < 40; step += 1) {
            await user.tab()
            visited.add(document.activeElement!)
        }
        expect(visited.has(honeypot!)).toBe(false)
    })

    it("sends the honeypot only when something is typed into it", async () => {
        backend()
        const seen = capturePost()
        const user = userEvent.setup()
        renderPage()
        await fillRequired(user)
        await pickGroup(user)
        await user.type(document.querySelector<HTMLInputElement>('input[name="website"]')!, "spam")
        await submit(user)
        await screen.findByRole("heading", { name: "Request received" })
        expect(seen.body).toMatchObject({ website: "spam" })
    })

    it("has no axe violations empty, with errors, and after success", async () => {
        backend()
        capturePost(() => invalid([["body", "email"], "Value error, not a valid email address"]))
        const user = userEvent.setup()
        const { container } = renderPage()
        await fillRequired(user)
        await expectNoAxeViolations(container)

        await pickGroup(user)
        await submit(user)
        await waitFor(() => expect(screen.getByLabelText(/^Email/)).toHaveAttribute("aria-invalid", "true"))
        await expectNoAxeViolations(container)

        server.resetHandlers()
        backend()
        capturePost()
        await submit(user)
        await screen.findByRole("heading", { name: "Request received" })
        expect(within(container).getByRole("status")).toBeInTheDocument()
        await expectNoAxeViolations(container)
    })
})
