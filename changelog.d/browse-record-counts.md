## Browse: record counts and energy levels on molecule and reaction rows

- Each species entry on a molecule browse row (and on the species search) now carries `thermo_count` and `statmech_count` in its `availability`, counted under the read profile's floor like the `has_*` flags, so `has_thermo` is `thermo_count > 0` and a curated read counts only the records it shows.
- Species entries and reaction entries carry `energy_levels` (at most three distinct energy levels of the entry's thermo and statmech, or kinetics, records, as the `levels.energy` each record's own read serves) and `energy_levels_more` (how many further levels the entry holds). The levels are listed in name order, which is not a ranking; a level whose supplying calculation the read profile withholds is left out.
- The levels are derived for the whole page in a fixed number of statements, however many entries it holds.
- The molecule row writes the counts and the levels per entry ("2 thermo · 1 statmech", "energy ωB97X-D/def2-TZVP and 1 more") and leaves a zero count out; the reaction row's kinetics pill reads "N kinetics" and a levels line follows it. Reference rows show neither.
- Additive fields only; no migration and no package schema change.
