name = "TCKDB_1,2_H2_elimination/groups"
shortDesc = u""
longDesc = u"""
H2 leaves two adjacent heavy atoms, whose bond order rises by one:

HX-YH <=> X=Y + H2

*1, *2 - the adjacent heavy atoms (bond single or double)
*3 - the hydrogen on *1
*4 - the hydrogen on *2

Unpaired electrons do not change.
Defined by TCKDB; not an RMG family.
"""

template(reactants=["HXYH"], products=["XY", "H2"], ownReverse=False)

reversible = True
reactantNum = 1
productNum = 2

recipe(actions=[
    ['BREAK_BOND', '*1', 1, '*3'],
    ['BREAK_BOND', '*2', 1, '*4'],
    ['FORM_BOND', '*3', 1, '*4'],
    ['CHANGE_BOND', '*1', 1, '*2'],
])

entry(
    index = 0,
    label = "HXYH",
    group =
"""
1 *1 R!H u[0,1] {2,[S,D]} {3,S}
2 *2 R!H u[0,1] {1,[S,D]} {4,S}
3 *3 H   u0     {1,S}
4 *4 H   u0     {2,S}
""",
    kinetics = None,
)
