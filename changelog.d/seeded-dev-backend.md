## Developer tools: seed a local backend from recorded ARC and PDep fixtures

- `backend/scripts/dev/seed_dev_backend.py` (`make seed-dev`) creates a `tckdb_dev_*` or `tckdb_test_*` database, migrates it, creates an admin and an API key (written to a 0600 file) and uploads four recorded ARC runs and the hydrazine pressure-dependent network through the application, with real authentication and Idempotency-Keys. It refuses any other database name and any non-local host, never drops anything, and a second run on the same database adds nothing.
- It prints row counts and the refs and page URLs to review (species with several and with identical thermo records, a reaction whose transition state came from an ORCA NEB path search, with kinetics, a reaction to compare, a network with Chebyshev and PLOG fits).
- `backend/docs/testing.md` and `frontend/README.md` say how to run the API on the seeded database and point Vite at it.
