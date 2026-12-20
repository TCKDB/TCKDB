## Tests: Build the curated sweep world once per module

- The curated sweep world is built once per test module, in a transaction of its own, and every test gets a SAVEPOINT of it that its session and its API client both run inside and that is rolled back afterwards. About 215 world builds per run become one per module, in the curated selection, reference-guard, detail, badge, sweep and read-cost modules.
- New fixtures `sweep_world` and `sweep_world_withheld` (in `tests/api/scientific/`) hand each test the world as plain data re-loaded into its own session. Withholding still runs per test, under that test's own `evidence_rule_only` or stamping setup.
- New tests pin that a write in one test (review status, role, login, thermo) is gone in the next, in either order, and that the shared world equals a fresh `build_sweep_world` for the unlisted, withheld, release-off and stamped variants.
- `client` binds to the module's connection only for a test that asks for the shared world; every other test keeps its own connection and rollback.
