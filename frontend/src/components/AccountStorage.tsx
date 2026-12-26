import { useEffect, useState } from "react"
import { fetchStorageUsage } from "../api/accountsHttp"
import { AuthApiError } from "../api/authApi"
import { formatBytes } from "../domain/storageFormat"
import type { StorageUsage } from "../types/auth"

type UsageState =
    | { status: "loading" }
    | { status: "error"; message: string }
    | { status: "ready"; usage: StorageUsage }

/** The Account page's Storage section. It loads and fails on its own, so the rest of the page does not wait on it. */
export function AccountStorage() {
    const [state, setState] = useState<UsageState>({ status: "loading" })

    useEffect(() => {
        let current = true
        fetchStorageUsage().then(
            (usage) => { if (current) setState({ status: "ready", usage }) },
            (caught: unknown) => {
                if (!current) return
                setState({
                    status: "error",
                    message: caught instanceof AuthApiError ? caught.message : "Could not load your storage use.",
                })
            },
        )
        return () => { current = false }
    }, [])

    return (
        <section aria-labelledby="account-storage-heading">
            <h2 id="account-storage-heading">Storage</h2>
            <p className="account-page-intro">
                The same file uploaded twice counts once. Calculation files are compressed some time after upload, so
                the second number can fall later.
            </p>
            {state.status === "loading" && <p>Loading storage use…</p>}
            {state.status === "error" && <p className="auth-error" role="alert">{state.message}</p>}
            {state.status === "ready" && (
                <dl className="kv-list">
                    <div><dt>Full size of your files</dt><dd>{formatBytes(state.usage.raw_bytes)}</dd></div>
                    <div><dt>Space used in storage</dt><dd>{formatBytes(state.usage.stored_bytes)}</dd></div>
                </dl>
            )}
        </section>
    )
}
