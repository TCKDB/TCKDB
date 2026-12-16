import { describe, expect, it } from "vitest"
import { AuthApiError } from "./authApi"
import { FieldRefusalError, FORM_LEVEL, readRefusal } from "./fieldRefusal"

function json(body: unknown, status: number) {
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
}

describe("readRefusal", () => {
    it("turns a 422 list into one message per field, keyed by the last named segment", async () => {
        const refusal = await readRefusal(json({
            code: "request_validation_error",
            detail: [
                { loc: ["body", "email"], msg: "Value error, not a valid email address", type: "value_error" },
                { loc: ["body", "orcid"], msg: "Value error, not a valid ORCID iD", type: "value_error" },
                { loc: ["body"], msg: "Value error, name exactly one of group_ref and proposed_group_name", type: "value_error" },
            ],
            context: {},
        }, 422))
        expect(refusal).toBeInstanceOf(FieldRefusalError)
        expect(refusal).toBeInstanceOf(AuthApiError)
        expect(refusal.status).toBe(422)
        expect(refusal.fields).toEqual({
            email: "not a valid email address",
            orcid: "not a valid ORCID iD",
            [FORM_LEVEL]: "name exactly one of group_ref and proposed_group_name",
        })
    })

    it("keeps the first message when a field is refused twice", async () => {
        const refusal = await readRefusal(json({
            detail: [
                { loc: ["body", "password"], msg: "String should have at least 8 characters", type: "string_too_short" },
                { loc: ["body", "password"], msg: "second", type: "x" },
            ],
        }, 422))
        expect(refusal.fields).toEqual({ password: "String should have at least 8 characters" })
    })

    it("strips the code prefix from a string detail and keeps the code", async () => {
        const refusal = await readRefusal(json(
            { code: "group_not_found", detail: "group_not_found: No such group.", context: {} }, 404,
        ))
        expect(refusal.code).toBe("group_not_found")
        expect(refusal.message).toBe("No such group.")
        expect(refusal.fields).toEqual({})
    })

    it("keeps retry_after_seconds from a 429", async () => {
        const refusal = await readRefusal(json({
            detail: "Too many requests.", code: "rate_limit_exceeded",
            context: { bucket: "b", retry_after_seconds: 1800 },
        }, 429))
        expect(refusal.status).toBe(429)
        expect(refusal.context?.retry_after_seconds).toBe(1800)
    })

    it("falls back to the status text for a body that is not JSON", async () => {
        const refusal = await readRefusal(new Response("<html>gateway</html>", { status: 502, statusText: "Bad Gateway" }))
        expect(refusal.status).toBe(502)
        expect(refusal.message).toBe("Bad Gateway")
        expect(refusal.fields).toEqual({})
    })
})
