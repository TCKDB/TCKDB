import { onTestFinished } from "vitest"
import type { SetupServer } from "msw/node"

/**
 * Records every request the app starts to `pathname`, so a test can assert none was made.
 *
 * A handler that throws cannot do this: the app catches the failed request and shows its own
 * error message, or never awaits it, and the test passes either way. Recording the request
 * itself does not depend on what the app does with the response. Give the endpoint a normal
 * handler as well, so a request that does happen answers instead of failing the test by accident.
 * The listener is removed when the test finishes.
 */
export function forbidRequests(server: SetupServer, pathname: string): string[] {
    const calls: string[] = []
    const listener = ({ request }: { request: Request }) => {
        if (new URL(request.url).pathname === pathname) calls.push(request.url)
    }
    server.events.on("request:start", listener)
    onTestFinished(() => { server.events.removeListener("request:start", listener) })
    return calls
}
