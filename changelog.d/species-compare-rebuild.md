## Frontend: Choose, align and compare species records

- The molecule compare page (`/species/:ref/compare`) now has four steps. Pick records in the record table (a checkbox in each record's header cell, on line 1 of its entry on a phone), line them up in narrow lettered columns, read differences against a reference you choose, and see which levels, programs and settings differ.
- Letters follow the order the records were picked, and the page says they are not a ranking. With no records picked and six or fewer of a kind, all are compared, lettered in the archive's order.
- No reference is chosen by default and no difference is shown. Choosing one labels its column "reference (your choice)" and shows the signed difference of every other recorded number from it, in the row's unit, computed from the stored numbers and not from the rounded text. A pair whose phase, reference pressure or enthalpy reference kind differs gets one stated reason above the table and no differences; other pairs keep theirs.
- Quantities equal in every selected record are folded behind a count. Identical records are one expandable row in the picker, with the count shown.
- "What differs" lists the energy, geometry and frequency levels (in the catalogue's spelling, with "deposited as ..." under it), each stage's own program and version, the fitting program, the workflow tool, the settings of the kind, the review status, the licence and the deposit date. Only the rows that differ are shown, with the rest one click away. A stage with no program says "program not on this record".
- The selection is in the link: `kind`, `ids` (in the order picked) and `ref`. The record table's own filter keys are kept. An id no record has is removed from the link and named on the page; when the list is cut at its cap, an id that is not among the loaded records is kept and reported.
- At 390 px the table is "A vs B" with a chooser and previous and next buttons, and "What differs" is a list of row, A value and B value.
- On a molecule version's page each thermochemistry and statistical mechanics row has a checkbox; a bar at the bottom of the screen names the records ticked, links to the compare page for each kind with two or more, and clears the ticks.
- The compare rules moved from `data-table.css` to `compare.css`. The reaction compare page is unchanged.
- Not sent by the API, so not shown: thermo energy corrections, and the thermo deposit date when the thermo record does not carry `created_at`.
- No backend or schema change.
