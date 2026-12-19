## Frontend: Compare curves and a rebuilt reaction compare page

- Species compare draws Cp(T), H(T) − H(298 K) and S(T) for the selected thermo records. Each line takes its letter's colour and dash, stays inside its own record's temperature range and is drawn through the deposited points. Records with identical values share one line whose legend names every letter.
- Once a reference is picked, a difference panel shows each other record minus the reference at the temperatures both deposit. Without a reference there is no panel. The table's Cp rows and the chart read the same stored values.
- Reaction compare is rebuilt on the same shell: pick rate records from a table, lettered columns, a reference only the reader chooses, What differs, and a link that round-trips the selection without a kind.
- In the aligned reaction table A and k are compared as ratios (A taken into the reference's unit of the same order first) and n and Ea as differences. A record whose direction, pressure, unit of A order or reference temperature does not match the reference gets no comparison and one stated reason.
- The rate coefficient chart takes letters and colours from the page, adds a log10(k / k_reference) panel when a reference is picked, and names a pressure-dependent record in its legend instead of drawing it. The page has no pressure setting, so such records are not drawn.
- Energy profiles stay, one axis per level and program, for the selected records.
- ThermoCpChart and ArrheniusChart take letters, colours and a reference from the caller; the entry pages are unchanged.
- The grouped compare table and the sortable data table are removed with their styles.
