## Tests: Make the Kabsch bound test deterministic

- The "distinct large geometries cost no Kabsch and no budget" test no longer asserts a wall-clock bound; it counts the pairs compared, the Kabsch calls and relabelling searches (none) and checks the search budget is untouched.
