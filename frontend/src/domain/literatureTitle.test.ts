import { describe, expect, it } from "vitest"
import { decodeEntities, parseTitle, plainTitle } from "./literatureTitle"
import { publicCitationText } from "./literatureCitation"

const N2H3 = "Pressure-dependent kinetic analysis of the N<sub>2</sub>H<sub>3</sub> potential energy surface"

describe("parseTitle", () => {
    it("turns the allow-listed tags into nodes", () => {
        expect(parseTitle("N<sub>2</sub>H")).toEqual([
            { kind: "text", text: "N" },
            { kind: "tag", tag: "sub", children: [{ kind: "text", text: "2" }] },
            { kind: "text", text: "H" },
        ])
    })

    it("nests tags", () => {
        expect(parseTitle("<i>a <b>b</b></i>")).toEqual([
            {
                kind: "tag",
                tag: "i",
                children: [
                    { kind: "text", text: "a " },
                    { kind: "tag", tag: "b", children: [{ kind: "text", text: "b" }] },
                ],
            },
        ])
    })

    it.each([
        ["<script>alert(1)</script>", "<script>alert(1)</script>"],
        ['<img src=x onerror="alert(1)">', '<img src=x onerror="alert(1)">'],
        ['<sub onclick="x">2</sub>', '<sub onclick="x">2</sub>'],
        ["<SUB>2</SUB>", "<SUB>2</SUB>"],
        ["<jats:sub>2</jats:sub>", "<jats:sub>2</jats:sub>"],
    ])("keeps %s as text", (title, text) => {
        expect(parseTitle(title)).toEqual([{ kind: "text", text }])
    })

    it("keeps an unclosed or stray allowed tag as text, with its content", () => {
        expect(parseTitle("H<sub>2 O")).toEqual([{ kind: "text", text: "H<sub>2 O" }])
        expect(parseTitle("H2</sub> O")).toEqual([{ kind: "text", text: "H2</sub> O" }])
    })

    it("does not open a tag a mis-nested close tried to shut", () => {
        const nodes = parseTitle("<i><b>x</i></b>")
        expect(JSON.stringify(nodes)).not.toContain('"tag":"i"')
    })

    it("decodes entities in text and does not decode twice", () => {
        expect(decodeEntities("Kinetics &amp; rates &lt;3 &#8322; &#x2082; &amp;lt;")).toBe("Kinetics & rates <3 ₂ ₂ &lt;")
        expect(decodeEntities("&#0; &#xD800; &bogus;")).toBe("&#0; &#xD800; &bogus;")
    })
})

describe("plainTitle", () => {
    it("drops the tags and keeps the digits", () => {
        expect(plainTitle(N2H3)).toBe("Pressure-dependent kinetic analysis of the N2H3 potential energy surface")
    })

    it("drops the known markup and decodes entities", () => {
        expect(plainTitle("A &amp; B <span class=x>c</span> <jats:italic>d</jats:italic> <mml:mi>e</mml:mi>")).toBe("A & B c d e")
    })

    it.each([
        "Rate constants for T<Tc and P>Pc",
        "Kinetics of x<y and z>w",
        "a < b > c",
        "<script>x</script>",
        '<img src=x onerror="y">',
    ])("keeps %s, which is not known markup, as text", (text) => {
        expect(plainTitle(text)).toBe(text)
        expect(parseTitle(text)).toEqual([{ kind: "text", text }])
    })

    it("is what a select option shows for a resolved citation", () => {
        expect(publicCitationText({ literature_ref: "lit_x", title: N2H3, title_source: "resolved_metadata" })).toBe(
            "Pressure-dependent kinetic analysis of the N2H3 potential energy surface",
        )
    })

    it("still falls back to the identifier for a depositor-typed title", () => {
        expect(publicCitationText({ literature_ref: "lit_x", title: "<i>typed</i>", title_source: "depositor_supplied" })).toBe("lit_x")
    })
})

const sources = import.meta.glob(["../**/*.ts", "../**/*.tsx", "!../**/*.test.ts", "!../**/*.test.tsx"], {
    query: "?raw",
    import: "default",
    eager: true,
}) as Record<string, string>

describe("server text never reaches the DOM as HTML", () => {
    it("no source file sets innerHTML", () => {
        expect(Object.keys(sources).length).toBeGreaterThan(50)
        const offenders = Object.entries(sources)
            .filter(([, text]) => /dangerouslySetInnerHTML|\.innerHTML\s*=/.test(text))
            .map(([path]) => path)
        expect(offenders).toEqual([])
    })
})
