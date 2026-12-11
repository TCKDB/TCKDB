import type { ReactNode } from "react"
import { parseTitle, type TitleNode } from "../domain/literatureTitle"
import "../literature-title.css"

function render(nodes: TitleNode[]): ReactNode[] {
    return nodes.map((node, index) => {
        if (node.kind === "text") return node.text
        const children = render(node.children)
        switch (node.tag) {
            case "sub": return <sub key={index}>{children}</sub>
            case "sup": return <sup key={index}>{children}</sup>
            case "i": return <i key={index}>{children}</i>
            case "b": return <b key={index}>{children}</b>
            case "sc": return <span key={index} className="literature-title-sc">{children}</span>
        }
    })
}

/**
 * A registry title with its inline markup shown: `N<sub>2</sub>H<sub>3</sub>` reads N₂H₃. Only `sub`, `sup`, `i`,
 * `b` and `sc` become elements; any other markup is printed as text. See `literatureTitle.ts`.
 */
export function LiteratureTitle({ title }: { title: string }) {
    return <>{render(parseTitle(title))}</>
}
