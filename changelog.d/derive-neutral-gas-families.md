## Reactions: derive every neutral gas-phase RMG family

- Reaction families are derived for every neutral gas-phase family of RMG's data set, 85 instead of 12. The `Surface_*`
  families are not derived, because a surface site cannot be stored.
- RMG-Py's atom types are defined for every type those families use, and the products of a family that is its own
  reverse are labelled as RMG labels them before the forbidden groups are applied.
- A family and direction that cannot give the other side (number of molecules or unpaired electrons) is skipped, and a
  template of two pieces is matched piece by piece, so a large molecule is not left `inconclusive` by these.
- The derivation method version is 6, so stored derivations are computed again.
- The notes on a family that is not ruled out no longer say a search limit was reached.
