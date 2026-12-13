import { useId, useState } from "react"
import { toDisplay, toStored } from "./boundFormat"
import type { CoverState, RangeBounds } from "./useTableUrlState"

function BoundInput({ id, label, value, placeholder, scale, onChange }: {
    id: string
    label: string
    value: number | undefined
    placeholder: string
    scale: number
    onChange: (stored: number | undefined) => void
}) {
    // The text is the reader's own while they type; it is rewritten from the URL only when the bound changes elsewhere.
    const [text, setText] = useState(toDisplay(value, scale))
    const [seen, setSeen] = useState({ value, scale })
    if (seen.value !== value || seen.scale !== scale) {
        setSeen({ value, scale })
        if (toStored(text, scale) !== value) setText(toDisplay(value, scale))
    }
    return (
        <label className="record-table-bound" htmlFor={id}>
            <span className="record-table-bound-label">{label}</span>
            <input
                id={id}
                type="text"
                inputMode="decimal"
                autoComplete="off"
                className="record-table-bound-input t-preserve-case"
                value={text}
                placeholder={placeholder}
                onChange={(event) => {
                    setText(event.target.value)
                    const stored = toStored(event.target.value, scale)
                    if (stored !== null) onChange(stored)
                }}
            />
        </label>
    )
}

/** A minimum and a maximum for one numeric column, in the unit the column shows; the data's own extent is the placeholder. */
export function RangeFilter({ columnId, label, unit, bounds, extent, scale = 1, onChange }: {
    columnId: string
    label: string
    unit: string | null
    bounds: RangeBounds | undefined
    /** The smallest and largest stored value among the records, null when none states one. */
    extent: { min: number | null; max: number | null }
    scale?: number
    onChange: (next: RangeBounds | null) => void
}) {
    const base = useId()
    const set = (patch: RangeBounds) => {
        const next = { ...bounds, ...patch }
        if (next.min === undefined) delete next.min
        if (next.max === undefined) delete next.max
        onChange(next.min === undefined && next.max === undefined ? null : next)
    }
    const noun = unit ? `${label} (${unit})` : label
    return (
        <fieldset className="record-table-range" data-column={columnId}>
            <legend className="t-preserve-case">{noun}</legend>
            <BoundInput id={`${base}-min`} label="From" value={bounds?.min} placeholder={extent.min === null ? "" : toDisplay(extent.min, scale)} scale={scale} onChange={(min) => set({ min })} />
            <BoundInput id={`${base}-max`} label="To" value={bounds?.max} placeholder={extent.max === null ? "" : toDisplay(extent.max, scale)} scale={scale} onChange={(max) => set({ max })} />
        </fieldset>
    )
}

/** "Covers T = [ ] K" or "covers from [ ] to [ ] K" for a column whose value is the span a record covers. */
export function CoverFilter({ label, covers, extent, onChange }: {
    label: string
    covers: CoverState | null
    extent: { min: number | null; max: number | null }
    onChange: (next: CoverState | null) => void
}) {
    const base = useId()
    const span = covers?.to !== undefined
    // A span needs both ends; until both are typed the one end stays here and the table is not filtered by it.
    const [partial, setPartial] = useState<{ from?: number; to?: number }>({})
    const [seen, setSeen] = useState(covers)
    if (seen !== covers) {
        setSeen(covers)
        if (covers === null || covers.to !== undefined) setPartial({})
    }
    const from = span ? covers?.from : partial.from
    const to = span ? covers?.to : partial.to
    const commitSpan = (nextFrom: number | undefined, nextTo: number | undefined) => {
        setPartial({ from: nextFrom, to: nextTo })
        if (nextFrom !== undefined && nextTo !== undefined) onChange({ from: nextFrom, to: nextTo })
        else if (covers) onChange(null)
    }
    return (
        <fieldset className="record-table-range" data-column="coverage">
            <legend className="t-preserve-case">{label} (K)</legend>
            <div className="record-table-range-row">
                <BoundInput
                    id={`${base}-t`} label="Covers T =" value={covers && covers.to === undefined ? covers.from : undefined}
                    placeholder={extent.min === null || extent.max === null ? "" : `${extent.min} to ${extent.max}`} scale={1}
                    onChange={(value) => { setPartial({}); onChange(value === undefined ? null : { from: value }) }}
                />
            </div>
            <div className="record-table-range-row">
                <BoundInput id={`${base}-from`} label="Covers from" value={from} placeholder="" scale={1} onChange={(value) => commitSpan(value, to)} />
                <BoundInput id={`${base}-to`} label="to" value={to} placeholder="" scale={1} onChange={(value) => commitSpan(from, value)} />
            </div>
        </fieldset>
    )
}
