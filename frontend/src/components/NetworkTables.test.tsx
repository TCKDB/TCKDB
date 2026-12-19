import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { Link, MemoryRouter, useNavigate } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import type { NetworkChannel, NetworkState } from "../api/networkEntryApi"
import { LocationProbe } from "../test/LocationProbe"
import { expectNoAxeViolations } from "../test/axe"
import { Announcer } from "./Announcer"
import { NetworkChannelsTable, NetworkStatesTable } from "./NetworkTables"

afterEach(cleanup)

const state = (hash: string, label: string, kind = "well"): NetworkState => ({
    composition_hash: hash, kind, label: null, participant_count: 1,
    composition: { participants: [{ species_entry_ref: `spe_${hash}`, species_ref: `sp_${hash}`, canonical_smiles: "NN", stoichiometry: 1 }], participant_count_total: 1, participants_truncated: false, state_label: label },
}) as unknown as NetworkState

const STATES = [state("h_a", "well A"), state("h_b", "well B"), state("h_c", "A + B", "bimolecular"), state("h_d", "well D")]

const channel = (kind: string, mechanism: string, from: string, to: string, kinetics = true): NetworkChannel => ({
    channel_key: `k_${kind}_${from}`, kind, mechanism, source_state_composition_hash: from, sink_state_composition_hash: to, has_kinetics: kinetics, microreactions: [],
}) as unknown as NetworkChannel

// Four channels: two isomerizations, an association and a dissociation; two mechanisms.
const CHANNELS = [
    channel("isomerization", "elementary", "h_a", "h_b"),
    channel("isomerization", "elementary", "h_b", "h_d", false),
    channel("association", "elementary", "h_c", "h_a"),
    channel("dissociation", "barrierless", "h_a", "h_c"),
]

function show(search = "") {
    return render(
        <MemoryRouter initialEntries={[`/${search}`]}>
            <NetworkChannelsTable channels={CHANNELS} states={STATES} />
            <NetworkStatesTable states={STATES} />
            <LocationProbe />
            <Announcer />
        </MemoryRouter>,
    )
}

function BackButton() {
    const navigate = useNavigate()
    return <button type="button" onClick={() => navigate(-1)}>Go back</button>
}

const channelsTable = () => screen.getByRole("table", { name: "Channels in this network" })
const rows = () => within(channelsTable()).getAllByRole("row").slice(1).map((row) => row.id)
/** The toolbar button of a facet; `nth` picks the toolbar (the channels' first, the states' second). */
const facetButton = (name: RegExp, nth = 0) => screen.getAllByRole("button", { name }).filter((button) => !button.closest("table"))[nth]
async function tick(user: ReturnType<typeof userEvent.setup>, facet: RegExp, option: RegExp, nth = 0) {
    await user.click(facetButton(facet, nth))
    await user.click(screen.getByRole("checkbox", { name: option }))
}

describe("NetworkChannelsTable: filters", () => {
    it("keeps the table id, the row ids and the caption the map links point at", () => {
        show()
        expect(channelsTable()).toHaveAttribute("id", "network-channels-table")
        expect(rows()).toEqual(["channel-row-0", "channel-row-1", "channel-row-2", "channel-row-3"])
        expect(channelsTable().querySelector("caption")).toHaveTextContent("Channels in this network")
    })

    it("filters by kind, with a chip and a count", async () => {
        const user = userEvent.setup()
        show()
        await tick(user, /^Kind/, /^association/)
        expect(rows()).toEqual(["channel-row-2"])
        expect(screen.getByText("Showing 1 of 4 records")).toBeInTheDocument()
        expect(screen.getByRole("button", { name: /Remove filter Kind: association/ })).toBeInTheDocument()
        expect(screen.getByTestId("location-search")).toHaveTextContent("chan.kind=association")
    })

    it("filters by mechanism, from and to, each one on its own and all together", async () => {
        const user = userEvent.setup()
        show()
        await tick(user, /^Mechanism/, /^barrierless/)
        expect(rows()).toEqual(["channel-row-3"])
        await user.click(screen.getByRole("button", { name: /Clear all/ }))
        await tick(user, /^From/, /^well A/)
        expect(rows()).toEqual(["channel-row-0", "channel-row-3"])
        await user.click(screen.getByRole("button", { name: /Clear all/ }))
        await tick(user, /^To/, /^well B/)
        expect(rows()).toEqual(["channel-row-0"])
        expect(screen.getByTestId("location-search")).toHaveTextContent("chan.to=h_b")
        await tick(user, /^From/, /^well A/)
        await tick(user, /^Kind/, /^isomerization/)
        expect(rows()).toEqual(["channel-row-0"])
    })

    it("filters by whether a rate is deposited", async () => {
        const user = userEvent.setup()
        show()
        await tick(user, /^Rate/, /^not deposited/)
        expect(rows()).toEqual(["channel-row-1"])
    })

    it("filters the states by kind", async () => {
        const user = userEvent.setup()
        show()
        const statesTable = () => screen.getByRole("table", { name: "States in this network" })
        expect(within(statesTable()).getAllByRole("row")).toHaveLength(1 + 4)
        await tick(user, /^Kind/, /^bimolecular/, 1)
        expect(within(statesTable()).getAllByRole("row")).toHaveLength(1 + 1)
        expect(within(statesTable()).getByText("A + B")).toBeInTheDocument()
        expect(rows()).toHaveLength(4)
    })

    it("is clean for axe with a menu open, and Escape closes it and returns focus to its button", async () => {
        const user = userEvent.setup()
        const { container } = show()
        const button = facetButton(/^Kind/)
        await user.click(button)
        expect(screen.getByRole("checkbox", { name: /^association/ })).toBeInTheDocument()
        await expectNoAxeViolations(container)
        await user.keyboard("{Escape}")
        expect(screen.queryByRole("checkbox", { name: /^association/ })).toBeNull()
        expect(button).toHaveFocus()
    })
})

describe("NetworkChannelsTable: a link to a row the filters hide", () => {
    it("clears the filters so the row exists, and keeps the link", async () => {
        show("?chan.kind=association#channel-row-0")
        // The row the link names is hidden by the filter; the table brings it back.
        await waitFor(() => expect(document.getElementById("channel-row-0")).not.toBeNull())
        expect(rows()).toHaveLength(4)
        expect(screen.getByTestId("location-search")).not.toHaveTextContent("chan.kind")
    })

    it("announces the clearing with the row's name", async () => {
        show("?chan.kind=association#channel-row-0")
        await waitFor(() => expect(document.getElementById("channel-row-0")).not.toBeNull())
        expect(await screen.findByText("Filters cleared to show channel 1")).toBeInTheDocument()
    })

    it("lets Back return to the filtered list from an in-page link, and does not clear the filters again", async () => {
        const user = userEvent.setup()
        render(
            <MemoryRouter initialEntries={["/?chan.kind=association"]}>
                <Link to={{ search: "?chan.kind=association", hash: "#channel-row-0" }}>Show channel 1</Link>
                <BackButton />
                <NetworkChannelsTable channels={CHANNELS} states={STATES} />
                <LocationProbe />
                <Announcer />
            </MemoryRouter>,
        )
        expect(rows()).toEqual(["channel-row-2"])
        await user.click(screen.getByRole("link", { name: "Show channel 1" }))
        await waitFor(() => expect(rows()).toHaveLength(4))
        await user.click(screen.getByRole("button", { name: "Go back" }))
        await waitFor(() => expect(rows()).toEqual(["channel-row-2"]))
        await new Promise((resolve) => setTimeout(resolve, 20))
        expect(rows()).toEqual(["channel-row-2"])
        expect(screen.getByTestId("location-search")).toHaveTextContent("chan.kind=association")
    })

    it("leaves the filters alone for a link to a row they show", async () => {
        show("?chan.kind=association#channel-row-2")
        expect(rows()).toEqual(["channel-row-2"])
        await new Promise((resolve) => setTimeout(resolve, 20))
        expect(screen.getByTestId("location-search")).toHaveTextContent("chan.kind=association")
    })

    it("leaves the filters alone for a link to something else on the page", async () => {
        show("?chan.kind=association#elsewhere")
        await new Promise((resolve) => setTimeout(resolve, 20))
        expect(rows()).toEqual(["channel-row-2"])
    })
})
