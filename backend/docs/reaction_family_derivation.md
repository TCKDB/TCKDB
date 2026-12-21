# Reaction family derivation

The server reads a reaction entry's structures and says which reaction families the reaction fits. The answer sits
beside the family the depositor declared; it never replaces it. A depositor often does not know the family list's
names, so a declared family can be missing or wrong. The derivation is advisory. The result for each entry is stored
(see "Stored derivations") so the family filter can use it, and it is shown wherever a reaction family is shown.

## Where it shows

- `GET /api/v1/scientific/reaction-entries/{ref}/full`: `reaction_entry.family_derivation`, with the mapped reaction
  SMILES of each match under `evidence`.
- `GET /api/v1/scientific/reactions/search` and `/reactions/browse`: `family_derivation` on each returned record,
  without `evidence`. The derivation runs for the returned page only.
- `family_display` on the same reads, on the transition-state entry read (`reaction.family_display`) and on
  transition-state browse rows: what a surface shows as the entry's family (see "What is shown").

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

## What is shown

`family_display` carries `source`, `families` (each with `family` and the server's `display_name`), and for `none` a
`reason`:

| `source` | When | `families` |
|---|---|---|
| `declared` | the depositor stated a family (one of TCKDB's, or text outside the vocabulary) | the declared family; empty for depositor text, which stays in `depositor_supplied` |
| `derived` | the depositor stated none and one or more families fit | every fitting family, once each, ordered by display name; none is chosen |
| `none` | the depositor stated none and nothing fits, or nothing could be derived | empty; `reason` is `no_family_fits` (with `checked_family_count` and any `inconclusive_families`), `structures_missing`, `structures_unreadable` or `not_derived_yet` |

`not_derived_yet` is what a transition-state read says when the entry has no usable stored derivation: those reads
never run the chemistry. Display names come from `reaction_family_display_name`; no client rewrites an identifier.
`stored_copy` is `current`, `missing` or `stale`, and says whether the stored derivation is usable (below). The
families are right in every case; a missing or stale copy only means the family filter cannot search that entry.

## Stored derivations

Two tables hold the result for each reaction entry: `reaction_entry_family_derivation` (one row: status, reason,
`method_version`, the family data release and commit, an `inputs_digest`, the families checked and the families
inconclusive, and when it was computed) and `reaction_entry_derived_family` (one row per match: family, route,
direction and, for an `atom_map` match, the transition state entry whose map found it). The rows are derived data:
they are replaced, never appended, and are not frozen when the entry is approved.

- The derivation is stored with every atom map of the entry, whatever its review state. `atom_map` rows are filtered at
  read time by the review state of their transition state entry under the request's profile, which is the rule the
  read-time derivation applies, so the curated and exploratory profiles show the families they would have derived.
  `product_match` rows always count.
- The rows are written in the transaction that creates the entry, and again when an atom map is added to an existing
  entry.
- `inputs_digest` is a hash of the participants' structures and of the entry's atom maps. A stored copy is `stale`
  when its `method_version` or family data commit is not the current one, or its digest is not the digest of the
  entry's inputs now. A copy is `missing` when the entry has no header row. Reads do not serve a stale copy: the family
  is derived again for the response and the response says the stored copy is missing or stale.
- `derive_reaction_families.py` (in `backend/scripts/ops/`) fills the rows for entries that have none or that were
  computed under another version, in batches. It prints counts only. Without `--apply` it changes nothing. A
  database that holds entries from before the tables existed needs one `--apply` run after the tables are created, and
  another after any change to the family rules, `METHOD_VERSION` or the family data.

## The family filter

`family=F` on reaction search and browse and on transition-state browse matches an entry whose declared family is `F`
(`family_match: declared`), or an entry that states no family (neither a seeded family nor depositor text) and has a
current stored derivation with a visible row for `F` (`family_match: derived`). An entry that states a different family
is not matched through a derived one.

The filter reads stored rows only. An entry that states no family and has a missing or stale stored copy cannot be
considered; the response's `family_filter` reports `matched_declared`, `matched_derived`, `not_considered_missing`
and `not_considered_stale`, counted over the entries the listing otherwise holds. Nothing is capped silently.

`GET /api/v1/scientific/meta/reaction-families` keeps `count` (declared) and adds `declared_count` and
`derived_count`: the entries that state no family and have a current stored derivation that includes the family.

## Cost

On read the derivation is computed for the returned page and held in a bounded in-process cache keyed by the
participants, the visible maps, the family data commit and `METHOD_VERSION`. On deposit it runs once for the new entry.
`backend/scripts/bench/reaction_family_derivation_bench.py` reports the cost per entry and the recall of RMG's own
labels on the in-repo formic-acid model.
