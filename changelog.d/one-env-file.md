## Deployment: one settings file, .env

- A server and a development checkout each use one `.env` in the repository root. `./tckdb env` writes it, and plain `docker compose up -d`, `down`, `ps` and `logs` need no flags.
- Removed: `.env.db-admin.example`, `backend/.env.example`, `frontend/.env.example`, the files `.env.selfhosted`, `.env.db-admin` and `backend/.env`, the variables `TCKDB_ADMIN_ENV_FILE` and `COMPOSE_ADMIN_ENV_FILE`, and `make selfhost`.
- The API container still receives no database admin, owner or first administrator credential: Compose and the systemd unit blank them.
- The test suite reads no `.env`; `PYTHON_DOTENV_DISABLED=1` does the same elsewhere. `python-dotenv` 1.2 or newer is required.
- `make reset` refuses to run when `.env` is a server's.
- Existing server: stop the stack, move any development `.env` aside, join `.env.selfhosted` and `.env.db-admin` into `.env` (mode 600) making sure it has `COMPOSE_PROJECT_NAME` and `COMPOSE_PROFILES=selfhost` (plus any other profiles in use), and run `docker compose up -d`.
- Existing development checkout: move the lines of `backend/.env` into `.env`.
- No schema or migration impact.
