## Self-hosting: shorter env files

- `.env.selfhosted.example`, and so the file `./tckdb env` writes, holds only what an install must choose: the site's address, what runs, the generated secrets and the few values that differ from the development defaults. It no longer repeats defaults, which held a server on old values after an upgrade. Existing env files keep working unchanged.
- New page `docs/deployment/settings.md` lists every setting with its default.
- `CORS_ALLOW_ORIGINS`, `CORS_ALLOW_METHODS` and `CORS_ALLOW_HEADERS` accept a comma-separated list, as the documentation said, as well as a JSON list. The comma form used to stop the API at startup.
- The development templates are `.env.example` and `backend/.env.example`; the second now runs the upload worker inside the API. `backend/.env.local.example` and `examples/deployment/lab-server.env.example` are removed: use `backend/.env.example` and `./tckdb env`.
- No schema change, no migration and no new environment variable.
