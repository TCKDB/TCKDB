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
  multiplicity. Carbon monoxide and monosulfide are read as the charge-separated `[C-]#[O+]` and `[C-]#[S+]` whichever
  of the two drawings is stored. Products compare by the species identity key, the net charge, the number of unpaired
  electrons and the element and formal charge of each charged atom, taken over the resonance forms of each side: two
  drawings of one species with the charges in different places compare equal (`N#[N+][O-]` and `[N-]=[N+]=O`), while
  ethene and the ethylene biradical, singlet and triplet oxygen, or an acyl radical and its charge-separated drawing do
  not. A neutral drawing and a charge-separated drawing that no resonance move links (HNO2 and NO2 drawn charge-separated
  against neutral, the nitrene and amino-radical forms of N2H3) are not recognised as one species, so a family that
  needs the link is not derived; so is the addition of a hydrogen to the oxygen of nitrous oxide.
- Forbidden groups: each family's `forbidden` groups rule out a candidate, as RMG does, when one applies to a reactant
  or to a product the recipe builds. A group applies to a molecule only if the labels of the group are exactly the
  labels the molecule's atoms carry from the template, and only at a match that puts each labelled atom on the group
  atom with the same label. A product of `H_Abstraction` or `intra_H_migration` (families that are their own reverse) is
  labelled as RMG labels it before the check. A family whose forbidden group cannot be read is not checked.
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

A reaction of a family that is not implemented can still fit an implemented family when RMG-Py generates it under
that family too (an ene reaction that is also a hydrogen shift, a chlorine abstraction whose products also arise by
moving the hydrogen). The implemented family is listed; the family RMG files the reaction under is not checked, so it
is not listed. Addition to carbon monoxide or monosulfide is not listed under `R_Addition_MultipleBond`, whichever
drawing of the monoxide or monosulfide is stored: the template does not take the charge-separated atoms, and the
product the template would build is charge-separated where the acyl or thioacyl product is not.

A product that cannot be built as a molecule is not checked against the family's forbidden groups; the family is
listed in `inconclusive_families` (`enumeration_limit`), not ruled out.

## Implemented families

`1,2_Insertion_carbene`, `Birad_R_Recombination`, `CO_Disproportionation`, `Disproportionation`, `H_Abstraction`,
`HO2_Elimination_from_PeroxyRadical`, `Intra_R_Add_Endocyclic`, `Intra_R_Add_Exocyclic`, `R_Addition_MultipleBond`,
`R_Recombination`, `intra_H_migration`, `intra_OH_migration`. Every other family in the vocabulary is not checked.

## Cost and storage

The derivation is computed on read and held in a bounded in-process cache keyed by the participants, the visible maps,
the family data commit and `METHOD_VERSION`. `backend/scripts/bench/reaction_family_derivation_bench.py` reports the
cost per entry and the recall of RMG's own labels on the in-repo formic-acid model. The tests also run the derivation on
a sample of RMG's training reactions of every family (`backend/tests/integration/fixtures/rmg_database_training/`),
checking that the families of those reactions derive their own family and the others derive none of the implemented
families, except the pairs RMG-Py generates too.
