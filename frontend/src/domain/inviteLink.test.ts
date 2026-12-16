import { afterEach, describe, expect, it } from "vitest"
import { inviteLinkFor, parseInviteInput, readInviteTokenFromLocation, stripInviteFragment } from "./inviteLink"

afterEach(() => window.history.replaceState(null, "", "/"))

describe("inviteLinkFor", () => {
    it("puts the token in the fragment of the invite page, never in the path or query", () => {
        const link = inviteLinkFor("tckinv_abc")
        const url = new URL(link)
        expect(url.origin).toBe(window.location.origin)
        expect(url.pathname).toBe("/invite")
        expect(url.search).toBe("")
        expect(url.hash).toBe("#tckinv_abc")
    })
})

describe("parseInviteInput", () => {
    it("takes the token from a pasted link", () => {
        expect(parseInviteInput("https://tckdb.example/invite#tckinv_abc")).toBe("tckinv_abc")
        expect(parseInviteInput("  https://tckdb.example/invite#tckinv_abc \n")).toBe("tckinv_abc")
    })
    it("takes a bare token as it is", () => {
        expect(parseInviteInput("tckinv_abc")).toBe("tckinv_abc")
    })
    it("gives nothing for blank input or a link with an empty fragment", () => {
        expect(parseInviteInput("   ")).toBeNull()
        expect(parseInviteInput("https://tckdb.example/invite#")).toBeNull()
    })
})

describe("the address bar", () => {
    it("reads the token from the fragment, and stripping removes it from the address and the history entry", () => {
        window.history.replaceState(null, "", "/invite#tckinv_abc")
        expect(readInviteTokenFromLocation()).toBe("tckinv_abc")
        stripInviteFragment()
        expect(window.location.hash).toBe("")
        expect(window.location.pathname).toBe("/invite")
        expect(readInviteTokenFromLocation()).toBeNull()
    })
})
