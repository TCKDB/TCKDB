import { inlineQualifiers, levelLine } from "../../domain/levelLabel"
import { familyToken, levelFamily, versionOf, versionOptionLabel, versionToken, type Program } from "../../domain/methodSummary"
import { reviewWord } from "../../domain/reviewWords"
import { KIND_ORDER, kindWords, type ShapeItem } from "../../domain/shapeTable"
import { NONE_VALUE, type FacetDef } from "./columns"
import { listOptions } from "./facetOptions"

const kind: FacetDef<ShapeItem> = {
    id: "kind",
    label: "Kind",
    chipLabel: "Kind",
    values: (item) => [item.type],
    options: (items) => {
        const types = [...new Set(items.map((item) => item.type))]
        const rank = (type: string) => (KIND_ORDER.includes(type) ? KIND_ORDER.indexOf(type) : KIND_ORDER.length)
        return types
            .sort((a, b) => rank(a) - rank(b) || kindWords(a).localeCompare(kindWords(b), "en"))
            .map((type) => ({ id: type, tokens: [type], label: kindWords(type) }))
    },
}

const NO_LEVEL = "level not recorded"

/**
 * One option per level family, named by the catalogue spelling the entry tables print: spellings the catalogue names
 * alike and spin treatments of one level share an option. Levels that still read alike get the qualifier that tells
 * them apart, the same words the level choices use.
 */
const level: FacetDef<ShapeItem> = {
    id: "level",
    label: "Level of theory",
    chipLabel: "Level of theory",
    values: (item) => [item.level ? familyToken(item.level) : NONE_VALUE],
    options: (items) => {
        const levels = items.flatMap((item) => (item.level ? [item.level] : []))
        const inline = inlineQualifiers(levels.map(levelFamily))
        const words = new Map<string, string>()
        for (const item of items) {
            const token = item.level ? familyToken(item.level) : NONE_VALUE
            if (!words.has(token)) words.set(token, item.level ? levelLine(levelFamily(item.level), inline) : NO_LEVEL)
        }
        return listOptions(words)
    },
    // An older link named a level by its ref, or by its stored label when it had no ref.
    legacy: (items, value) => [...new Set(items.flatMap((item) => (
        item.level && (item.levelRef === value || item.levelLabel === value) ? [familyToken(item.level)] : []
    )))],
}

const program: FacetDef<ShapeItem> = {
    id: "program",
    label: "Electronic structure program",
    chipLabel: "Electronic structure program",
    values: (item) => [item.programName ?? NONE_VALUE],
    options: (items) => listOptions(items.map((item) => (item.programName ? [item.programName, item.programName] as const : [NONE_VALUE, "none recorded"] as const))),
}

/** The release a calculation ran under; null when it names no program. */
const releaseOf = (item: ShapeItem): Program | null => (item.programName ? { name: item.programName, version: item.programVersion, ref: null } : null)

/** One option per program name and version, so two programs at one version are told apart and one program's releases are listed under it. */
const version: FacetDef<ShapeItem> = {
    id: "version",
    label: "Program version",
    chipLabel: "Program version",
    more: true,
    values: (item) => {
        const release = releaseOf(item)
        return release ? [versionToken(release)] : []
    },
    options: (items) => listOptions(items.flatMap((item) => {
        const release = releaseOf(item)
        return release ? [[versionToken(release), versionOptionLabel(release)] as const] : []
    })),
    // An older link named a bare version, whatever the program, or none for a release without one.
    legacy: (items, value) => {
        const wanted = value === NONE_VALUE ? null : versionOf({ name: "", version: value, ref: null })
        if (value !== NONE_VALUE && wanted === null) return []
        return [...new Set(items.flatMap((item) => releaseOf(item) ?? []).filter((release) => versionOf(release) === wanted).map(versionToken))]
    },
}

const status: FacetDef<ShapeItem> = {
    id: "status",
    label: "Review status",
    chipLabel: "Review status",
    values: (item) => [item.review ?? NONE_VALUE],
    options: (items) => listOptions(items.map((item) => (item.review ? [item.review, reviewWord(item.review)] as const : [NONE_VALUE, "not recorded"] as const))),
}

/** The filters above the table of a shape's calculations, in the order the toolbar lists them. */
export const SHAPE_FACETS: readonly FacetDef<ShapeItem>[] = [kind, level, program, version, status]

/** Words for an option, by facet and token, that an earlier view of this table named. */
export type OptionNames = ReadonlyMap<string, string>

export const optionNameKey = (facetId: string, token: string): string => `${facetId}\n${token}`

/** A ticked value no calculation has is still listed, so it can be unticked; it keeps the words it was offered with, else says it is not on this shape. */
export const orphanLabel = (facetId: string, token: string, names: OptionNames): string => {
    const known = names.get(optionNameKey(facetId, token))
    if (known) return known
    if (token === NONE_VALUE) return facetId === "status" ? "not recorded" : "none recorded"
    if (facetId === "kind") return kindWords(token)
    if (facetId === "status") return reviewWord(token)
    return facetId === "level" ? "a level not on this shape" : token
}

/**
 * The shape facets for one shape's table, which also know the other shapes of the page: an option only another shape
 * has is listed with no count, so the table shows it only while it is ticked, in the words the other shape gives it. A
 * level named by an older link's ref is found among this shape's calculations and the others'.
 */
export function shapeFacetsFor(others: readonly ShapeItem[]): readonly FacetDef<ShapeItem>[] {
    return SHAPE_FACETS.map((facet) => ({
        ...facet,
        options: (rows: readonly ShapeItem[]) => facet.options([...rows, ...others]),
        legacy: facet.legacy ? (rows: readonly ShapeItem[], value: string, role: string | null) => facet.legacy?.([...rows, ...others], value, role) ?? [] : undefined,
        orphan: (token: string) => orphanLabel(facet.id, token, new Map()),
    }))
}
