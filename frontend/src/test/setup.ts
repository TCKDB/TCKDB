import "@testing-library/jest-dom/vitest"
import { afterEach } from "vitest"
import { configure } from "@testing-library/react"
import { resetAllRequestCaches } from "../api/requestCache"
import { forgetPendingSearch } from "../components/table/pendingSearch"
import { forgetCheckedLinks } from "../components/table/useTableUrlState"
import { resetAnnouncer } from "../hooks/useAnnounce"

/**
 * Testing Library's default `asyncUtilTimeout` is 1000ms, which is tuned for
 * a component resolving a promise, not for this suite's shape: render →
 * React Query → MSW intercept → resolve → re-render, in jsdom, under vitest's
 * file-level parallelism.
 *
 * That budget is comfortable on a 20-core workstation and not on a 4-vCPU CI
 * runner. The symptom is a `findBy*` timing out with the page still showing
 * its loading state — the data was on its way, the window closed first. It shows
 * up under full-suite load (e.g. in `SpeciesEntryPage` and
 * `SpeciesOverviewPage` tests), not reproducibly in isolation.
 *
 * This raises the window; it does not weaken any assertion. Every query still
 * has to find its element and every expectation still has to hold — a genuinely
 * broken render fails at 5000ms exactly as it failed at 1000ms, just later.
 * What it stops is a *passing* render being reported as a failure because a
 * shared runner was busy. These are jsdom tests against a mocked network, so
 * the number measures scheduler latency, not application performance, and
 * treating it as a performance guard would be reading it for something it
 * cannot tell you.
 */
configure({ asyncUtilTimeout: 5000 })

/**
 * `api/requestCache.ts` caches successful responses across component
 * remounts by design (that's the point -- see its own docstring). In tests,
 * most files reuse the same fixture ref (`entryRef`, `groupOneRef`, ...)
 * across many `it()` blocks in the same file, each rendering fresh with its
 * own MSW handlers. Without a reset here, only the first render per ref
 * per file would ever reach those handlers -- every later one would
 * silently replay whatever the first render cached, which is correct
 * production behavior but wrong test isolation. Global, not per-file,
 * because the cache itself is module-level/global in production.
 */
afterEach(() => {
    resetAllRequestCaches()
    // A table's link is checked once per page load; each test is a fresh page load.
    forgetCheckedLinks()
    forgetPendingSearch()
    // The live region is module state; a message announced by one test must not reach the next.
    resetAnnouncer()
    // A title left by one test must not satisfy the next test's assertion.
    document.title = ""
})
