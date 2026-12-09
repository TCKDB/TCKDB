import { useEntryStatmech } from "../hooks/useEntryStatmech"
import { useEntryThermo } from "../hooks/useEntryThermo"
import { useEntryTransport } from "../hooks/useEntryTransport"
import { StatmechReferenceTier } from "./EntryStatmechSection"
import { ThermoReferenceTier } from "./EntryThermoSection"
import { TransportReferenceTier } from "./EntryTransportSection"

/**
 * The reference-tier count lines of an entry the scientific reads list nothing for, so the tab strip is not shown and
 * the reported values are still one click away. Each line renders only when its read left records out.
 */
export function EntryReportedValues({ entryRef }: { entryRef: string }) {
    const thermo = useEntryThermo(entryRef).state
    const statmech = useEntryStatmech(entryRef).state
    const transport = useEntryTransport(entryRef).state
    return (
        <>
            {thermo.status === "ready" && <ThermoReferenceTier entryRef={entryRef} response={thermo.record} />}
            {statmech.status === "ready" && <StatmechReferenceTier entryRef={entryRef} response={statmech.record} />}
            {transport.status === "ready" && <TransportReferenceTier entryRef={entryRef} response={transport.record} />}
        </>
    )
}
