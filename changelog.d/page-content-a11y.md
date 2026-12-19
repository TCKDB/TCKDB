## Frontend: link names start with the text they show; larger details toggles

- The linked centre node of the calculation dependency graph (reaction entry) is named "Optimisation, this calculation": the pill text, then the words under it, as shown. The "See the whole path" link on a transition state entry is named by its own text. The energy-level links of a network's energy diagram start with the energy and state label they show ("0.0 kJ/mol NN, state, a stable molecule").
- The inline "details" button and the "details" summary of a level of theory are 24 px tall targets. The extra height comes out of the margin, so lines and table rows keep their height. The level link in front of a "details" button is a 24 px target as well, so a button that wraps under it does not crowd it. Links in the "no profile" list on a reaction entry sit 28 px apart.
- An open level "details" panel starts below its button, so the button stays clickable to close it, and the panel closes on a press anywhere outside the label or on Escape.
- `frontend/scripts/a11y/axe-rules.mjs` runs axe's `label-content-name-mismatch` and `target-size` rules in Chrome at 1280 and 390 px, with every disclosure closed and then open. A target-size finding that clears when the node is scrolled to the middle of the screen is counted and listed separately as scroll-cleared.
- No backend or schema change.
