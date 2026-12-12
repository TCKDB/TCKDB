# Deployed-DB migration playbook

This is the operator playbook for applying TCKDB schema migrations to a real database — local dev, lab-shared, self-hosted, or hosted. It is the runbook side of the contributor-facing policy in `.claude/rules/migration-rules.md`. Read both before touching a deployed DB.

---

## Quick reference

```bash
# All commands run from backend/, with the tckdb_env conda env.
conda run -n tckdb_env alembic current               # show current revision
conda run -n tckdb_env alembic history --verbose     # full revision graph
conda run -n tckdb_env alembic heads                 # current head(s)
conda run -n tckdb_env alembic upgrade head          # apply pending revisions
```

For Docker-Compose-based deployments where Alembic is run via the API image rather than the host conda env, use the compose variant shown later in this document.

Hosted deployments must use the separate migration-owner credentials described
in [`database_roles.md`](database_roles.md). Alembic prefers
`DB_OWNER_USER` / `DB_OWNER_PASSWORD` and refuses to use the API runtime login
when `DEPLOYMENT_MODE` is `shared_private` or `hosted_public`.

---

## Empty DB bootstrap

For a brand-new database (local dev, a fresh shared host, a CI run, a restored backup that landed an empty DB):

If the database does not exist yet, create it **explicitly**. A bare
`CREATE DATABASE` / `createdb` copies `template1`, whose encoding is whatever
`initdb` chose for the cluster; on a cluster whose application database was
converted to `UTF8` by hand the template is usually still `SQL_ASCII`, so this
is exactly how a corrected deployment silently reverts. See
[troubleshooting.md](../../../docs/deployment/troubleshooting.md#the-cluster-template-disagrees-with-the-production-database).

```bash
PGPASSWORD=$DB_PASSWORD createdb -h $DB_HOST -U $DB_USER -E UTF8 -T template0 $DB_NAME
```

```bash
# 1. Confirm the database exists and is reachable.
PGPASSWORD=$DB_PASSWORD psql -h $DB_HOST -U $DB_USER -d $DB_NAME -c '\conninfo'

#    While you are here, confirm the cluster template agrees. If this prints
#    anything other than UTF8, every database created on this host from now
#    on -- including one a restore recreates -- will be wrong.
PGPASSWORD=$DB_PASSWORD psql -h $DB_HOST -U $DB_USER -d $DB_NAME -tAc \
    "SELECT pg_encoding_to_char(encoding) FROM pg_database WHERE datname='template1'"

# 2. Hosted only: provision the role split. This installs RDKit with the
#    bootstrap administrator and transfers application ownership.
conda run -n tckdb_env python backend/scripts/configure_database_roles.py apply

# 3. Apply all migrations.
cd backend
conda run -n tckdb_env alembic upgrade head

# 4. Verify.
conda run -n tckdb_env alembic current
```

`alembic upgrade head` is **always** the source of truth for an empty DB. The chain is a single revision: it creates the RDKit extension, every table, enum, trigger function, trigger and index, and the seed rows (`reaction_family`, `calculation_parameter_vocab`, `conformer_assignment_scheme`). `alembic downgrade base` removes everything it created and leaves the RDKit extension in place.

After bootstrap, seed an admin user (`backend/scripts/bootstrap_admin.py`) and continue with the deployment-scenario doc you came from.

---

## Deployed DB upgrade flow

For a database that already holds real data — the lab DB, a self-hosted DB, the hosted community instance — every migration upgrade follows the same sequence.

### 1. Check what is pending

```bash
cd backend
conda run -n tckdb_env alembic current
conda run -n tckdb_env alembic history --verbose
```

Compare `current` against the head of the local branch. The output of `history` is the migration graph; the rows after `current` are pending.

### 2. Back up before touching anything

A migration that fails midway can leave the DB in a partially-upgraded state. **Always back up before running migrations on a deployed DB.**

```bash
# Plain-SQL dump (preferred — survives major Postgres upgrades).
pg_dump "$DATABASE_URL" > "tckdb_backup_$(date +%Y%m%d_%H%M%S).sql"

# Or, if DATABASE_URL is not set, use individual flags:
PGPASSWORD=$DB_PASSWORD pg_dump \
    -h $DB_HOST -p ${DB_PORT:-5432} -U $DB_USER $DB_NAME \
    > "tckdb_backup_$(date +%Y%m%d_%H%M%S).sql"
```

For larger databases, use `pg_dump --format=custom --compress=9` and `pg_restore`. Verify the dump file is non-empty before proceeding.

Artifact storage (SeaweedFS, MinIO or another S3 store) is a separate concern. If the migration touches artifact-referencing columns, mirror the object store too — see the backup section in [shared-private-deployment.md](../../../docs/deployment/shared-private-deployment.md#backup-and-restore-basics). Moving the object store itself (MinIO to SeaweedFS) needs no Alembic revision and changes no row: see [migrating_minio_to_seaweedfs.md](migrating_minio_to_seaweedfs.md).

### 3. Read the revision docstrings

```bash
conda run -n tckdb_env alembic show <revision_id>
```

Every revision must explain in its docstring:

- what it changes
- whether it requires a backfill
- whether the change is reversible
- any expected runtime cost on a large DB

If the docstring is silent on these and the change is non-trivial, stop and ask the author before applying.

### 4. Apply the migrations

```bash
cd backend
conda run -n tckdb_env alembic upgrade head
```

For step-by-step application (recommended when several revisions are pending and the change set is large):

```bash
conda run -n tckdb_env alembic upgrade +1
```

### 5. Verify

```bash
conda run -n tckdb_env alembic current
# Smoke-test the API.
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/api/v1/scientific/species/search?limit=1
```

---

## Docker Compose variant

If Alembic runs inside the API container rather than the host conda env:

```bash
# Bring up the DB (and nothing else).
docker compose up -d db

# Run migrations against it from inside the API image.
docker compose run --rm api \
    conda run -n tckdb_env alembic upgrade head

# Verify.
docker compose run --rm api \
    conda run -n tckdb_env alembic current
```

The exact service names (`db`, `api`) depend on the compose file in use; check `docker-compose.yml` at the repo root.

For `pg_dump` from a containerized DB:

```bash
docker compose exec -T db pg_dump -U $DB_USER $DB_NAME \
    > "tckdb_backup_$(date +%Y%m%d_%H%M%S).sql"
```

---

## Rollback expectations

The only downgrade, `alembic downgrade base`, drops the whole schema and every row in it. It is not a rollback of a deploy.

The expected recovery path for a failed deploy is:

1. Stop the API.
2. Restore the pre-migration `pg_dump`.
3. Re-deploy the previous application version.
4. Investigate.

Do not run `alembic downgrade` on a database that holds data you want to keep.

`f2c8a5d3b7e1` (species identity key) raises on downgrade once species exist: restore the pre-deploy snapshot (`pg_dump`) instead. Before upgrading, run `backend/scripts/ops/species_identity_preflight.py` against a copy: it lists the renames, the merged groups, and anything that would stop the migration.

`e8c4a2f6d1b7` (network solve method) stops, changing nothing, when a stored solve cannot be converted: its method text is a spelling of none of the tokens, its method is `other` and it has no note, or it is a `computed` solve with no software release, a software release with no version, no method or no bath gas. Before upgrading, run:

```bash
conda run -n tckdb_env python backend/scripts/ops/network_solve_requirements_preflight.py   # add --json for a machine-readable report
```

It is read-only. `respelled` lists the solves whose text becomes a token (`'Modified strong collision'` to `modified_strong_collision`). `respelled_approved` lists those of them that were ever approved. The migration respells an approved solve under a declared repair: one `accepted_science_repair` row for `network_solve.me_method` and one change row per solve; an unapproved solve is respelled by the type change alone and a database with no approved respelling declares no repair. A respelled solve's reproducibility context and its rendered release record both change, so a published release that contains one reports live divergence afterwards. The stored bytes and digests of the release are unchanged. A solve already stored as a token keeps both. `stops` lists the solves, by public ref, that stop the migration, each with its reasons; exit status 2 means the upgrade would stop. Remove each listed solve, approved or not, with the sequence below, and deposit it again with the missing settings. The downgrade keeps the tokens as text and does not restore the earlier spelling.

`f1a7c3e9b5d4` (identity-in-use indexes) commits on its own. It builds five indexes with `CREATE INDEX CONCURRENTLY` inside Alembic's `autocommit_block()`, so uploads and reads are not blocked while it runs, but a concurrent build cannot run in a transaction: everything applied before it in the same `alembic upgrade` run is committed when the block starts, and the revision's version stamp is written afterwards. If a build fails part-way, the earlier revisions stay applied, this one is not stamped, and an index may be left marked invalid. Run `alembic upgrade head` again: an invalid index is dropped and built again, a valid one is kept. The build waits for transactions that started before it, so a long-running one delays it. To see a leftover invalid index first: `SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE NOT i.indisvalid;`. The downgrade drops the indexes concurrently as well. No data changes. When `tckdb_deploy.sh` stops on a failed migration it prints the live `alembic current`, because revisions before this one may already be applied while the old API keeps serving.

`b8d4f2a6c1e3` (MRCI levels) merges the levels of theory stored under more than one spelling of an MRCI method, which hash to one level from this revision on. The groups (case and whitespace ignored; the key is what the level is hashed under):

| key | spellings |
|---|---|
| `mrci` | `MRCI`, `MRCISD` |
| `mrci+davidson` | `MRCI+Q`, `MRCI+Davidson`, `MRCI(Q)`, `MRCI+Q(Davidson)`, and the same four after `MRCISD` |
| `mrci-f12` | `MRCI-F12` |
| `mrci-f12+davidson` | `MRCI-F12+Q`, `MRCI-F12+Davidson`, `MRCI-F12(Q)`, `MRCI-F12+Q(Davidson)` |

The grouping is within the level-of-theory model. It does not say that two programs print the same number for one spelling: ORCA's MRCI+Q is an uncontracted selected MRCI with a configurable Davidson variant and Molpro's is internally contracted; the program is on the calculation, not on the level. `MRCI+Pople`, `MRCI+Q(Pople)` and any other name are not merged.

The upgrade stops, changing nothing, when a group cannot be merged. Before upgrading, run:

```bash
conda run -n tckdb_env python backend/scripts/ops/mrci_level_merge_preflight.py   # add --json for a machine-readable report
```

The script runs the migration's own merge in a transaction it rolls back, so it needs a database role that can write; nothing stays written. `merges` lists each level that would be merged away and the level it is merged into, by public ref. `rehashed` lists each level that would take its group's hash. `moved` counts the references that would move (calculations, the energy level of thermo, statmech and kinetics records, energy correction schemes, frequency scale factors, composite scheme inputs). `repaired` lists the tables whose accepted rows would move under a declared repair (one `accepted_science_repair` row per table; the calculation, thermo, statmech or kinetics record keeps its review status). `schemes_reunited` counts the declared composite schemes that cite a level the run merges or rehashes: a scheme's hash is taken over the hash of each input level, so such a scheme is reunited with the scheme its re-derived hash names (a new scheme and declared level where none exists, the stale declared level merged into it, the old scheme row kept), by the pass of `scripts/ops/merge_duplicate_levels_of_theory.py`. `stops` lists, by public ref, each group or scheme the migration would stop on: a merged level cited by a composite scheme's geometry or binding, an energy correction scheme or frequency scale factor the move would repeat, a hash held by another level (named as already merged when it is), or a declared scheme level that cannot be merged into the level its re-derived scheme names (accepted science on it, other references). Exit status 0: nothing to merge; 1: merges and no stop; 2: the upgrade would stop. Merged levels stay as rows with their public refs, so a ref frozen into a release still resolves to the kept level.

After the upgrade, the reproducibility assessment of every record whose level was merged or rehashed (a calculation, a thermo, statmech or kinetics record resting on it) reads `stale` with reason `inputs_changed` on a public read, because the assessment was made over the old level. A curator or admin makes the current one with `POST /reproducibility-assessments/{record_type}/{record_handle}/evaluate` for each record; there is no batch command. The downgrade raises once a level stored under any spelling other than the four keys exists (`MRCISD`, `MRCI+Q`, `MRCI(Q)`, `MRCI-F12+Q`, a spelling with spaces, ...): restore the pre-upgrade `pg_dump`.

### Removing a solve that stops `e8c4a2f6d1b7`

`f4b9d2e6a1c8` (admin deletion of a record that was never approved) sits just before `e8c4a2f6d1b7`, so it can be applied and committed on its own. Run these from the new image, in this order, while the old API keeps serving:

```bash
# 1. Apply the deletion revision alone. It commits; `alembic upgrade head` is not run yet.
conda run -n tckdb_env alembic upgrade f4b9d2e6a1c8

# 2. List what stops the next revision.
conda run -n tckdb_env python backend/scripts/ops/network_solve_requirements_preflight.py     # exit 2 lists the solves

# 3. For each listed solve: a dry run, then the deletion. The actor is an existing active admin user.
conda run -n tckdb_env python backend/scripts/ops/delete_scientific_record.py \
    --actor <admin username> --reason "<why>" --record-type network_solve --public-ref <solve public ref>
conda run -n tckdb_env python backend/scripts/ops/delete_scientific_record.py \
    --actor <admin username> --reason "<why>" --record-type network_solve --public-ref <solve public ref> \
    --apply --i-know-this-is-deployed

# 4. The preflight now exits 0 (or 1 for respellings only); finish the upgrade.
conda run -n tckdb_env python backend/scripts/ops/network_solve_requirements_preflight.py
conda run -n tckdb_env alembic upgrade head
```

With the image `tckdb_deploy.sh` runs, the same four steps are `docker run` commands. `IMAGE`, `DB_NETWORK`, `ENV_FILE` and `MIGRATION_ENV_ARGS` are the deploy script's values: the image tag being deployed, the compose project's network, the API env file, and `--env-file <TCKDB_MIGRATION_ENV_FILE>` when one is set. The alembic steps take the migration credentials; the scripts take the API env file only.

```bash
docker run --rm --network "$DB_NETWORK" --env-file "$ENV_FILE" $MIGRATION_ENV_ARGS -e DB_HOST=db -e DB_PORT=5432 \
    "$IMAGE" alembic upgrade f4b9d2e6a1c8
docker run --rm --network "$DB_NETWORK" --env-file "$ENV_FILE" -e DB_HOST=db -e DB_PORT=5432 \
    "$IMAGE" python scripts/ops/network_solve_requirements_preflight.py
docker run --rm --network "$DB_NETWORK" --env-file "$ENV_FILE" -e DB_HOST=db -e DB_PORT=5432 \
    "$IMAGE" python scripts/ops/delete_scientific_record.py --actor <admin username> --reason "<why>" \
    --record-type network_solve --public-ref <solve public ref> --apply --i-know-this-is-deployed
docker run --rm --network "$DB_NETWORK" --env-file "$ENV_FILE" $MIGRATION_ENV_ARGS -e DB_HOST=db -e DB_PORT=5432 \
    "$IMAGE" alembic upgrade head
```

Then run `tckdb_deploy.sh <tag>` as usual: its `alembic upgrade head` has nothing left to do.

- **A dry run changes nothing.** It runs the deletion in a transaction and rolls it back, so it prints the rows an `--apply` would remove, or the refusal the apply would meet. `--apply` on a database not named `tckdb_test*` also needs `--i-know-this-is-deployed`.
- **A cited solve is refused.** The script exits 1 and prints each citing record (type, public ref, citing column) or each published release in the way. Delete the citing record with the same script (for example `--record-type kinetics`), withdraw the draft release selection, or withdraw the release first, then delete the solve. Nothing is removed by a refusal.
- **The window.** Between step 1 and the API restart the database is at `f4b9d2e6a1c8`, a revision the running API does not know. Its start-up checks, `/readyz` and `/status` only read that a revision exists and report it, so they stay healthy, and reads, uploads and deletions of approved records keep working. After step 3 the audit holds a row with no approval date; the running API's admin audit endpoints (`GET /api/v1/admin/record-deletions` and `.../{public_ref}`) answer 500 until the API is restarted on the new image, because that API's response model requires a date. Nothing else reads the audit.
- **No way back below the deletion revision after step 3.** `alembic downgrade c4a8e1f7d2b6` refuses, changing nothing, while the audit holds a deletion of a record that was never approved: the audit is append-only, so the row can be neither removed nor given a date. Restore the pre-deploy dump instead.


---

## Public-ref backfill

Adding `PublicRefMixin` to an existing table requires more than the column. The full checklist:

1. **Column addition** — add the `public_ref: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)` column via a new revision.
2. **Backfill** — populate the column for existing rows inside the same revision (using the prefix and minting helpers from `backend/app/services/public_refs.py`). The column must be NOT NULL by the end of the migration, so the backfill cannot be deferred.
3. **Unique index / constraint** — `PublicRefMixin` declares `unique=True`. Verify the index lands and the constraint name matches `NAMING_CONVENTION` in `backend/app/db/base.py`.
4. **Prefix registration** — add the new entity to the `PREFIXES` map in `backend/app/services/public_refs.py`. The chosen prefix must be unique and short enough that `prefix + "_" + base32` fits inside `String(40)`.
5. **Tests** — add a test that `public_ref` round-trips, that the prefix is correct, and that two independently-minted refs do not collide. Existing tests under `backend/tests/services/` show the pattern.
6. **Length sanity** — `PUBLIC_REF_LEN` (or equivalent constant) in `backend/app/services/public_refs.py` must remain aligned with the DB column width. Currently both are `40`. If you change one, change both, and update every existing migration's column declaration in the same revision.

Public refs currently fit `String(40)`. The longest observed prefix (`nsolve`, 6 chars) plus underscore plus a 26-char base32 body is 33 chars, leaving 7 chars of headroom. Stay under that.

---

## Operator scripts

The `ops` scripts below read the same `DB_*` environment variables as the API, dry-run by default, and refuse `--apply` on a database whose name is not `tckdb_test*` unless `--i-know-this-is-deployed` is also passed. Take a `pg_dump` first.

**`backend/scripts/ops/backfill_assumed_tau.py`** judges `calc_freq_result` rows whose `imaginary_mode_tau_cm1` is NULL, the way the upload path does: from the calculation's recorded parameters, then from the assumed Hessian method for its software and level of theory. It writes only `imaginary_mode_tau_cm1` and `imaginary_mode_tau_basis`, is idempotent, and prints counts only.

```bash
python backend/scripts/ops/backfill_assumed_tau.py                 # plan: prints the tally, writes nothing
python backend/scripts/ops/backfill_assumed_tau.py --apply         # write
```

**`backend/scripts/ops/reresolve_literature_titles.py`** re-fetches the DOI/ISBN registry title for `literature` rows whose `title_source` is NULL or `depositor_supplied`, and on a hit sets `title` and `title_source = resolved_metadata`. It changes nothing else, so every citing record keeps citing the same row. It prints public refs and title sources only.

```bash
python backend/scripts/ops/reresolve_literature_titles.py                 # dry run: looks up, reports, writes nothing
python backend/scripts/ops/reresolve_literature_titles.py --apply         # write the upgrades
python backend/scripts/ops/reresolve_literature_titles.py --limit 50 --since 2026-10-01
```

**`backend/scripts/ops/compress_stored_artifacts.py`** stores the artifacts uploaded before the storage-encoding revision zstd-compressed (level 19). New uploads are compressed by the upload worker (the `TCKDB_INLINE_WORKER` thread or the worker service) shortly after they commit, so the worker must run for them to shrink. Every reader still gets the original bytes and every object keeps its SHA-256 identity.

```bash
python backend/scripts/ops/compress_stored_artifacts.py                 # dry run: prints the target and what it would convert, writes nothing
python backend/scripts/ops/compress_stored_artifacts.py --apply --i-know-this-is-deployed   # convert; safe to interrupt and repeat
python backend/scripts/ops/compress_stored_artifacts.py --apply --i-know-this-is-deployed --limit 100
```

- Back up the database and the object store first.
- Each compressed object is read back and must decompress to the original digest before its rows are switched; the raw object is deleted last. Disk is freed in the object store only after its own compaction (SeaweedFS volume vacuum, MinIO scanner).
- A digest whose stored object does not match its SHA-256 is left as it is, recorded as an integrity finding, and makes the run exit 1.
- Before a downgrade past this revision run it with `--to-raw --apply --i-know-this-is-deployed`; the downgrade refuses while any row is stored compressed.

**`backend/scripts/ops/mask_stored_gaussian_logs.py`** masks the Gaussian output logs stored before upload masking (revision `c2e8a5d7f419`). It writes each masked object, repoints every artifact row of the old digest at it, and records the old digest as `original_sha256` with the rule and its version. Row ids, public refs and filenames do not change, and the old object stays in the store, unreferenced.

```bash
python backend/scripts/ops/mask_stored_gaussian_logs.py --dry-run         # reads each object; reports what would change, writes nothing
python backend/scripts/ops/mask_stored_gaussian_logs.py --apply --i-know-this-is-deployed   # safe to interrupt and repeat
python backend/scripts/ops/mask_stored_gaussian_logs.py --apply --i-know-this-is-deployed --limit 100
```

- Back up the database and the object store first. Run it after the upgrade and before the artifacts are exported or a release is cut.
- One transaction per digest. The masked object is written and verified before the rows switch, so an interrupted run leaves every row pointing at an object that exists, and a repeat finishes it.
- The report ends with `masked`, `rows`, `unchanged` (not Gaussian, or no timing values), `failed` and `accepted_calculations`. A digest whose latest integrity observation is a break, or whose object cannot be read, is skipped and makes the run exit 1.
- A digest recorded as a custody break is not masked, so its row keeps the unmasked digest. Re-uploading the file cannot repair it: the upload masks the file and lands under the masked digest. Restore the object, then run the script again.
- After the digests, the script removes the uploaded file bodies (`content_base64`) from the stored request of every finished upload job (`complete` or `failed`) and prints `job_payloads scrubbed=N` (`would_scrub=N` on a dry run). Queued and running jobs keep theirs. A worker does the same when a job finishes. Not done with `--sha256`. A backup taken before the run still holds the unmasked bodies.
- A calculation that was ever approved is repointed under a declared `accepted_science_repair` (revision `c2e8a5d7f419`), which needs the database owner role; each changed row is recorded in `accepted_science_repair_change`. The stored reviews and reproducibility assessments of those calculations read stale afterwards, because the artifact's digest is part of what they cover. `--dry-run` reports how many.
- Restoring an archive made before upload masking, or running `migrate_object_store.py` from such a store, brings the unmasked logs back. Run this script afterwards. The old objects the script leaves behind hold the timing values until the orphan sweep (`verify_artifact_integrity.py --reclaim-orphans`) and its purge remove them.
- Before a downgrade past this revision, clear `original_sha256`, `masking_rule` and `masking_rule_version`; the downgrade refuses while any row records an original.

**`backend/scripts/check_evidence_basis.py --approval-preflight`** prints what revision `c9f3b7a1e5d2` will do to this database and writes nothing: how many review rows of statmech, thermo, kinetics, transport and network solve records get their evidence basis stamped, and how many approved rows return to `not_reviewed` because the record is not backed by calculations with an output log for every required role. `--list` names each by public ref. Run it before upgrading. It also prints:

- `superseding_pairs` (with `--list`): each withdrawn record that superseded another, with the superseded record's ref, review status and evidence basis. After the upgrade no approved record stands for that subject until one of the two is approved.
- `under_review_after_an_approval_and_not_approvable`: records approved once, under review now, that are not backed. The upgrade leaves them as they are; they cannot be approved again until backed.
- `release_selections` (with `--list`): standing selections of a withdrawn record, by release and selection ref. One in a published release stops the upgrade; each is listed with `cited_calculations` and `approved_calculations`, the number of calculations its basis reads and how many of them are approved, which says whether attaching output files can apply. One in a draft release does not, and that draft later refuses to publish with 422 `selection_no_longer_approved` until the selection is replaced or the record is approved again.

```bash
python backend/scripts/check_evidence_basis.py --approval-preflight          # counts
python backend/scripts/check_evidence_basis.py --approval-preflight --list   # every withdrawal by public ref
```

What the upgrade means for an instance:

- The number of approved product records drops by the number of withdrawals the preflight prints. A read at the approved floor (the curated profile, an export or a selection with `min_review_status=approved`) stops showing them.
- The upgrade stops, changing nothing, when a withdrawn record is a standing selection of a published dataset release. Either withdraw the release, or attach the missing output files so the record is backed, then upgrade. Attaching works only when the record's evidence basis is `calculations` (it cites a calculation for every required role) and those calculations are not themselves approved: an output file cannot be added to an approved calculation, the insert is refused, and the upgrade still stops. For such a record, and for one with basis `none` or `partial_calculations`, which cannot gain calculations while approved, withdrawing the release is the only way. The revision's stop message and the preflight (`published_release_selection_remedies`) say the same, and name for each record how many of its cited calculations are approved.
- A withdrawn record that is a candidate of a published release but not selected by it does not stop the upgrade. The release still verifies; its live-divergence report then differs in `candidate_records.ndjson` and `review_history.ndjson`.
- A superseded record can be approved again while no record that supersedes it is approved. Where the upgrade withdraws a superseding record, re-approve the superseded one if it is backed; the supersession stays recorded, and approving the superseding record later deprecates the superseded one again.
- The downgrade drops the two CHECKs only. It restores no approval and removes no stamp or event.
- Approving a submission approves every linked record that can be approved and leaves unbacked product records as they are. When the submission supersedes another and skipped a product record, the earlier submission's records that no record of the new one replaces stay approved and the approve response lists them in `superseded_records_kept`; deprecate them by hand once the replacement is complete. A calculation of the earlier submission that is under review is left as it is and listed in `calculations_left_in_place`. `GET /submissions/{id}` lists them in `records_awaiting_approval`; each can be approved on its own once backed. A submission whose approvable records were all approved already closes with `approved_record_count` 0.
- Records deposited from a mechanism file (CHEMKIN, Cantera) have no calculations and cannot be approved. Export them with `min_review_status` below `approved`.
- A reported network solve cannot be approved. A selection or export that should hold it states a floor below `approved`.
- After the upgrade, a change that would leave an approved record without its calculations or output logs is refused with 409 `approved_record_basis_lost`. Move the record out of `approved` first.

---

## Self-hosted / Raspberry Pi note

Single-node and Raspberry-Pi deployments follow the same flow as any other deployed DB. Two extra notes:

- **Backup destination matters.** Do not back up to the same physical disk as the DB. For Pi setups, dump to an attached drive, network share, or rsync to a remote host.
- **Migration timing matters.** Schema changes that touch large tables can be slow on lower-end hardware. Run migrations during a quiet window and watch `pg_stat_activity` for long-running queries.

Otherwise the upgrade flow is identical: `pg_dump` → `alembic upgrade head` → smoke test.

---

## Operator checklist

A short, copy-pasteable checklist for each upgrade:

- [ ] Pull the new application version on the host.
- [ ] Confirm the conda env (or container image) matches the deploy target.
- [ ] Run `alembic current` and `alembic history` to confirm what is pending.
- [ ] Read each pending revision's docstring; flag any backfill or data-migration step.
- [ ] Take a `pg_dump` and verify the file is non-empty.
- [ ] If the migration touches artifact-referencing columns, mirror the object store too.
- [ ] Run `alembic upgrade head` (or step `+1` at a time for large change sets).
- [ ] Confirm `alembic current` shows the new head.
- [ ] Smoke-test `/health`, one scientific read, and one authenticated route.
- [ ] Restart the API service (`systemctl restart tckdb-api.service` or compose equivalent).
- [ ] Watch logs for 5–10 minutes for unexpected 500s or `column does not exist` errors.
- [ ] Record the upgrade (timestamp, revision range, who ran it) somewhere the lab can audit.

A backup you have never restored is a hypothesis. Test a restore at least once a quarter.

---

## See also

- `.claude/rules/migration-rules.md` — contributor rules for writing revisions.
- [`docs/deployment/README.md`](../../../docs/deployment/README.md) — overall deployment guide entry point.
- [`docs/deployment/shared-private-deployment.md`](../../../docs/deployment/shared-private-deployment.md) — lab/group deployment, including backup and restore.
- [`docs/deployment/self_hosted_single_node.md`](../../../docs/deployment/self_hosted_single_node.md) — single-node operator guide with concrete commands.
- [`backend/alembic/versions/`](../../alembic/versions/) — the revision.
