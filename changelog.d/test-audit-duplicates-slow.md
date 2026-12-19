## Tests: Remove duplicate tests and speed up slow ones

- Ten tests that another test already covers are removed, or merged into the one that covers them (the surviving test is named in the pull request). No test file loses a check that nothing else makes.
- The example gallery tests pass `--post-delay 0`; post spacing stays covered by the fake-clock test. The generated-SMILES bound test checks the string for every n and runs the RDKit canonicaliser only where the scheme changes. The archive restore trigger sleeps once per transaction.
- The AST invariants, the geometry-link guards and the gate-coverage test parse the app tree or the workflow YAML once per process instead of once per call.
- The real CHEMKIN model module is one xdist group, and the backend gate scripts add `--dist loadgroup` unless the caller gave a `--dist`, so each model is stored once per run instead of once per worker. Under `loadgroup` the node ids in durations, junit and shard reports gain an `@<group>` suffix.
- Monatomic upload tests share the response of an unmodified fixture payload; the union-stereo revision tests copy one migrated template database; the producer-contract tests render the contract twice instead of six times; the ARC aggregate test uploads only the scenarios that carry the species it counts; the context-pack cap is found by halving the range; the two builder notebooks run once per module.
- Test-only change: no application code, schema, migration or package change.
