import { describe, expect, it } from "vitest"
import {
    EMPTY_BROWSE_FILTERS,
    buildReactionBrowseQuery,
    buildSpeciesBrowseQuery,
    buildTransitionStateBrowseQuery,
} from "./browseApi"
import type { BrowseFilters } from "./browseApi"
import { levelOfTheoryBrowseQuery } from "./methodsApi"
import { pageQuery } from "../domain/paging"

/**
 * The backend refuses a query key its route does not declare (422 `unknown_query_parameter`), so every key the site
 * sends must be one the OpenAPI golden declares for that path. The golden is read as text (`import.meta.glob`, no
 * `node:fs` under src/); a match count other than one fails rather than passing with nothing to compare.
 */
const GOLDEN_FILES = import.meta.glob("../../../backend/tests/api/golden/openapi.json", { query: "?raw", import: "default", eager: true }) as Record<string, string>

type Operation = { parameters?: { name: string; in: string }[] }
function declaredGetKeys(): Map<string, Set<string>> {
    const files = Object.values(GOLDEN_FILES)
    expect(files, "the OpenAPI golden").toHaveLength(1)
    const paths = (JSON.parse(files[0]) as { paths: Record<string, { get?: Operation }> }).paths
    const keys = new Map<string, Set<string>>()
    for (const [path, item] of Object.entries(paths)) {
        if (item.get) keys.set(path, new Set((item.get.parameters ?? []).filter((p) => p.in === "query").map((p) => p.name)))
    }
    return keys
}

function stray(path: string, query: URLSearchParams): string[] {
    const declared = declaredGetKeys().get(path)
    expect(declared, `${path} is a GET route in the golden`).toBeDefined()
    return [...new Set(query.keys())].filter((key) => !declared!.has(key)).sort()
}

const EVERY_FILTER: BrowseFilters = {
    charge: "0", multiplicity: "1", minReviewStatus: "approved", includeRejected: true, includeDeprecated: true,
    formula: "CH4", elements: "C,H", elemMode: "any", minHeavyAtoms: "1", maxHeavyAtoms: "9", electronicStateKind: "ground",
    queryStructure: "C", queryIsSmarts: false, structureMode: "similarity", similarityThreshold: "0.5",
    status: "ok", method: "wb97xd", basis: "def2-tzvp", software: "orca", softwareVersion: "6", workflowTool: "arc", workflowToolVersion: "1",
    hasOpt: "true", hasFreq: "true", hasSp: "true", hasIrc: "true", hasPathSearch: "true", hasGeometryValidation: "true", hasScfStability: "true",
    participantSmiles: "C", family: "H_Abstraction",
    reactantSmiles: "C,[OH]", productSmiles: "[CH3]", orientation: "any", hasKinetics: "true", hasTransitionState: "true",
}

describe("the browse builders send only keys their route declares", () => {
    it.each([
        ["species", "/api/v1/scientific/species/browse", () => buildSpeciesBrowseQuery("species", EVERY_FILTER, 0, 25)],
        ["species (SMARTS)", "/api/v1/scientific/species/browse", () => buildSpeciesBrowseQuery("vdw", { ...EVERY_FILTER, queryIsSmarts: true }, 0, 25)],
        ["transition states", "/api/v1/scientific/transition-states/browse", () => buildTransitionStateBrowseQuery(EVERY_FILTER, 0, 25)],
        ["reactions", "/api/v1/scientific/reactions/browse", () => buildReactionBrowseQuery(EVERY_FILTER, 0, 25)],
        ["levels of theory", "/api/v1/scientific/level-of-theories/browse", () => levelOfTheoryBrowseQuery({ coreTreatment: "frozen_core" }, { offset: 0, limit: 50 })],
    ])("%s", (_name, path, build) => {
        const query = build()
        expect([...query.keys()].length).toBeGreaterThan(2)
        expect(stray(path, query)).toEqual([])
    })

    it("an empty filter set still sends only paging keys", () => {
        expect(stray("/api/v1/scientific/species/browse", buildSpeciesBrowseQuery("species", EMPTY_BROWSE_FILTERS, 0, 25))).toEqual([])
        expect(stray("/api/v1/scientific/reactions/browse", pageQuery({ offset: 0, limit: 5 }))).toEqual([])
    })

    it("kills: a key the route does not declare is reported", () => {
        const query = buildReactionBrowseQuery(EMPTY_BROWSE_FILTERS, 0, 25)
        query.set("charge", "0")
        expect(stray("/api/v1/scientific/reactions/browse", query)).toEqual(["charge"])
    })
})

describe("every query key written in the API modules is declared by some GET route", () => {
    const SOURCES = import.meta.glob(["./*.ts", "!./*.test.ts"], { query: "?raw", import: "default", eager: true }) as Record<string, string>
    const KEY_LITERAL = /\.(?:set|append)\(\s*"([a-z_]+)"/g
    const OBJECT_KEYS = /new URLSearchParams\(\{([^}]*)\}\)/g

    function keysWritten(source: string): Set<string> {
        const keys = new Set<string>()
        for (const match of source.matchAll(KEY_LITERAL)) keys.add(match[1])
        for (const match of source.matchAll(OBJECT_KEYS)) {
            for (const entry of match[1].split(",")) {
                const name = entry.split(":")[0].trim()
                if (/^[a-z_]+$/.test(name)) keys.add(name)
            }
        }
        return keys
    }

    it("reads the modules it checks", () => {
        expect(Object.keys(SOURCES).length).toBeGreaterThan(20)
        expect(keysWritten('q.set("limit", "1"); new URLSearchParams({ species_ref: ref, limit: "1" })')).toEqual(new Set(["limit", "species_ref"]))
    })

    it("names no key that no route declares", () => {
        const everyDeclared = new Set([...declaredGetKeys().values()].flatMap((keys) => [...keys]))
        const unknown = Object.entries(SOURCES).flatMap(([file, source]) =>
            [...keysWritten(source)].filter((key) => !everyDeclared.has(key)).map((key) => `${file}: ${key}`))
        expect(unknown).toEqual([])
    })
})

describe("the review queue read sends only keys its route declares", () => {
    it("every option, order included", async () => {
        const { listReviewQueue } = await import("./recordReviewsApi")
        const seen: URLSearchParams[] = []
        const original = globalThis.fetch
        globalThis.fetch = (async (input: RequestInfo | URL) => {
            seen.push(new URL(String(input), "http://localhost").searchParams)
            return new Response(JSON.stringify({ subjects: [], subject_total: 0, record_total: 0, offset: 0, limit: 50 }), { status: 200 })
        }) as typeof fetch
        try {
            await listReviewQueue({ status: "approved", recordType: "thermo", submissionId: 7, order: "flagged_first", limit: 50, offset: 50 })
        } finally {
            globalThis.fetch = original
        }
        expect(seen).toHaveLength(1)
        expect(seen[0].get("order")).toBe("flagged_first")
        expect(stray("/api/v1/record-reviews/queue", seen[0])).toEqual([])
    })
})
