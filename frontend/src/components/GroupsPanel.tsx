import { useCallback, useEffect, useRef, useState } from "react"
import type { FormEvent } from "react"
import { useSearchParams } from "react-router-dom"
import { createGroup, listGroups, mergeGroup, retireGroup, updateGroup } from "../api/adminAccountsApi"
import { AuthApiError } from "../api/authApi"
import { refusalMessage } from "../api/fieldRefusal"
import { useFocusInvalid } from "../hooks/useFocusInvalid"
import { FieldError } from "./FieldError"
import type { AdminGroup, GroupStatus } from "../types/accountRequests"

const day = (value: string) => value.slice(0, 10)
const FILTERS: { value: "" | GroupStatus; label: string }[] = [
    { value: "", label: "All" },
    { value: "active", label: "Active" },
    { value: "merged", label: "Merged into another group" },
    { value: "retired", label: "Retired" },
]
const STATUS_WORD: Record<GroupStatus, string> = { active: "Active", merged: "Merged into another group", retired: "Retired" }
const FILTER_PARAM = "group_status"

const messageOf = (caught: unknown) => (caught instanceof AuthApiError ? refusalMessage(caught) : "Could not reach the archive. Try again.")

/** One group: its facts and, while it is active, the three things a maintainer can do to it. */
function GroupCard({ group, groups, onChanged }: { group: AdminGroup; groups: AdminGroup[]; onChanged: (message: string) => void }) {
    const [open, setOpen] = useState<"edit" | "merge" | "retire" | null>(null)
    const [name, setName] = useState(group.name)
    const [description, setDescription] = useState(group.description ?? "")
    const [target, setTarget] = useState("")
    const [error, setError] = useState<string | null>(null)
    const [busy, setBusy] = useState(false)
    const heading = useRef<HTMLHeadingElement>(null)
    const card = useRef<HTMLElement>(null)
    const focusInvalid = useFocusInvalid(card)
    const headingId = `group-${group.group_ref}`
    const targets = groups.filter((g) => g.status === "active" && g.group_ref !== group.group_ref)
    const mergedInto = group.merged_into_ref ? groups.find((g) => g.group_ref === group.merged_into_ref)?.name ?? "another group" : null

    const nameChanged = name.trim() !== group.name
    const descriptionChanged = description.trim() !== (group.description ?? "")

    function toggle(next: "edit" | "merge" | "retire") {
        setError(null)
        setOpen((current) => (current === next ? null : next))
    }

    async function run(work: () => Promise<unknown>, done: string) {
        if (busy) return
        setError(null)
        setBusy(true)
        try {
            await work()
            setOpen(null)
            onChanged(done)
            // The form that had focus has closed; the group it concerned is the sensible place to land.
            heading.current?.focus()
        } catch (caught) {
            setError(messageOf(caught))
            focusInvalid()
        } finally {
            setBusy(false)
        }
    }

    function handleSave(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        if (!(nameChanged || descriptionChanged)) {
            setError("Change the name or the description first.")
            focusInvalid()
            return
        }
        const changes: { name?: string; description?: string | null } = {}
        if (nameChanged) changes.name = name.trim()
        if (descriptionChanged) changes.description = description.trim() === "" ? null : description.trim()
        void run(() => updateGroup(group.group_ref, changes), "Group saved.")
    }

    function handleMerge(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        if (target === "") {
            setError("Choose a group to merge into.")
            focusInvalid()
            return
        }
        void run(() => mergeGroup(group.group_ref, target), "Group merged.")
    }

    const errorId = `${headingId}-error`
    const flagged = error !== null

    return (
        <article ref={card} className="queue-card" aria-labelledby={headingId}>
            <h3 id={headingId} ref={heading} tabIndex={-1}>{group.name}</h3>
            <dl className="admin-facts">
                <dt>Status</dt><dd>{STATUS_WORD[group.status]}</dd>
                <dt>Members</dt><dd>{group.member_count}</dd>
                {group.description && <><dt>Description</dt><dd>{group.description}</dd></>}
                {mergedInto && <><dt>Merged into</dt><dd>{mergedInto}</dd></>}
                <dt>Created</dt><dd>{day(group.created_at)}</dd>
                {group.created_by_username && <><dt>Created by</dt><dd>{group.created_by_username}</dd></>}
            </dl>

            {group.status === "active" && (
                <>
                    <div className="queue-actions">
                        <button type="button" className="api-key-revoke" aria-expanded={open === "edit"} onClick={() => toggle("edit")}>Rename or edit</button>
                        <button type="button" className="api-key-revoke" aria-expanded={open === "merge"} onClick={() => toggle("merge")}>Merge into another group</button>
                        <button type="button" className="api-key-revoke" aria-expanded={open === "retire"} onClick={() => toggle("retire")}>Retire</button>
                    </div>

                    {open === "edit" && (
                        <form className="auth-form queue-form" aria-label={`Edit ${group.name}`} onSubmit={handleSave}>
                            <div className="auth-field">
                                <label htmlFor={`${headingId}-name`}>Name</label>
                                <input
                                    id={`${headingId}-name`} value={name} aria-invalid={flagged ? true : undefined}
                                    aria-describedby={flagged ? errorId : undefined} onChange={(event) => setName(event.target.value)}
                                />
                                <FieldError id={errorId} message={error ?? undefined} />
                            </div>
                            <div className="auth-field">
                                <label htmlFor={`${headingId}-description`}>Description (optional)</label>
                                <input id={`${headingId}-description`} value={description} onChange={(event) => setDescription(event.target.value)} />
                            </div>
                            <button type="submit" className="auth-submit" aria-busy={busy} aria-disabled={busy || undefined}>Save changes</button>
                        </form>
                    )}

                    {open === "merge" && (
                        <form className="auth-form queue-form" aria-label={`Merge ${group.name}`} onSubmit={handleMerge}>
                            <p className="auth-field-hint">Its members move to the group you choose, and the group is closed.</p>
                            <div className="auth-field">
                                <label htmlFor={`${headingId}-target`}>Merge into</label>
                                <select
                                    id={`${headingId}-target`} value={target} aria-invalid={flagged ? true : undefined}
                                    aria-describedby={flagged ? errorId : undefined} onChange={(event) => setTarget(event.target.value)}
                                >
                                    <option value="">Choose a group</option>
                                    {targets.map((g) => <option key={g.group_ref} value={g.group_ref}>{g.name}</option>)}
                                </select>
                                <FieldError id={errorId} message={error ?? undefined} />
                            </div>
                            <button type="submit" className="auth-submit" aria-busy={busy} aria-disabled={busy || undefined}>Merge group</button>
                        </form>
                    )}

                    {open === "retire" && (
                        <div className="queue-form">
                            <p className="auth-field-hint">A retired group takes no new members and leaves the public list. A group with members cannot be retired.</p>
                            <button type="button" className="auth-submit" aria-disabled={busy || undefined} onClick={() => void run(() => retireGroup(group.group_ref), "Group retired.")}>Confirm retire</button>
                            {error && <p className="auth-error" role="alert">{error}</p>}
                        </div>
                    )}
                </>
            )}
        </article>
    )
}

/**
 * The maintainer-kept list of groups: browse it by status, add a group, rename or describe one, merge one into
 * another, or retire one. Requesters pick from the active groups on this list. Who belongs to which group is
 * managed per account and is not part of this panel.
 */
export function GroupsPanel() {
    const [params, setParams] = useSearchParams()
    const asked = params.get(FILTER_PARAM)
    const filter: "" | GroupStatus = FILTERS.some((option) => option.value === asked && asked !== "") ? (asked as GroupStatus) : ""
    const [groups, setGroups] = useState<AdminGroup[] | null>(null)
    const [everyGroup, setEveryGroup] = useState<AdminGroup[]>([])
    const [loadError, setLoadError] = useState<string | null>(null)
    const [name, setName] = useState("")
    const [description, setDescription] = useState("")
    const [createError, setCreateError] = useState<string | null>(null)
    const [creating, setCreating] = useState(false)
    const [notice, setNotice] = useState("")
    const createForm = useRef<HTMLFormElement>(null)
    const focusInvalid = useFocusInvalid(createForm)

    const load = useCallback(async () => {
        try {
            const shown = await listGroups({ status: filter === "" ? undefined : filter })
            setGroups(shown)
            // Names for "merged into" and the merge targets come from the whole list, whatever is shown.
            setEveryGroup(filter === "" ? shown : await listGroups())
            setLoadError(null)
        } catch (caught) {
            setLoadError(messageOf(caught))
        }
    }, [filter])

    useEffect(() => { void load() }, [load])

    function chooseFilter(next: "" | GroupStatus) {
        setParams((previous) => {
            const updated = new URLSearchParams(previous)
            if (next === "") updated.delete(FILTER_PARAM)
            else updated.set(FILTER_PARAM, next)
            return updated
        })
    }

    async function handleCreate(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        if (creating) return
        setCreateError(null)
        setNotice("")
        setCreating(true)
        try {
            await createGroup({ name: name.trim(), ...(description.trim() === "" ? {} : { description: description.trim() }) })
            setName("")
            setDescription("")
            setNotice("Group added.")
            void load()
        } catch (caught) {
            setCreateError(messageOf(caught))
            focusInvalid()
        } finally {
            setCreating(false)
        }
    }

    return (
        <section aria-labelledby="groups-heading">
            <h2 id="groups-heading">Groups</h2>
            <p className="admin-lede">
                The list requesters choose from. Only active groups are offered to them.
            </p>

            <form ref={createForm} className="auth-form queue-form" aria-label="Add a group" onSubmit={handleCreate} noValidate>
                <div className="auth-field">
                    <label htmlFor="group-new-name">Group name</label>
                    <input
                        id="group-new-name" value={name} aria-invalid={createError ? true : undefined}
                        aria-describedby={createError ? "group-new-error" : undefined} onChange={(event) => setName(event.target.value)}
                    />
                    <FieldError id="group-new-error" message={createError ?? undefined} />
                </div>
                <div className="auth-field">
                    <label htmlFor="group-new-description">Description (optional)</label>
                    <input id="group-new-description" value={description} onChange={(event) => setDescription(event.target.value)} />
                </div>
                <button type="submit" className="auth-submit" aria-busy={creating} aria-disabled={creating || undefined}>Add group</button>
            </form>

            <p className="queue-notice" role="status">{notice}</p>

            <div className="auth-field admin-filter queue-filter">
                <label htmlFor="group-filter">Show groups</label>
                <select id="group-filter" value={filter} onChange={(event) => chooseFilter(event.target.value as "" | GroupStatus)}>
                    {FILTERS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                </select>
            </div>

            {loadError && <p className="auth-error" role="alert">{loadError}</p>}
            {groups === null && !loadError && <p>Loading groups&hellip;</p>}
            {groups !== null && groups.length === 0 && <p>No groups to show.</p>}
            {groups?.map((group) => <GroupCard key={group.group_ref} group={group} groups={everyGroup} onChanged={(message) => { setNotice(message); void load() }} />)}
        </section>
    )
}
