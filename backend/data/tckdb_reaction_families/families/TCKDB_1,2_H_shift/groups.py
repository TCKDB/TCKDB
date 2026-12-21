name = "TCKDB_1,2_H_shift/groups"
shortDesc = u""
longDesc = u"""
One hydrogen moves to the adjacent heavy atom, which gives up a lone pair to it; the atom it leaves gains one:

HX-Y: <=> :X-YH

*1 - the heavy atom that loses the hydrogen
*2 - the adjacent heavy atom that receives it
*3 - the hydrogen

Neither heavy atom has an unpaired electron, so a radical hydrogen shift is not described.
Defined by TCKDB; not an RMG family.
"""

template(reactants=["HXY"], products=["XYH"], ownReverse=True)

reversible = True
reactantNum = 1
productNum = 1

recipe(actions=[
    ['BREAK_BOND', '*1', 1, '*3'],
    ['FORM_BOND', '*2', 1, '*3'],
    ['GAIN_PAIR', '*1', '1'],
    ['LOSE_PAIR', '*2', '1'],
])

entry(
    index = 0,
    label = "HXY",
    group =
"""
1 *1 R!H u0          {2,[S,D,T]} {3,S}
2 *2 R!H u0 p[1,2,3] {1,[S,D,T]}
3 *3 H   u0          {1,S}
""",
    kinetics = None,
)
