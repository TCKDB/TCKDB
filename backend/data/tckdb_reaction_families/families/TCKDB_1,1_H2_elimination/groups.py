name = "TCKDB_1,1_H2_elimination/groups"
shortDesc = u""
longDesc = u"""
H2 leaves one heavy atom, which keeps a new lone pair:

XH2 <=> X + H2

*1 - the heavy atom that loses both hydrogens
*2, *3 - the hydrogens

*1 has no unpaired electron; unpaired electrons elsewhere in the molecule take no part.
Defined by TCKDB; not an RMG family.
"""

template(reactants=["XH2"], products=["X", "H2"], ownReverse=False)

reversible = True
reactantNum = 1
productNum = 2

recipe(actions=[
    ['BREAK_BOND', '*1', 1, '*2'],
    ['BREAK_BOND', '*1', 1, '*3'],
    ['FORM_BOND', '*2', 1, '*3'],
    ['GAIN_PAIR', '*1', '1'],
])

entry(
    index = 0,
    label = "XH2",
    group =
"""
1 *1 R!H u0 {2,S} {3,S}
2 *2 H   u0 {1,S}
3 *3 H   u0 {1,S}
""",
    kinetics = None,
)
