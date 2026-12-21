## Reactions: Treat radical and lone-pair shifts between adjacent atoms as one species when deriving families

- The product check of the family derivation now compares two drawings of a species as equal when they differ by moving an unpaired electron onto a lone pair beside it, with no bond changing: NO2 as `[O-][N+]=O` and `[O]N=O`, N2H3 as `[NH-][NH2+]` and `[NH]N`, an acyl radical as `C[C-]=[O+]` and `C[C]=O`. A 1,2 hydrogen shift between H2N-NH and H3N-N lists `intra_H_migration` again, in both directions.
- A product the recipe builds with a lone pair on a carbon and an unpaired electron is refused, as RMG's default species constraints refuse it. Addition to carbon monoxide or monosulfide still lists no `R_Addition_MultipleBond`, and now does so when the acyl or thioacyl product is stored charge-separated too.
- Recovered: the five HNO2 `H_Abstraction` reactions that give NO2 and the NH + N2H3 `H_Abstraction` reaction that gives NH2 + triplet N2H2 (RMG training reactions); cross-family false labels stay at none.
- `method_version` is now `5`; derivations stored under version `4` read as stale until they are recomputed.
- No schema or migration change.
