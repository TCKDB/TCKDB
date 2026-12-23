# Monitoring and alerting

How to know TCKDB is broken without looking. Written to be re-runnable on a
fresh host by someone who has not done this before.

## The idea, in one page

There are three separate jobs, and it is worth keeping them separate in your
head because most confusion about monitoring comes from mixing them up. Before
them sits one precondition that all three inherit.

**0. The endpoint has to cover every hard dependency.** This comes first
because it is the one that bites. A health check that omits a dependency is
not merely incomplete — it converts an outage into a confident all-clear, and
everything downstream of it (the checker, the dead man's switch, the deploy
verification) inherits the lie. See "What a missing component costs" below;
it is not hypothetical here.

**1. The system reports on itself.** An endpoint answers "is anything wrong,
and what". TCKDB has three, and they are not redundant:

| Endpoint | Question | Consumer |
|---|---|---|
| `/api/v1/health` | is the process alive? | a restarter |
| `/api/v1/readyz` | can it serve traffic? | a load balancer |
| `/api/v1/status` | is anything wrong, and what? | a human, and the checker below |

The split matters. *Liveness* failing means restart me. *Readiness* failing
means stop sending me traffic but do **not** restart me — I may be waiting on
the database, and restarting would only lose in-flight work. `/status` is the
rich one, and it deliberately returns **200 even when degraded**: if it
returned 500, a checker could not tell "the site is down" from "the site is up
and telling me the worker died", and those are different problems.

Because they answer different questions, they cover different things. Artifact
storage appears in `/status` but deliberately *not* in `/readyz`: with the
object store down, every read and every query still works, so pulling the
instance out of rotation would turn a partial outage into a total one. "Is
anything wrong" and "should you route to me" are not the same question.

**2. Something polls that endpoint and decides whether to bother you.**
`scripts/ops/tckdb_alert_check.sh`, run every 5 minutes by a systemd timer. It
notifies **only when the answer changes** — broken *and* recovered. An alert
that fires every five minutes is one you learn to ignore, and an alert you
ignore is worse than none.

**3. Something notices when the whole host disappears.** This is the part
people get wrong, including in the first version of this setup. The checker in
step 2 runs *on the Pi*. If the Pi loses power, the checker dies with it and
you hear **nothing** — the silence is indistinguishable from everything being
fine.

The rule: **your alerting must not share a failure domain with the thing it
watches.** The fix is a *dead man's switch* — the Pi pings an external service
on a schedule, and that service alerts when the ping *stops*. Absence becomes
the signal. Setup is in the last section.

**4. Something notices when the checker dies but the host does not.** The
narrower and more likely version of (3), and the one that hid for longest: the
host is fine, the API is fine, and the *checker* is gone. The timer was never
enabled, the unit failed on a missing `EnvironmentFile`, `ExecStart` points at
a path the repo has since moved. Nothing is pushed, nothing complains, and the
absence of alerts reads as good news. Two mechanisms cover it, in two failure
domains: `TCKDB_DEADMAN_URL` (external, also covers the host dying) and
`OnFailure=tckdb-alert-failed.service` (local, catches the cases where the
script never gets far enough to ping anything). Neither alone is enough.

## What `/status` reports

```json
{
  "status": "ok",
  "degraded": [],
  "warnings": [],
  "components": {
    "database": {"healthy": true, "alembic_revision": "d5b8e2f4a916", "reason": null},
    "worker": {
      "inline": true, "thread_alive": true,
      "queued": 0, "oldest_queued_age_seconds": null,
      "queue_stalled": false, "healthy": true, "reason": null
    },
    "artifact_storage": {
      "endpoint": "http://seaweedfs:9000", "bucket": "tckdb-artifacts",
      "healthy": true, "reachable": true, "reason": null,
      "storage_full": false, "storage_full_observed_at": null,
      "warnings": []
    }
  }
}
```

`status` is `"ok"` only when `degraded` is empty; both are derived from the
same set of unhealthy components, so anything consuming this should check
both rather than rely on that derivation staying true. All three consumers
now do: `tckdb_deploy.sh`'s verification loop, `tckdb_alert_check.sh` (on both
its `jq` and its `jq`-free parse paths), and `.github/workflows/uptime-check.yml`.
A `status: "ok"` accompanied by a non-empty `degraded` is reported as its own
kind of fault — the endpoint contradicting itself has a different fix from a
component being down.

Reading one of two fields is exactly how monitoring comes to vouch against an
outage, which has happened here once already. It is cheap to read both, and
the cost of not doing so is paid in a way you cannot see.

### `warnings`: true but not yet broken

`degraded` is what the alerters **page** on. `warnings` is a second array for
things that are true and not yet broken, and it is deliberately separate:

- a warning never appears in `degraded`,
- the component reporting it keeps `healthy: true`,
- `status` stays `"ok"`,
- both alerters deliver it at low priority (ntfy `Priority: low`) and neither
  turns its run red.

That separation is the whole design. An alert that fires while every upload
still succeeds is an alert an operator learns to swipe away — and the real
outage alerts go with it, because they arrive on the same channel.

Each entry names the component it came from and carries a stable `code` so a
consumer can branch on it without parsing prose:

```json
{
  "component": "artifact_storage",
  "code": "artifact_storage_headroom_low",
  "summary": "artifact storage has 41,943,040 bytes of headroom, less than the 67,108,864-byte artifact TCKDB will accept, so a full-size upload may be refused. The limit is usable free space the object store reports (41,943,040 bytes, after any minimum the store keeps free); free disk.",
  "headroom_bytes": 41943040,
  "max_artifact_bytes": 67108864,
  "source": "free_space",
  "measured_at": "2026-08-22T09:41:07.123456+00:00",
  "free_bytes": 41943040,
  "volume_slot_bytes": 3221225472
}
```

**The only warning today is "the object store is running out of room".** It is
a byte count and not a percentage on purpose: "80 % full" reads as safe, and it
is not safe if the remaining fifth is smaller than the next upload. The
predicate is `headroom < MAX_ARTIFACT_BYTES` — *the store no longer has room
for the largest artifact TCKDB will accept*, which is a claim about the next
real write.

`source` is `free_space` or `volume_slots`, and it matters because the
remedies differ: "free disk" and "give SeaweedFS more volume slots" send you to
different places. It is the tighter of the two arms, and either may be absent.
Both come from the store itself when `S3_SEAWEEDFS_MASTER_URL` is set: free
disk from the volume server's `/status`, and slot room (empty slots times the
volume size limit, plus what the bucket's volumes can still take) from the
master's status page. Measured on 4.47, a store ran out of slots with 63 MiB of
disk still free, which is why slots are an arm of their own;
`volume_slot_bytes` in the warning carries that number. Against AWS S3, any
other S3 store, or SeaweedFS with the variable unset, no request is made, every
arm is absent and no warning is ever raised. Both numbers are read fresh on
every poll.

The worker block carries two independent signals because neither is sufficient:

- **`thread_alive`** — the worker runs as a thread inside the API process
  (`TCKDB_INLINE_WORKER=true`, appropriate at this scale). If that thread dies,
  the process stays up, systemd sees a healthy service, the API keeps answering
  200, and `/jobs/*` keeps accepting uploads that will never be processed. This
  is the silent failure the whole endpoint exists for.
- **`queued` / `oldest_queued_age_seconds`** — if a job has sat unclaimed for
  more than 5 minutes, nothing is picking up work, whatever shape the worker
  is deployed in. This catches a dead *separate-process* worker too, but only
  says anything when there is work to do.

The obvious signal — a worker heartbeat — does not work here:
`upload_job.heartbeat_at` is written only *while processing a job*, so an idle
worker and a dead one look identical. Hence checking the thread directly.

The **`artifact_storage`** block answers "can an upload's files actually be
stored". Artifacts (ESS output logs, checkpoints) go to an S3-compatible object
store, not to PostgreSQL, so it fails entirely independently of the database
and the worker — which is exactly why it has to be listed here.

- **`endpoint` / `bucket`** — *what the API tried to reach*, not just whether
  it worked. This is the field that turns a confusing outage into a five-second
  diagnosis. The URL is reduced to `scheme://host:port` before it is reported,
  so a credential accidentally embedded in `S3_ENDPOINT_URL` cannot leak from
  this public endpoint.
- **`reachable`** — `false` means no HTTP response came back at all: wrong
  address, service down, DNS or TLS failure. `true` with `healthy: false` means
  the store answered and refused: the bucket does not exist, or the credentials
  are rejected. Different symptoms, different fixes, so they are never
  collapsed into one "storage is broken". (`database` splits *unreachable* from
  *schema not initialised* for the same reason.)
- The probe is a **`head_bucket`**, not a write — no load, no stray objects,
  no dependence on write quota. It is bounded by a short botocore timeout
  *and* a hard wall-clock deadline enforced outside botocore, because
  botocore's timeouts do not cover every way a call can stall (DNS is the
  usual one). A dead object store degrades `/status`; it must never hang it.
  A hung `/status` reads to a checker as "host down", which is the wrong page
  of the runbook.

### What a missing component costs

On 2026-08-05 the containerised API ran with
`S3_ENDPOINT_URL=http://127.0.0.1:9000`, inherited from the earlier deployment
where the API ran on the host under systemd. Inside a container that address is
the *container's own* loopback, where nothing is listening.

Every artifact-bearing upload returned 503. Meanwhile `/status` — which then
covered only the database and the worker — reported fully healthy, so the
5-minute checker never fired, the dead man's switch kept receiving its pings
(the host was fine; only a dependency was not), and the deploy script's
post-deploy verification, which waited for `status:ok`, passed throughout. The
monitoring did not miss the outage so much as vouch against it.

Two lessons, both now enforced in code:

1. Anything that can fail *alone and silently* while the rest stays green must
   appear in `/status`. When you add a hard dependency to the API, add it here
   in the same change.
2. Report **what was reached for**, not only the verdict. Every value in that
   deployment's configuration was individually valid; the only way to see the
   fault was to see the address in use.

### The same probe, at boot

`/status` answers on demand. That fault was answerable from the first second
of the process's life, and no one asked for hours. So the API now probes the
object store once during startup and writes a single line into the container
log, naming the endpoint and bucket it tried:

```text
startup: ARTIFACT STORAGE UNAVAILABLE - endpoint=http://127.0.0.1:9000 bucket=tckdb-artifacts reachable=False reason=...
```

That is where the deploy script already sends you (`docker logs tckdb-api |
tail -50`), so the diagnosis is waiting before anyone looks for it.

It **never fails startup.** With the object store down, reads, queries and
uploads without attached files all still work; exiting would replace a partial
outage with a total one — the same reasoning that keeps artifact storage out of
`/readyz`. It reuses `/status`'s probe, and therefore its wall-clock deadline,
so an unreachable endpoint costs a bounded few seconds of boot and can never
hang it. Set `TCKDB_STARTUP_PROBES=false` to opt out of this and the database
encoding probe together; the test suite does, because it builds the app
hundreds of times.

## Metrics for Prometheus

`/status` says what is wrong now. Request rate, error rate and response times over time come from metrics the API
serves in the Prometheus text format, at `/metrics` on a port of its own.

| Variable | Default | Meaning |
|---|---|---|
| `TCKDB_METRICS_PORT` | unset (off) | Port for `/metrics`. Unset or empty: nothing is measured or started. |
| `TCKDB_METRICS_HOST` | `127.0.0.1`; `0.0.0.0` in the API image | Address the port binds to. |

**Never publish this port.** It has no authentication. Do not add it to `ports:` in a compose file, to a reverse
proxy or to a tunnel. A Prometheus on the same compose network reaches it as `tckdb-api:<port>`. The port must
differ from the port the API itself listens on; if they are equal the API cannot start.

`/metrics` is not a route of the public API, and the metrics port answers no other path.

**Run one API process per container.** The figures belong to the process that serves them and the port can be bound
once. A second process, such as an extra uvicorn worker, logs an error beginning `metrics: cannot listen` and runs
without metrics, so what Prometheus reads covers only one of the processes. The same applies when the port is taken
by anything else: the API starts without metrics and logs that line. A value that is not a port number stops the
API from starting.

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `http_requests_total` | counter | `method`, `route`, `status` | Requests answered. |
| `http_request_duration_seconds` | histogram | `method`, `route` | From receiving a request to the end of its response. |
| `http_requests_in_progress` | gauge | | Requests being handled. |
| `tckdb_db_pool_size` | gauge | `pool` | Connections the pool keeps open at most. |
| `tckdb_db_pool_checked_out` | gauge | `pool` | Connections in use. |
| `tckdb_db_pool_overflow` | gauge | `pool` | Connections open beyond the pool size. |
| `tckdb_job_queue_jobs` | gauge | `queue` | Jobs waiting. |
| `tckdb_job_queue_oldest_age_seconds` | gauge | `queue` | Age of the oldest waiting job; 0 when none waits. |
| `tckdb_job_queue_read_success` | gauge | | 0 when the database did not answer; the two queue figures are then absent. |
| `tckdb_build_info` | gauge (always 1) | `version` | Installed backend version. |
| `process_*`, `python_*` | | | Memory, CPU, open files and garbage collection, from the client library. |

`pool` is `requests` or `api_key_stamps`. `queue` is `upload` or `machine_review`, with the same definitions as the
worker blocks of `/status`.

`route` is the route template, such as `/api/v1/scientific/calculations/{calculation_ref_or_id}`, never the path
that was asked for. Two values are not templates: `unmatched` (no route answered, including slash redirects) and
`not_routed` (answered before routing: a rate limit, a body cap or a CORS preflight). A method outside the usual
HTTP set is `OTHER`. `status` is the status code; `500` also covers a response that broke after it had started, and
`none` means the client left before anything was sent.

Not covered:

- a separate `app.workers.upload_worker` process (its backlog still shows in the queue figures);
- requests a reverse proxy answers itself, such as its own 413 or 502.

The queue figures are read over a database connection of their own, with a two-second limit, so a scrape still
answers when the database is down or the request pool is full.

## Setting it up on a fresh host

**1. Pick a topic name.** ntfy topics are public to anyone who knows the name,
so treat it like a password:

```bash
echo "tckdb-$(head -c 9 /dev/urandom | base32 | tr '[:upper:]' '[:lower:]')"
```

**2. Install the ntfy app** (Android/iOS/desktop) and subscribe to that topic.

**3. Write the environment file** — kept separate from the unit because unit
files are world-readable:

```bash
install -m 600 /dev/null ~/.config/tckdb-alert.env
cat > ~/.config/tckdb-alert.env <<'EOF'
TCKDB_NTFY_TOPIC=tckdb-your-random-topic-here
TCKDB_STATUS_URL=https://tckdb.example.com/api/v1/status
EOF
```

**4. Install the units and start the timer:**

```bash
sudo cp backend/scripts/ops/tckdb-alert.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tckdb-alert.timer
```

**5. Verify it works, rather than assuming:**

```bash
systemctl list-timers tckdb-alert.timer      # when does it next run?
sudo systemctl start tckdb-alert.service     # run it once, now
journalctl -u tckdb-alert -n 20 --no-pager   # what did it decide?
```

**6. Prove the alert path end to end.** A monitoring system you have never seen
fire is a monitoring system you do not have:

```bash
curl -H "Title: TCKDB test" -d "If you see this, alerting works." \
  ntfy.sh/tckdb-your-random-topic-here
```

Then break something on purpose — `sudo systemctl stop tckdb-api` — run the
check, confirm the push arrives, start it again, confirm the recovery push
arrives. Ten minutes, and it is the only way to know.

## The dead man's switch (covers the checker dying, and the host with it)

The checker above cannot report its own death. Close that with a free external
service — [healthchecks.io](https://healthchecks.io) is the usual choice —
which expects a ping on a schedule and alerts when one does not arrive.

1. Create a check with a period of 10 minutes and a grace of 5.
2. Copy its ping URL.
3. Add it to `~/.config/tckdb-alert.env` as `TCKDB_DEADMAN_URL=...`. The
   checker pings it itself; there is nothing to append and no second timer.
4. Point healthchecks.io's notification at the **same ntfy topic**, so both
   classes of alarm land in one place.

**Treat the ping URL exactly like the ntfy topic: it is a password.** Its path
is the whole credential, and anyone holding it can forge this heartbeat and keep
the alerts quiet for as long as they like — silencing the one channel that
covers the host dying. It lives only in the env file (and, for the CI watchdog,
in a repository secret), never in this repository, and neither script logs it:
a failed ping names the host it could not reach and curl's exit code, and
nothing that can be replayed.

**The ping means "the checker ran", not "TCKDB is well",** and it is sent on
every completed run including a degraded one. That distinction is the whole
design. If the ping were conditional on a healthy verdict, an object-store
outage would stop the heartbeat, healthchecks.io would page *the host is gone*,
and you would go looking for a dead Raspberry Pi while the Pi was pushing an
accurate description of the real fault to your phone — the wrong page of the
runbook, produced by your own monitoring. The two channels answer two
questions and must never be collapsed into one.

The ping is deliberately **not** sent when the script aborts before reaching a
verdict — an unset `TCKDB_NTFY_TOPIC`, say. That is a dead checker, and its
silence is the only signal it can send. Forging a heartbeat there would be
worse than having none.

If `TCKDB_DEADMAN_URL` is unset the checker pushes one notice saying so, on its
first run, and then never mentions it again. An unmonitored monitor is worth
exactly one interruption.

### When the checker cannot even start

`tckdb-alert.service` carries `OnFailure=tckdb-alert-failed.service`, so a unit
that fails — moved `ExecStart` path, unreadable `EnvironmentFile`, exit 2 from
a missing topic — pushes *"TCKDB health checker FAILED"* rather than leaving a
red unit nobody looks at. Install it alongside the others:

```bash
sudo cp backend/scripts/ops/tckdb-alert-failed.service /etc/systemd/system/
sudo systemctl daemon-reload
```

It runs on the same host, so it cannot cover the host going away; that is what
the dead man's switch is for. Between them: the Pi tells you when a component
breaks, systemd tells you when the checker breaks, and healthchecks.io tells
you when the Pi stops talking at all. No one of them depends on another
surviving.

**What it can and cannot report.** Three things had to be fixed before the
sentence above was true of the shipped units, and each had failed silently:

- The alert unit's `EnvironmentFile=` had no leading `-`. Without it systemd
  refuses to *start* the unit when the file is missing — and a missing
  `EnvironmentFile` is one of the reasons `tckdb-alert.service` fails, so both
  units died of the same cause and nothing was pushed. It now carries the `-`.
  The main unit deliberately does not: it cannot check anything without the
  topic, so a missing file *should* fail it and fire `OnFailure=`.
- With the file present but `TCKDB_NTFY_TOPIC` unset, the push went to
  `https://ntfy.sh/` — a valid URL, answered, `curl` happy, unit green, nobody
  told. It now refuses with exit 78 and says so in the journal. **There is no
  push in this case and there cannot be**, because the topic is the address;
  what covers it is the dead man's switch and a unit visible in
  `systemctl --failed`.
- `SuccessExitStatus=0 1` told systemd that exit 1 was fine, so that an
  accidental death — bash exits 1 on an unbound variable — was recorded as a
  successful check and `OnFailure=` never fired. `tckdb_alert_check.sh` now
  exits **2** for any exit taken before it reaches a verdict, and 2 is not in
  `SuccessExitStatus`. Do not add it.

Prove it, rather than assuming — the same ten minutes that is the only way to
know anything about monitoring:

```bash
sudo systemctl stop tckdb-alert.timer     # then wait past the deadman period
# expect: a healthchecks.io alert, and no ntfy traffic at all
sudo systemctl start tckdb-alert.timer

sudo systemctl start tckdb-alert-failed.service   # expect one push, unit green
sudo mv ~/.config/tckdb-alert.env{,.bak}
sudo systemctl start tckdb-alert-failed.service   # expect 78/CONFIG and a
sudo mv ~/.config/tckdb-alert.env{.bak,}          # journal line, not silence
```

The behaviour above is covered by `backend/tests/ops/test_alert_check_liveness.py`,
which runs the real script as a subprocess against a fake host and asserts what
reaches the outside world on each broken path — including that a checker which
refuses to start sends nothing, that the alert unit's `ExecStart` really does
deliver a push when run, and that it refuses rather than posting to an empty
topic. Systemd itself is not available to the test suite, so the `-` on
`EnvironmentFile=` and the `SuccessExitStatus=` list are asserted by reading the
units; both were verified by hand with `systemd-run --user` against the shipped
files.

## The same problem, one level out: monitoring CI

Everything above watches the deployment. The *tests* have the identical hole,
and it went unnoticed for longer.

`.github/workflows/backend-nightly.yml` runs the full suite at 02:17 UTC. It is
the only job covering the third of the suite the two PR gates never touch, so
it is the only thing standing between that third and silent rot. On 2026-08-10
it was found to have failed on **every run back to 2026-07-31** — eleven
consecutive nights, conclusion `failure` each time — and nobody knew. GitHub
does not email about a red scheduled run, a red nightly leaves no mark on any
PR, and the Actions tab is not somewhere anyone passes daily. The suite was
still being paid for; it had simply stopped being read.

`.github/workflows/ci-watchdog.yml` closes that, and it is shaped by the same
three rules as the deployment alerting:

**It watches for silence as well as for failure.** A workflow that stops
running produces no failures, so anything that only watches for failures
reports it as healthy — the same shape as a dead checker looking like a healthy
Pi. GitHub disables scheduled workflows in a repository with 60 days of no
commit activity, and `uptime-check.yml` — the dead man's switch for the
deployment itself — carries exactly that exposure. So each watched workflow
gets an expected cadence, and a run older than it is a fault in its own right:

| Watched | Expected | Silent after |
|---|---|---|
| `backend-nightly.yml` | daily | 30h (GitHub's cron has drifted 3h here) |
| `uptime-check.yml` | every 15 min | 6h (high-frequency crons are dropped under load) |

**It is edge triggered.** Eleven identical failures must not become eleven
identical pushes. A notification goes out when the verdict *changes* —
green→red, red→green, running→silent — plus one reminder per seven further
consecutive failures so a long breakage does not fade back into silence. The
marker rides in the Actions cache, since a hosted runner keeps no disk; losing
it is benign by construction, because an empty state makes the next bad verdict
look like a fresh edge, so the worst case is one duplicate push and never a
missed one.

**It advances that marker only after ntfy accepts the push,** for the same
reason the Pi-side checker does.

**It counts what it checked, and a run that checked nothing is not a pass.**
Every entry of `TCKDB_WATCHED_WORKFLOWS` that is not `file.yml:hours` used to be
warned about and skipped, so a whole list of typos left the loop with nothing to
do — and the script then exited 0 *and pinged the dead man's switch*, so the
external monitor vouched for a checker that had checked nothing. The verdict
count is now printed before the result (`watched=2 verdicts=2 unchecked=0`), and
zero verdicts suppresses the heartbeat and exits 2. Note that an *empty* or
unset `TCKDB_WATCHED_WORKFLOWS` is not this case: it falls back to the built-in
list, which is correct and stays that way.

Its exit codes are the ones
[`verify_artifact_integrity.py`](../../scripts/ops/verify_artifact_integrity.py)
uses, deliberately, so two scripts in one directory need one scheme:

| Code | Means | Runbook |
|---|---|---|
| 0 | every watched workflow is green and running | nothing to do |
| 1 | something is red or silent, or a push could not be delivered | read the push; fix the workflow |
| 2 | something in scope was **not checked** — a malformed watch-list entry, an unreadable API, an unparseable run list, or no verdict at all | fix the invocation or the token, then re-run; this run is not evidence of anything |

1 wins when both are true, because a red nightly is the more actionable of the
two. There is no `--allow-empty` equivalent, unlike the integrity sweep: an
empty corpus is a legitimate state for a fresh deployment, while watching
nothing is never a legitimate state for a watchdog.

The integrity sweep has a fourth code, `3`, that this watchdog will never emit:
it means the run *repaired* something — it put a held object back because a
committed row referenced it. A watchdog reads state and changes none, so it has
nothing to report under that code. The shared meanings of `0`, `1` and `2` are
unaffected.

The push names the workflow, the branch, the consecutive-failure count, the
commit, the failing job and step, and links the run — because "nightly failed"
with nothing to act on is how people learn to ignore an alert, which is the
thing being fixed.

### What watches the watchdog

Nothing in GitHub. `ci-watchdog.yml` is itself a scheduled workflow, so the
60-day disable takes it down alongside the workflows it watches: the same
failure domain, which is the one thing monitoring must not share. Close it the
way the Pi-side checker closes it — an external dead man's switch:

```bash
# healthchecks.io check, period 1 day, grace 6 hours
gh secret set TCKDB_DEADMAN_URL --repo TCKDB/TCKDB
```

Until that secret exists the job says so in its own log on every run, and the
gap is real rather than covered. (GitHub does email the repository owner before
disabling scheduled workflows for inactivity, which is a backstop, not a
monitor.)

### Proving it, rather than assuming

The same ten minutes as everything else on this page. The script takes its
GitHub API base, its ntfy server and its state directory from the environment,
so it can be pointed anywhere:

```bash
export TCKDB_NTFY_TOPIC="tckdb-scratch-$(head -c 6 /dev/urandom | base32 | tr '[:upper:]' '[:lower:]')"
export GH_TOKEN="$(gh auth token)"
export TCKDB_WATCHDOG_STATE_DIR=/tmp/watchdog-state
bash backend/scripts/ops/tckdb_ci_watchdog.sh          # expect a push
curl -s "https://ntfy.sh/${TCKDB_NTFY_TOPIC}/json?poll=1" | jq -r .message
bash backend/scripts/ops/tckdb_ci_watchdog.sh          # expect silence
```

`backend/tests/ops/test_ci_watchdog.py` runs the real script as a subprocess
against a fake GitHub API and a fake ntfy, and asserts what leaves the machine
on each path — including that an unreadable or wrong-shaped run history is
reported loudly rather than read as green, which is the one way this watchdog
could quietly vouch against the outage it exists to find.

## Redeploying elsewhere

Everything above is three files in the repo — the script and the two units —
plus one environment file holding a topic name. Nothing is baked into the host.
On a new machine: copy, set `TCKDB_STATUS_URL` to the new address, enable the
timer, send the test push. If you keep using the same ntfy topic, alerts from
the old and new deployments arrive in the same place, which is usually what you
want during a migration.
