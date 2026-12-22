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

Families come from two sources, each with its own folder and manifest. `origin` (`rmg` or `tckdb`) says which, on
every read that names a family; it is worked out from the manifest that holds the name, and no name is in both.

### RMG families

The RMG definitions are the `groups.py` file of each RMG-database kinetics family, copied byte for byte into
`backend/data/rmg_kinetics_families/families/`, with RMG-database's MIT notice (`LICENSE.txt`) and a `manifest.json`
that records the release, the commit, and a sha256 per file. The loader refuses a file whose digest differs from the
manifest. `family_data` on every derivation names the source release and commit. Nothing from RMG-Py is imported;
the files are read as data (`ast`, literal arguments only, never executed).

### Families TCKDB defines

Three families cover reactions for which the RMG families TCKDB checks have no rule. Their identifiers start with
`TCKDB_`. They are written in the same `groups.py` form, read by the same parser and applied by the same matcher, in
`backend/data/tckdb_reaction_families/` with a `manifest.json` (version and a sha256 per file). `tckdb_family_data`
on a derivation gives their source, version and a digest over the version and the file digests.

| Identifier | Shown as | Template | Recipe |
|---|---|---|---|
| `TCKDB_1,1_H2_elimination` | 1,1-Elimination of H2 | a heavy atom with no unpaired electron and two H | both H leave as H2; the atom gains a lone pair |
| `TCKDB_1,2_H2_elimination` | 1,2-Elimination of H2 | two heavy atoms (0 or 1 unpaired electron each), single or double bonded, one H on each | both H leave as H2; the bond order rises by one |
| `TCKDB_1,2_H_shift` | 1,2-Hydrogen shift (closed-shell) | a heavy atom with an H, bonded to a heavy atom with a lone pair, neither with an unpaired electron | the H moves across; the first atom gains a lone pair and the second loses one |

All three are reversible. The numbering is that of the atoms: "1,1" is two hydrogens leaving one heavy atom, "1,2"
one from each of two adjacent heavy atoms. (RMG's `1,2_NH3_elimination` is shown as a 1,1-elimination of ammonia; its
identifier counts differently.) Spectator radicals elsewhere in a molecule are allowed. The rules are general, so
they also apply outside nitrogen chemistry (ethane to ethene and H2, methanol to formaldehyde and H2, silane to
silylene and H2, hydrogen isocyanide to hydrogen cyanide).

A TCKDB family is listed only when no RMG family fits the reaction by `product_match`; the TCKDB families that fit
are then left out of the matches and the stored rows. A `product_match` needs no atom map, so the answer does not
depend on which maps a reader may see. A depositor who declares such a left-out family reads `fits`.

An RMG family that is `inconclusive` does not withhold a TCKDB family: it may or may not fit. So that a reader is not
told more than was checked, `family_display.inconclusive_families` then names the RMG families that are not ruled out
(an entry whose RMG check reaches a bound shows the TCKDB family and names that RMG family). Where the RMG check
completes and nothing fits, nothing is named: 1,2-dihydronaphthalene to naphthalene and H2 shows the TCKDB
1,2-elimination alone, and RMG-Py gives the reaction no family.

Reactions these rules do not reach:

- a hydrogen shift whose product is drawn with a multiple bond to Si, P or S instead of separated charges, such as
  `[SiH]C` to `C=[SiH2]` (from carbon to silicon), `SS` to `S=[SH2]` or `[SiH]O` to `[SiH2]=O`;
- an elimination that would leave a carbon lone pair in a molecule with an unpaired electron, such as methoxy to formyl
  and H2 (`C[O]` to `[CH]=O` + `[H][H]`).

An RMG family found only by an atom map, because its `product_match` check could not be completed, does not hold back a
TCKDB family, so both are then listed.

## Method

For each implemented family (see "Implemented families") and each direction, the family's reactant templates are matched against the entry's
reactant structures (every embedding, in a fixed order), the family's recipe is applied at each embedding, and the
family is kept when the products built are the entry's other side.
The templates are matched on the resonance forms of each reactant, not only on the stored drawing (see "Resonance
forms").

- Structures are read from the stored species drawing with explicit hydrogens, radicals and lone pairs from the
  charge and multiplicity. Carbon monoxide and monosulfide are read as the charge-separated `[C-]#[O+]` and `[C-]#[S+]` whichever
  of the two drawings is stored. Products compare by the species identity key, the net charge, the number of unpaired
  electrons and the element and formal charge of each charged atom, taken over the resonance forms of each side. The
  forms include the move of an unpaired electron onto a lone pair beside it, with no bond changing (a radical on C, N,
  O or S beside a lone pair on C, N, O or S, never between two oxygens, as RMG applies it). The shift is applied once
  to the resonance forms of the drawing, to drawings with at most one more charge pair than its least
  charge-separated form, and the resonance forms of those are added; a drawing whose forms cannot be listed
  contributes its own charge pattern. Two
  drawings of one species with the charges in different places compare equal (`N#[N+][O-]` and `[N-]=[N+]=O`; NO2 as
  `[O-][N+]=O` and `[O]N=O`; N2H3 as `[NH-][NH2+]` and `[NH]N`; an acyl radical as `C[C-]=[O+]` and `C[C]=O`), while
  ethene and the ethylene biradical, or singlet and triplet oxygen, do not.
- Atom types are RMG-Py's definitions of the element, the bonds by order, the lone pairs and the charge of an atom,
  including the generic names (`R`, `R!H`, `R!H!Val7`, `Val4` to `Val7`). `Cq` and `Siq` are not defined: they need a
  quadruple bond, which no structure is read with. No implemented family names them.
- Before any matching, a family and direction is skipped when the free electrons of the two sides do not fit it (see
  "Free electrons") or its recipe could not give the other side: the number of
  molecules there is not the family's product count, or their unpaired electrons are not those of the reactants plus
  what the recipe adds or removes. No match can be lost, and a family skipped this way is never `inconclusive`.
- A reactant template of two unconnected pieces in one molecule (`Birad_recombination`, `intra_halogen_migration`) is
  matched piece by piece, so the bound on embeddings applies to each piece.
- A product the recipe builds with a lone pair on a carbon and an unpaired electron anywhere in the same molecule is
  refused, as RMG's default species constraint (`maximumCarbeneRadicals = 0`) refuses it, and the candidate is
  dropped. The stored products are never
  tested this way.
- Forbidden groups: each family's `forbidden` groups rule out a candidate, as RMG does, when one applies to a reactant
  or to a product the recipe builds. A group applies to a molecule only if the labels of the group are exactly the
  labels the molecule's atoms carry from the template, and only at a match that puts each labelled atom on the group
  atom with the same label. A product of a family that is its own reverse is labelled as RMG labels it before the check:
  `*1` and `*3` are exchanged for the four abstraction families (`H_Abstraction`, `F_Abstraction`, `Cl_Abstraction`,
  `Br_Abstraction`) and for `Intra_R_Add_Exo_scission`; `*2` and `*3` for `1,2_shiftC` and
  `intra_substitutionS_isomerization`; `*1`/`*2` and `*3`/`*5` for `Intra_ene_reaction`; `*1`/`*3` and `*4`/`*6` for
  `6_membered_central_C-C_shift`; `*1` and `*4` for `1,2_XY_interchange`; and for `intra_H_migration` the two ends and
  the chain between them are exchanged. `intra_halogen_migration` states a `reverseMap`, which changes no atom label in
  RMG, and its products keep their labels. A family that is its own reverse, has forbidden groups and has no labelling
  rule here is not checked, and so is a family whose forbidden group cannot be read.
- Of the other per-family options in the data, `reactantNum` and `productNum` are honoured (up to three reactants),
  `reversible = False` means only the written direction is tried (`1,2-Birad_to_alkene`, `Singlet_Val6_to_triplet`), and
  `boundaryAtoms`, `autoGenerated` and `reverse` do not affect which reactions are generated.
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

## Free electrons

Some families' reactions consume a free electron: the family file states `electrons = -1`, its recipe removes a charge
(`LOSE_CHARGE`), and the written reaction is, for example, CH4 + Li+ + e- <=> CH3 + LiH. These are the `Cation_`
families. No template matches the electron.

- A participant is an electron only when its stored species kind is `electron`. A missing SMILES does not make one.
- The electrons of each written side are counted. A family is applied in a direction only when the side read as its
  reactants has exactly the number it consumes and the other side the number it releases. A family that consumes one
  needs one electron on the reactant side as written, or on the product side when it reads the reaction in reverse,
  and none on the other side. A family that consumes none needs none on either side, so an electron written on both
  sides leaves every family out. A family left out this way is still listed in `checked_families` and is never
  `inconclusive`.
- The net charge of what the recipe builds must equal the charge of its reactants plus the family's `electrons`.
- A reaction with a cation and no electron is not balanced in charge: an upload refuses it
  (`reaction_charge_not_conserved`), and derived on its own it gets no `Cation_` family.
- `evidence` leaves the electron out. It has no atoms and the map numbers number atoms, so for a `Cation_` match the
  two sides differ by one charge. The entry's participants show the electron.
- An atom map numbers atoms only. The electron has none, so it does not make a map incomplete, and the participant
  indices the map states keep counting it.

The neutral partner is matched on all of its resonance forms; an ion is read as drawn.

## Resonance forms

A family's templates are matched against every form of a reactant that RMG-Py would react
(`app/chemistry/reaction_families/forms.py`). The forms of one molecule share atoms, connections and hydrogens, and
differ in bond orders, unpaired electrons and lone pairs.

- Moves: allyl radical shifts (not from an aryl radical), the shift between an unpaired electron and a lone pair beside
  it, lone pair and multiple bond shifts, the nitrogen(V) radical shift, the cumulene and alkyne drawings of an aryne,
  and the Kekule structures of every aromatic ring. A species with a net charge is read as drawn. A molecule with a
  heteroatom in a ring is first redrawn with its ring double bonds in one fixed placement, so that it does not matter
  which was stored. A ring cumulene or a ring S(IV) keeps the double bonds of the atom that holds two of them.
- Aromatic rings: a ring of six carbons with a double bond on each atom inside the ring system, no triple bond and no
  double bond leaving the ring. Forms read it as benzene bonds; polycyclic molecules also get the forms with the most
  rings holding a sextet. Rings are those of the smallest set of smallest rings, and two rings sharing more than two
  atoms are read as not planar.
- Filters, as RMG applies them: the fewest atoms without an octet, then the least charge separation that the
  electronegativities allow, then aromaticity. Some removed forms are still used, only for a reversible family whose
  products, as built, are a form RMG reacts; this stands for RMG matching the family's reverse template on the other
  side. They are the forms the aromaticity filter alone removes and, for a molecule whose least separated forms still
  carry charges (nitro compounds, nitrates, azides), those removed for where the charges sit, such as the carbon radical
  of trinitromethyl, and the uncharged form that falls short of the octet, such as the singlet carbene `C[C]O`, which
  passes the filters only as `C[C-]=[OH+]`. Such a match is refused where a template names a bond of an aromatic ring, the recipe
  leaves that bond as it is and the template does not let it be a benzene bond. This refuses some pairs RMG-Py gets
  from its reverse template, mostly intramolecular hydrogen shift with ring closure next to a benzene ring.
- Where a recipe changes a bond of a benzene ring, it is applied to each Kekule structure of that ring.
- A built product is compared with the stored drawing of the species on the other side and with the forms of it that
  RMG reacts, so a sulfoxide stored as `C[S+](C)[O-]` is matched as `CS(C)=O` is.
- Forms are listed in an order that depends on the molecule only, so atom order and the stored drawing do not change the
  result. A list cut short by the bound does not depend on atom order; it can depend on the stored drawing, and the
  families it leaves unmatched are inconclusive. The `atom_map` route uses the same forms on the source atom numbers, without merging forms that differ only
  in numbering.

The lists are compared with RMG-Py's on a set of species
(`backend/tests/integration/fixtures/rmg_resonance_forms/`, written by `backend/scripts/dev/rmg_resonance_oracle.py`).
`tckdb_schemas` `resonance_forms` is not used for this: it serves species identity and display, and gives neither every
Kekule structure, nor the lone pair shifts, nor a filter for the forms that react.

## Statuses and bounds

- `status`: `derived`, `structures_missing` (a participant other than a free electron has no molecular structure, or
  a side has no molecule) or `structures_unreadable`
  (a SMILES that cannot be read, or a multiplicity that disagrees with the drawn radicals, such as `O=O` with
  multiplicity 3). Both failures carry a `reason` and no matches.
- Enumeration is bounded by count: embeddings per template and candidate products per family (`enumeration_limit`),
  and resonance forms per molecule and candidate products per reaction (`resonance_form_limit`). The structures of
  one molecule that could still pass the octet filter are bounded at 2048, and the forms matched at 128. A family whose
  templates need an element the reactants do not have is not searched and never inconclusive. A family that hits a
  bound and found nothing is listed in `inconclusive_families` and is never a non-match. A family whose recipe changes
  a benzene bond that no listed Kekule structure can take, while the forms are cut short, is listed
  `benzene_bond_change`.
- Only the families in `checked_families` are applied. A family outside it was not checked, which is not a
  non-match.
- Time is set by the number of resonance structures of a molecule, not by its size alone. Molecules with several
  charge-separated groups, fused heterocycles and large polycycles can take a few hundred milliseconds per reaction,
  and a few reactions more than that. `backend/scripts/bench/reaction_family_derivation_bench.py` reports them.

## The declared family

`declared_family_check` is one of `fits`, `not_derived`, `not_checked` (the declared family is not implemented),
`inconclusive`, `no_declared_family`, `declared_outside_vocabulary` (depositor text, never compared) and
`structures_unavailable`. A TCKDB family that fits reads `fits` even where an RMG family also fits and the TCKDB one
is not listed. `not_derived` adds a warning `reaction_family_declared_not_derived` whose message is
TCKDB's own and whose `context.declared_family` is the declared family. The warning lives on the derivation block; it
is computed on every read.

A family that needs a form the derivation does not list shows up as `not_derived` plus that warning although the
declared family is right. The warning says so.

A reaction can fit more than one family when RMG-Py generates it under each (an ene reaction that is also a hydrogen
shift, a chlorine abstraction whose products also arise by moving the hydrogen, a cyclic ether formation that is also a
ring closure with a leaving group). Every one is listed. Addition to carbon monoxide or monosulfide is listed as
`R_Addition_COm` or `R_Addition_CSm` and not under `R_Addition_MultipleBond`, whichever drawing of the monoxide,
monosulfide or adduct is stored: the product the latter would build has a carbon lone pair and an unpaired electron.

On the training reactions, one reaction and family RMG-Py generates is not derived: `1,2-Birad_to_alkene` for
`SO(S) => SO(T)`. The family is irreversible and RMG-Py generates it from the written products.

A product that cannot be built as a molecule is not checked against the family's forbidden groups; the family is
listed in `inconclusive_families` (`enumeration_limit`), not ruled out.

## Implemented families

Every family of RMG's data set whose name does not start with `Surface_`, and every family that TCKDB defines. The
lists are derived from the manifests (`derivable_family_names` and `tckdb_family_names` in
`app/chemistry/reaction_families/rmg_groups.py`), and `checked_families` on every derivation names them.

Not checked: the `Surface_*` families, because a species on a surface site cannot be stored.

## What is shown

`family_display` carries `source`, `families` (each with `family`, the server's `display_name` and `origin`), and
for `none` a `reason`:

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
`method_version`, the RMG family data release and commit, the digest of TCKDB's definitions, an `inputs_digest`, the families checked and the families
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
  when its `method_version`, RMG family data commit or TCKDB definitions digest is not the current one, or its digest
  is not the digest of the entry's inputs now. A row kept before the digest column existed has none and is `stale`. A copy is `missing` when the entry has no header row. Reads do not serve a stale copy: the family
  is derived again for the response and the response says the stored copy is missing or stale.
- `derive_reaction_families.py` (in `backend/scripts/ops/`) fills the rows for entries that have none or that were
  computed under another version, in batches. It prints counts only. Without `--apply` it changes nothing. A
  database that holds entries from before the tables existed needs one `--apply` run after the tables are created, and
  another after any change to the family rules, `METHOD_VERSION` or the family data of either source. Apply the
  migrations before running code that names a new family: a family with no `reaction_family` row is not stored.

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
participants, the visible maps, the RMG family data commit, the TCKDB definitions digest and `METHOD_VERSION`. On deposit it runs once for the new entry.
`backend/scripts/bench/reaction_family_derivation_bench.py` reports the cost per entry and the recall of RMG's own
labels on the in-repo formic-acid model. The tests also run the derivation on
a sample of RMG's training reactions of every family (`backend/tests/integration/fixtures/rmg_database_training/`),
checking that each derives its own family and no other, apart from the pairs RMG-Py generates too. A family without a
training reaction is tested on one reaction RMG-Py generates for it.
