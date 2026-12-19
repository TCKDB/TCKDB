#!/usr/bin/env node
// Runs axe's label-content-name-mismatch and target-size rules in real Chrome (jsdom cannot measure either).
// Usage: node scripts/a11y/axe-rules.mjs --base http://localhost:5173 [--out FILE.json] [--chrome PATH] [--port 9344] /route ...
// Each route is loaded at 1280x800 and 390x844 and checked twice: as loaded, then with every <details> opened and every
// "details" toggle button clicked. Counts and the offending nodes are printed; the exit code is 1 when any violation is found.
import { spawn } from "node:child_process"
import { createRequire } from "node:module"
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

const VIEWPORTS = [
    { name: "1280", width: 1280, height: 800, mobile: false },
    { name: "390", width: 390, height: 844, mobile: true },
]
const RULES = ["label-content-name-mismatch", "target-size"]
const READY_PROBE = `(() => !!document.querySelector("main h1") && !document.querySelector("main [aria-busy='true']"))()`

const args = process.argv.slice(2)
const options = { base: "http://localhost:5173", chrome: "google-chrome-stable", port: "9344", timeout: "20000" }
const routes = []
for (let i = 0; i < args.length; i++) {
    if (args[i].startsWith("--")) options[args[i].slice(2)] = args[++i]
    else routes.push(args[i])
}
if (routes.length === 0) {
    console.error("Give at least one route, e.g. /methods")
    process.exit(2)
}
const axeSource = readFileSync(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8")

const OPEN_ALL = `(() => {
    let opened = 0
    for (const d of document.querySelectorAll("details:not([open])")) { d.open = true; opened++ }
    for (const b of document.querySelectorAll("button.level-label-toggle[aria-expanded='false']")) { b.click(); opened++ }
    return opened
})()`
// A fixed bar (the phone tab bar, the sticky header) can cover or crowd a target that sits at the edge of the first screen, and axe
// then reports it as obscured or too close to a neighbour. Each undersized target is scrolled to the middle of the screen and checked again; only a target
// that still fails there is counted as a violation; one that passes there is counted and listed as scroll-cleared, so the
// target a fixed bar overlaps stays visible in the output.
const RUN_AXE = `(async () => {
    const config = {
        runOnly: { type: "rule", values: ${JSON.stringify(RULES)} },
        rules: { "label-content-name-mismatch": { enabled: true }, "target-size": { enabled: true } },
    }
    const result = await axe.run(document, config)
    const pick = (list) => list.flatMap((rule) => rule.nodes.map((n) => ({ rule: rule.id, target: n.target.join(" "), selector: n.target.length === 1 ? n.target[0] : null, html: n.html.slice(0, 160), why: (n.any.concat(n.all, n.none)[0] || {}).message })))
    const violations = []
    const cleared = []
    for (const v of pick(result.violations)) {
        const el = v.selector ? document.querySelector(v.selector) : null
        if (el && v.rule === "target-size") {
            el.scrollIntoView({ block: "center" })
            await new Promise((r) => setTimeout(r, 100))
            const again = await axe.run(el, config)
            window.scrollTo(0, 0)
            if (again.violations.length === 0) { cleared.push(v); continue }
        }
        violations.push(v)
    }
    return { violations, incomplete: pick(result.incomplete), cleared }
})()`

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const profile = mkdtempSync(join(tmpdir(), "axe-rules-"))
const chrome = spawn(options.chrome, ["--headless=new", `--remote-debugging-port=${options.port}`, `--user-data-dir=${profile}`, "--no-first-run", "--disable-gpu", "about:blank"], { stdio: "ignore" })

async function endpoint() {
    for (let i = 0; i < 60; i++) {
        try { return (await (await fetch(`http://127.0.0.1:${options.port}/json/version`)).json()).webSocketDebuggerUrl } catch { await sleep(250) }
    }
    throw new Error("Chrome DevTools endpoint did not come up")
}
function connect(url) {
    const ws = new WebSocket(url)
    let nextId = 1
    const pending = new Map()
    ws.addEventListener("message", (event) => {
        const msg = JSON.parse(event.data)
        if (msg.id && pending.has(msg.id)) {
            const { resolve, reject } = pending.get(msg.id)
            pending.delete(msg.id)
            if (msg.error) reject(new Error(msg.error.message)); else resolve(msg.result)
        }
    })
    const opened = new Promise((resolve, reject) => { ws.addEventListener("open", resolve); ws.addEventListener("error", reject) })
    const send = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
        const id = nextId++
        pending.set(id, { resolve, reject })
        ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }))
    })
    return { opened, send, close: () => ws.close() }
}

const report = []
let failed = false
try {
    const cdp = connect(await endpoint())
    await cdp.opened
    const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" })
    const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true })
    const call = (method, params) => cdp.send(method, params, sessionId)
    const evaluate = async (expression) => {
        const r = await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })
        if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text)
        return r.result.value
    }
    await call("Page.enable")
    for (const route of routes) {
        for (const vp of VIEWPORTS) {
            await call("Emulation.setDeviceMetricsOverride", { width: vp.width, height: vp.height, deviceScaleFactor: 1, mobile: vp.mobile })
            await call("Page.navigate", { url: options.base + route })
            const deadline = Date.now() + Number(options.timeout)
            let ready = false
            while (Date.now() < deadline && !ready) { await sleep(150); try { ready = (await evaluate(READY_PROBE)) === true } catch { /* navigating */ } }
            if (!ready) {
                failed = true
                console.log(`FAIL ${route} @${vp.name} main h1 not ready`)
                report.push({ route, viewport: vp.name, error: "not ready" })
                continue
            }
            await sleep(600)
            await evaluate(axeSource)
            for (const state of ["closed", "open"]) {
                let opened = 0
                if (state === "open") {
                    opened = await evaluate(OPEN_ALL)
                    await sleep(300)
                }
                const found = await evaluate(RUN_AXE)
                const count = (rule, list) => list.filter((n) => n.rule === rule).length
                const row = {
                    route, viewport: vp.name, state, opened,
                    mismatch: count("label-content-name-mismatch", found.violations), mismatchIncomplete: count("label-content-name-mismatch", found.incomplete),
                    targetSize: count("target-size", found.violations), targetSizeIncomplete: count("target-size", found.incomplete),
                    scrollCleared: found.cleared.length, clearedNodes: found.cleared, nodes: found.violations,
                }
                if (row.mismatch + row.targetSize > 0) failed = true
                report.push(row)
                console.log(`${row.mismatch + row.targetSize === 0 ? "ok  " : "FAIL"} ${route} @${vp.name} ${state}${state === "open" ? `(+${opened})` : ""} label-content-name-mismatch=${row.mismatch} target-size=${row.targetSize} (incomplete ${row.mismatchIncomplete}/${row.targetSizeIncomplete}, obscured only at the screen edge ${row.scrollCleared})`)
                for (const n of found.violations) console.log(`      ${n.rule}: ${n.target}  ${n.html.replace(/\s+/g, " ")}`)
                for (const n of found.cleared) console.log(`      scroll-cleared ${n.rule}: ${n.target}  ${n.html.replace(/\s+/g, " ")}  (${n.why ?? ""})`)
            }
        }
    }
    cdp.close()
} finally {
    const exited = new Promise((resolve) => chrome.once("exit", resolve))
    chrome.kill()
    await exited
    rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })
}
if (options.out) writeFileSync(options.out, JSON.stringify(report, null, 2))
process.exit(failed ? 1 : 0)
