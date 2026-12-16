import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, useLocation } from "react-router-dom"
import { GroupsPanel } from "./GroupsPanel"
import { expectNoAxeViolations } from "../test/axe"
import { adminGroup, notFound, page, refusal } from "../test/accountRequestFixtures"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup() })
afterAll(() => server.close())

type Sent = { method: string; path: string; body: unknown }[]

function backend(groups: Record<string, unknown>[], answers: Partial<Record<"create" | "patch" | "retire" | "merge", () => Response>> = {}) {
    const sent: Sent = []
    const reads: (string | null)[] = []
    server.use(
        http.get("/api/v1/admin/groups", ({ request }) => {
            const status = new URL(request.url).searchParams.get("status")
            reads.push(status)
            return HttpResponse.json(page(status ? groups.filter((g) => g.status === status) : groups, { limit: 200 }))
        }),
        http.post("/api/v1/admin/groups", async ({ request }) => {
            sent.push({ method: "POST", path: "/groups", body: await request.json() })
            return answers.create?.() ?? HttpResponse.json(adminGroup({ group_ref: "grp_new", name: "New group" }), { status: 201 })
        }),
        http.patch("/api/v1/admin/groups/:ref", async ({ params, request }) => {
            sent.push({ method: "PATCH", path: `/groups/${String(params.ref)}`, body: await request.json() })
            return answers.patch?.() ?? HttpResponse.json(adminGroup())
        }),
        http.post("/api/v1/admin/groups/:ref/retire", ({ params }) => {
            sent.push({ method: "POST", path: `/groups/${String(params.ref)}/retire`, body: null })
            return answers.retire?.() ?? HttpResponse.json(adminGroup({ status: "retired", member_count: 0 }))
        }),
        http.post("/api/v1/admin/groups/:ref/merge", async ({ params, request }) => {
            sent.push({ method: "POST", path: `/groups/${String(params.ref)}/merge`, body: await request.json() })
            return answers.merge?.() ?? HttpResponse.json(adminGroup({ status: "merged", merged_into_ref: "grp_blue" }))
        }),
    )
    return { sent, reads }
}

const GROUPS = [
    adminGroup(),
    adminGroup({ group_ref: "grp_blue", name: "Blue group", description: null, member_count: 0 }),
    adminGroup({ group_ref: "grp_old", name: "Old group", status: "merged", merged_into_ref: "grp_blue", member_count: 0 }),
]

function Where() {
    const location = useLocation()
    return <span data-testid="where">{location.pathname + location.search}</span>
}

function renderPanel(search = "") {
    return render(
        <MemoryRouter initialEntries={[`/admin/account-requests?view=groups${search}`]}>
            <GroupsPanel />
            <Where />
        </MemoryRouter>,
    )
}

const groupCard = (name: string) => screen.findByRole("article", { name })

describe("the group list", () => {
    it("lists each group with its status, members, what it was merged into and who made it", async () => {
        backend(GROUPS)
        renderPanel()
        const green = await groupCard("Green group")
        expect(within(green).getByText("3")).toBeInTheDocument()
        expect(within(green).getByText("boss")).toBeInTheDocument()
        expect(within(green).getByText("Combustion modelling")).toBeInTheDocument()
        const old = await groupCard("Old group")
        expect(within(old).getByText("Merged into", { selector: "dt" })).toBeInTheDocument()
        expect(within(old).getByText("Blue group")).toBeInTheDocument()
        // A merged group is closed: nothing to edit.
        expect(within(old).queryByRole("button")).not.toBeInTheDocument()
    })

    it("narrows by status through the archive's filter", async () => {
        const { reads } = backend(GROUPS)
        const user = userEvent.setup()
        renderPanel()
        await groupCard("Green group")
        await user.selectOptions(screen.getByLabelText("Show groups"), "Retired")
        await waitFor(() => expect(reads).toContain("retired"))
        await waitFor(() => expect(screen.queryByRole("article", { name: "Green group" })).not.toBeInTheDocument())
        expect(screen.getByText(/no groups/i)).toBeInTheDocument()
        // The filter is in the address, so a reload or a shared link keeps it.
        expect(screen.getByTestId("where")).toHaveTextContent("/admin/account-requests?view=groups&group_status=retired")
    })

    it("opens already narrowed when the address carries the filter, and reads the status as a word", async () => {
        const { reads } = backend(GROUPS)
        renderPanel("&group_status=merged")
        const old = await groupCard("Old group")
        expect(screen.getByLabelText("Show groups")).toHaveValue("merged")
        expect(within(old).getByText("Merged into another group", { selector: "dd" })).toBeInTheDocument()
        expect(screen.queryByRole("article", { name: "Green group" })).not.toBeInTheDocument()
        expect(reads[0]).toBe("merged")
    })

    it("ignores a filter value it does not know", async () => {
        backend(GROUPS)
        renderPanel("&group_status=bogus")
        await groupCard("Green group")
        expect(screen.getByLabelText("Show groups")).toHaveValue("")
    })
})

describe("adding a group", () => {
    it("sends the name, and the description only when given, then lists the group again", async () => {
        const { sent, reads } = backend(GROUPS)
        const user = userEvent.setup()
        renderPanel()
        await groupCard("Green group")
        const before = reads.length
        await user.type(screen.getByLabelText("Group name"), "New group")
        await user.click(screen.getByRole("button", { name: "Add group" }))
        await waitFor(() => expect(sent).toEqual([{ method: "POST", path: "/groups", body: { name: "New group" } }]))
        await waitFor(() => expect(reads.length).toBeGreaterThan(before))
        expect(screen.getByLabelText("Group name")).toHaveValue("")

        await user.type(screen.getByLabelText("Group name"), "Another")
        await user.type(screen.getByLabelText("Description (optional)"), "About it")
        await user.click(screen.getByRole("button", { name: "Add group" }))
        await waitFor(() => expect(sent[1].body).toEqual({ name: "Another", description: "About it" }))
    })

    it("409 group_name_taken is shown on the name field and what was typed stays", async () => {
        backend(GROUPS, { create: () => refusal(409, "group_name_taken", "A group with this name exists; names are compared ignoring case.") })
        const user = userEvent.setup()
        renderPanel()
        await groupCard("Green group")
        await user.type(screen.getByLabelText("Group name"), "green group")
        await user.click(screen.getByRole("button", { name: "Add group" }))
        const field = screen.getByLabelText("Group name")
        await waitFor(() => expect(field).toHaveAttribute("aria-invalid", "true"))
        expect(field).toHaveAccessibleDescription(/A group with this name exists/)
        expect(field).toHaveValue("green group")
        expect(field).toHaveFocus()
    })

    it("says the group was added", async () => {
        backend(GROUPS)
        const user = userEvent.setup()
        renderPanel()
        await groupCard("Green group")
        await user.type(screen.getByLabelText("Group name"), "New group")
        await user.click(screen.getByRole("button", { name: "Add group" }))
        await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Group added."))
    })
})

describe("editing a group", () => {
    async function openEdit(user: ReturnType<typeof userEvent.setup>) {
        const green = await groupCard("Green group")
        await user.click(within(green).getByRole("button", { name: "Rename or edit" }))
        return green
    }

    it("PATCHes only what changed: a new name alone", async () => {
        const { sent } = backend(GROUPS)
        const user = userEvent.setup()
        renderPanel()
        const green = await openEdit(user)
        const name = within(green).getByLabelText("Name")
        expect(name).toHaveValue("Green group")
        await user.clear(name)
        await user.type(name, "Greener group")
        await user.click(within(green).getByRole("button", { name: "Save changes" }))
        await waitFor(() => expect(sent).toEqual([{ method: "PATCH", path: "/groups/grp_green", body: { name: "Greener group" } }]))
    })

    it("clears the description with null, and sends no name when the name is unchanged", async () => {
        const { sent } = backend(GROUPS)
        const user = userEvent.setup()
        renderPanel()
        const green = await openEdit(user)
        await user.clear(within(green).getByLabelText("Description (optional)"))
        await user.click(within(green).getByRole("button", { name: "Save changes" }))
        await waitFor(() => expect(sent).toEqual([{ method: "PATCH", path: "/groups/grp_green", body: { description: null } }]))
    })

    it("says what is missing when saved with nothing changed, sends nothing and focuses the name", async () => {
        const { sent } = backend(GROUPS)
        const user = userEvent.setup()
        renderPanel()
        const green = await openEdit(user)
        const save = within(green).getByRole("button", { name: "Save changes" })
        expect(save).toBeEnabled()
        await user.click(save)
        const name = within(green).getByLabelText("Name")
        expect(name).toHaveAccessibleDescription("Change the name or the description first.")
        expect(name).toHaveFocus()
        expect(sent).toEqual([])
    })

    it("says the group was saved, and puts focus on the group", async () => {
        backend(GROUPS)
        const user = userEvent.setup()
        renderPanel()
        const green = await openEdit(user)
        await user.type(within(green).getByLabelText("Name"), " two")
        await user.click(within(green).getByRole("button", { name: "Save changes" }))
        await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Group saved."))
        expect(within(green).getByRole("heading", { name: /Green group/ })).toHaveFocus()
    })

    it.each([
        ["group_name_taken", "A group with this name exists; names are compared ignoring case."],
        ["group_not_active", "The group is retired, not active."],
    ])("409 %s is shown on the form", async (code, sentence) => {
        backend(GROUPS, { patch: () => refusal(409, code, sentence) })
        const user = userEvent.setup()
        renderPanel()
        const green = await openEdit(user)
        await user.type(within(green).getByLabelText("Name"), " two")
        await user.click(within(green).getByRole("button", { name: "Save changes" }))
        const field = within(green).getByLabelText("Name")
        await waitFor(() => expect(field).toHaveAttribute("aria-invalid", "true"))
        expect(field).toHaveAccessibleDescription(sentence)
    })
})

describe("retiring and merging", () => {
    it("retire asks first, then posts, and lists again", async () => {
        const { sent, reads } = backend(GROUPS)
        const user = userEvent.setup()
        renderPanel()
        const blue = await groupCard("Blue group")
        const before = reads.length
        await user.click(within(blue).getByRole("button", { name: "Retire" }))
        expect(sent).toEqual([])
        await user.click(within(blue).getByRole("button", { name: "Confirm retire" }))
        await waitFor(() => expect(sent).toEqual([{ method: "POST", path: "/groups/grp_blue/retire", body: null }]))
        await waitFor(() => expect(reads.length).toBeGreaterThan(before))
    })

    it("409 group_has_members is shown on the group", async () => {
        backend(GROUPS, { retire: () => refusal(409, "group_has_members", "The group still has members; move or remove them first.") })
        const user = userEvent.setup()
        renderPanel()
        const green = await groupCard("Green group")
        await user.click(within(green).getByRole("button", { name: "Retire" }))
        await user.click(within(green).getByRole("button", { name: "Confirm retire" }))
        expect(await within(green).findByRole("alert")).toHaveTextContent("The group still has members; move or remove them first.")
    })

    it("merge needs a target, offers only other active groups, and sends into_group_ref", async () => {
        const { sent } = backend(GROUPS)
        const user = userEvent.setup()
        renderPanel()
        const green = await groupCard("Green group")
        await user.click(within(green).getByRole("button", { name: "Merge into another group" }))
        const submit = within(green).getByRole("button", { name: "Merge group" })
        const select = within(green).getByLabelText("Merge into")
        // Nothing chosen yet: the button still answers, and says what is needed.
        expect(submit).toBeEnabled()
        await user.click(submit)
        expect(select).toHaveAccessibleDescription("Choose a group to merge into.")
        expect(select).toHaveFocus()
        expect(sent).toEqual([])
        expect(within(select).queryByRole("option", { name: "Green group" })).not.toBeInTheDocument()
        expect(within(select).queryByRole("option", { name: "Old group" })).not.toBeInTheDocument()
        await user.selectOptions(select, "Blue group")
        await user.click(submit)
        await waitFor(() => expect(sent).toEqual([{ method: "POST", path: "/groups/grp_green/merge", body: { into_group_ref: "grp_blue" } }]))
    })

    it.each([
        ["group_merge_into_self", "A group cannot be merged into itself."],
        ["group_not_active", "The group is retired, not active."],
        ["group_not_found", "That group is not on the list any more."],
    ])("409/404 %s is shown on the merge choice", async (code, sentence) => {
        backend(GROUPS, { merge: () => code === "group_not_found" ? notFound(code, "group not found (group_ref='grp_blue')") : refusal(409, code, sentence) })
        const user = userEvent.setup()
        renderPanel()
        const green = await groupCard("Green group")
        await user.click(within(green).getByRole("button", { name: "Merge into another group" }))
        await user.selectOptions(within(green).getByLabelText("Merge into"), "Blue group")
        await user.click(within(green).getByRole("button", { name: "Merge group" }))
        const select = within(green).getByLabelText("Merge into")
        await waitFor(() => expect(select).toHaveAttribute("aria-invalid", "true"))
        expect(select).toHaveAccessibleDescription(sentence)
    })
})

describe("accessibility", () => {
    it("has no axe violations in the list, the edit form and the merge form", async () => {
        backend(GROUPS)
        const user = userEvent.setup()
        const { container } = renderPanel()
        const green = await groupCard("Green group")
        await expectNoAxeViolations(container)
        await user.click(within(green).getByRole("button", { name: "Rename or edit" }))
        await expectNoAxeViolations(container)
        await user.click(within(green).getByRole("button", { name: "Merge into another group" }))
        await expectNoAxeViolations(container)
    })
})
