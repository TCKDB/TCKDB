// A registry title carries inline markup (`N<sub>2</sub>H<sub>3</sub>`). The page shows the five tags below as
// elements and every other `<...>` as text; it never hands server text to the DOM as HTML.

export const TITLE_TAGS = ["sub", "sup", "i", "b", "sc"] as const
export type TitleTag = (typeof TITLE_TAGS)[number]

export type TitleNode =
    | { kind: "text"; text: string }
    | { kind: "tag"; tag: TitleTag; children: TitleNode[] }

// Exactly the stored form: lower case, no attributes. Anything else stays text.
const ALLOWED_TAG = /<(\/?)(sub|sup|i|b|sc)>/g
// Markup the plain-text form strips: the five tags, `jats:`/`mml:` names, and the HTML/JATS/MathML inline names the
// backend (`literature_title.py`) strips. Any other `<...>` ("T<Tc and P>Pc") is text.
const KNOWN_TAG = new RegExp(
    "</?(?:(?:jats|mml):[A-Za-z][\\w.-]*|(?:sub|sup|i|b|sc|span|em|strong|a|u|s|strike|del|ins|small|big|tt|code|kbd|var|mark|abbr|cite|q|font|br|wbr|p|div|nobr|bdi|bdo|italic|bold|underline|monospace|roman|sans-serif|scp|math|mi|mn|mo|ms|mtext|mrow|msub|msup|msubsup|mfrac|mover|munder|munderover|msqrt|mroot|mstyle|mspace))(?:\\s[^<>]*)?/?>",
    "gi",
)
const ENTITY = /&(?:#(\d{1,7})|#[xX]([0-9a-fA-F]{1,6})|(amp|lt|gt|quot|apos|nbsp));/g
const NAMED: Record<string, string> = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " " }

/** Decode the entities Crossref leaves in titles, once: `&amp;lt;` becomes `&lt;`, not `<`. */
export function decodeEntities(text: string): string {
    return text.replace(ENTITY, (whole, dec: string | undefined, hex: string | undefined, name: string | undefined) => {
        if (name !== undefined) return NAMED[name]
        const code = dec !== undefined ? Number(dec) : parseInt(hex as string, 16)
        return code > 0 && code <= 0x10ffff && !(code >= 0xd800 && code <= 0xdfff) ? String.fromCodePoint(code) : whole
    })
}

function push(list: TitleNode[], ...nodes: TitleNode[]) {
    for (const node of nodes) {
        const last = list[list.length - 1]
        if (node.kind === "text" && last?.kind === "text") last.text += node.text
        else list.push(node.kind === "text" ? { ...node } : node)
    }
}

/**
 * The title as nodes: allow-listed, balanced tags become `tag` nodes, everything else (a stray or unknown tag, a
 * `<script>`, an `<img onerror=...>`) is kept as literal text. Entities are decoded in text only.
 */
export function parseTitle(title: string): TitleNode[] {
    const root: TitleNode[] = []
    const stack: { tag: TitleTag; children: TitleNode[] }[] = []
    const into = () => (stack.length ? stack[stack.length - 1].children : root)
    const addText = (text: string) => {
        if (text) push(into(), { kind: "text", text })
    }
    let position = 0
    for (const match of title.matchAll(ALLOWED_TAG)) {
        addText(decodeEntities(title.slice(position, match.index)))
        position = match.index + match[0].length
        const tag = match[2] as TitleTag
        if (match[1] === "") {
            stack.push({ tag, children: [] })
        } else if (stack.length && stack[stack.length - 1].tag === tag) {
            const done = stack.pop() as { tag: TitleTag; children: TitleNode[] }
            push(into(), { kind: "tag", tag, children: done.children })
        } else {
            addText(match[0])
        }
    }
    addText(decodeEntities(title.slice(position)))
    // A tag that never closed is text: its opening tag, then what it held.
    while (stack.length) {
        const open = stack.pop() as { tag: TitleTag; children: TitleNode[] }
        push(into(), { kind: "text", text: `<${open.tag}>` }, ...open.children)
    }
    return root
}

/** The title for places that hold no markup (a select option, a text export): no tags, entities decoded. */
export function plainTitle(title: string): string {
    return decodeEntities(title.replace(KNOWN_TAG, "")).replace(/\s+/g, " ").trim()
}
