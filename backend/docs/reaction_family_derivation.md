# Reaction family derivation

The server reads a reaction entry's structures and says which reaction families the reaction fits. The answer sits
beside the family the depositor declared; it never replaces it and nothing is stored. A depositor often does not know
the family list's names, so a declared family can be missing or wrong. The derivation is advisory.

## Where it shows

- `GET /api/v1/scientific/reaction-entries/{ref}/full`: `reaction_entry.family_derivation`, with the mapped reaction
  SMILES of each match under `evidence`.
- `GET /api/v1/scientific/reactions/search` and `/reactions/browse`: `family_derivation` on each returned record,
  without `evidence`. The derivation runs for the returned page only.

## Family data

The family definitions are the `groups.py` file of each RMG-database kinetics family, copied byte for byte into
`backend/data/rmg_kinetics_families/families/`, with RMG-database's MIT notice (`LICENSE.txt`) and a `manifest.json`
that records the release, the commit, and a sha256 per file. The loader refuses a file whose digest differs from the
manifest. `family_data` on every derivation names the source release and commit. Nothing from RMG-Py is imported;
the files are read as data (`ast`, literal arguments only, never executed).

## Method

For each implemented family and each direction, the family's reactant templates are matched against the entry's
reactant structures (every embedding, in a fixed order), the family's recipe is applied at each embedding, and the
family is kept when the products built are the entry's other side.

- Structures are the stored species drawing with explicit hydrogens, radicals and lone pairs from the charge and
  multiplicity. Products compare by the species identity key, the net charge and the number of unpaired electrons, so
  product-side resonance drawings compare equal while ethene and the ethylene biradical, or singlet and triplet
  oxygen, do not.
- `product_match` route: runs for every entry. The match yields an atom map; it appears only inside `evidence`.
- `atom_map` route: runs when the entry has an atom map the reader may see (the same review-floor rule as
  `has_atom_map`). Each participant geometry is aligned to its species graph, the two map legs are composed into a
  reactant-atom to product-atom bijection, and a family is kept when the recipe's result has the bonds the other side has
  under that map and each built fragment is the species (identity key, charge, unpaired electrons) the map pairs it
  with. The match carries `transition_state_entry_ref`. A map is reported in `atom_maps` as
  `used`, `incomplete` (not every atom mapped) or `geometry_unreadable`; an unusable map never hides the
  `product_match` result.
- Every matching family is reported, with its route and direction. The derivation never picks one and never applies
  tie or subsumption pruning.
- `direction` is `as_written` or `reverse` (the products read as the family's reactants). The map fixes the atom
  correspondence, not the direction, so both directions are tried. A family that is its own reverse is reported
  `as_written` only.

## Statuses and bounds

- `status`: `derived`, `structures_missing` (a participant has no molecular structure) or `structures_unreadable`
  (a SMILES that cannot be read, or a multiplicity that disagrees with the drawn radicals, such as `O=O` with
  multiplicity 3). Both failures carry a `reason` and no matches.
- Enumeration is bounded by count: embeddings per template and candidate products per family. A family that hits a
  bound and found nothing is listed in `inconclusive_families` (`enumeration_limit`) and is never a non-match.
  A recipe that would change a benzene bond is listed `benzene_bond_change` the same way.
- Only the families in `checked_families` are applied. A family outside it was not checked, which is not a
  non-match.

## The declared family

`declared_family_check` is one of `fits`, `not_derived`, `not_checked` (the declared family is not implemented),
`inconclusive`, `no_declared_family`, `declared_outside_vocabulary` (depositor text, never compared) and
`structures_unavailable`. `not_derived` adds a warning `reaction_family_declared_not_derived` whose message is
TCKDB's own and whose `context.declared_family` is the declared family. The warning lives on the derivation block; it
is computed on every read.

A resonance-form miss shows up as `not_derived` plus that warning although the declared family is right: only the
stored drawing of each reactant is searched, so a family whose reacting site exists only in another resonance form of
a reactant is not found. The warning says so.

A reaction can also fit an implemented family through that family's broad top-level template while RMG labels it with
a narrower family that is not implemented. The one such case on the in-repo formic-acid model is HO2 adding to the
charge-separated drawing of carbon monoxide (`[C-]#[O+]`): RMG labels it `R_Addition_COm`, and the derivation lists
`R_Addition_MultipleBond`, whose root template places no charge condition on the multiple-bond atoms. The match is
true to that template; it is an extra beside the family RMG names, not a replacement for it.

## Implemented families

`1,2_Insertion_carbene`, `Birad_R_Recombination`, `CO_Disproportionation`, `Disproportionation`, `H_Abstraction`,
`HO2_Elimination_from_PeroxyRadical`, `Intra_R_Add_Endocyclic`, `Intra_R_Add_Exocyclic`, `R_Addition_MultipleBond`,
`R_Recombination`, `intra_H_migration`, `intra_OH_migration`. Every other family in the vocabulary is not checked.

## Cost and storage

The derivation is computed on read and held in a bounded in-process cache keyed by the participants, the visible maps,
the family data commit and `METHOD_VERSION`. `backend/scripts/bench/reaction_family_derivation_bench.py` reports the
cost per entry and the recall of RMG's own labels on the in-repo formic-acid model.
