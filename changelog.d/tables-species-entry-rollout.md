## Frontend: species entry and molecule pages use one record table

- The calculations of a shape are one table (a list of records on a phone) with Kind, Energy, Method, Tool, Calculations and Review. Group by level is one click away and keeps level, program and workflow tool together, so a spread never runs across programs.
- Single-point energies, source calculations, the identical-record lists, torsions and the conformer and review list of a statistical-mechanics record are record tables with the same method cell as the numbers tables: the level on one line, the programs on the next, the details one click away.
- The energy unit of the single-point table is one choice in its toolbar and is named in the column header.
- The values on a molecule's page have the filter toolbar; their filters and grouping are kept in the address.
- The software and workflow tool of an identical-record row are part of its method cell. Where an energy comes from (a single point, a composite recipe, something that is no calculation) is in the row's details.
- Value tables inside one record (NASA polynomials, evaluated points, group additivity, electronic levels, transport history) stay as they are.
- A calculation with no recorded level of theory still names its program. Numbers in a record table's row-header column sit under their header, and a torsion in the phone list is headed "Torsion 1". Source-calculation tables carry their record's name, and their role column says what the calculation supplied (energy, geometry, frequencies).
- A link to a calculation of a shape (`#calc-<ref>`) opens its details and lands on its row once the content above it has loaded.
