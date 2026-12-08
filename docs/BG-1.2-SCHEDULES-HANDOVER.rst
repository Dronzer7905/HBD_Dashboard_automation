BG-1.1 verification and BG-1.2 staggered schedules
================================================

Baseline and GitHub findings (4 December 2026)
---------------------------------------------

Main was fetched and fast-forwarded to 5984088. BG-1.1 commit eaf45fa is
already included through direct merge e78fa13, without an associated PR.
The lead/phase1-integrated-ingestion-mapping branch is 15 commits behind main.
The existing unrelated zepto_routes.py edit in the main checkout was preserved.

Ingestion API checks run 46691636284, number 12, attempt 2 failed during
SQLite mapping regressions. Its Celery step passed; subsequent ingestion
and PostgreSQL steps were skipped. Re-running an old commit does not apply
these new fixes.

Changes
-------

* Remove the redundant embedded-worker hostname and pass ExecutionPolicy
  Bypass in Windows launcher tests and nested worker/Beat launch requests.
* Restrict automatic matching to eligible unmapped sources explicitly. The
  source-list query now defaults to all records on main; allowing auto-map
  to inherit that default repeated writes and audits on subsequent requests.
* Align mapping tests with main's intentional public category-read policy
  and explicit production feature support. Invalid JWTs and unauthenticated
  mutations remain rejected. No production environment is used in tests.
* Add opt-in schedules, a standalone Beat runner, a Redis owner lease and
  runtime task/queue checks. Scheduler status reports the Beat heartbeat,
  planned schedule IDs, enablement and missing-task reasons.

Schedule contract
-----------------

The user confirmed India Standard Time (Asia/Kolkata). The Celery app stays
UTC so existing maintenance schedules retain their timing. Fixed IST times
are converted to UTC including their previous-day offsets:

===================================  =======================  ====================
Schedule ID                          Requested time (IST)     Beat clock (UTC)
===================================  =======================  ====================
news-scraper-every-45-mins            Every 45 minutes         Interval 2700 seconds
quick-commerce-daily-2am             Daily 02:00              Daily 20:30 prior day
zomato-menus-twice-weekly            Tue/Thu 03:00            Mon/Wed 21:30
gdrive-heavy-sync-weekly             Sunday 01:00             Saturday 19:30
===================================  =======================  ====================

The brief's */45 cron expression alternates 45- and 15-minute gaps. An
actual 45-minute interval implements its stated cadence. This interval is
relative to Beat's persisted last run, not a fixed wall-clock minute list.

Existing maintenance definitions remain unchanged. Start workers and Beat
using exactly one of Supervisor, Compose, PM2 or start_all.ps1. Do not run
several process managers for the same deployment. The Compose Beat state is
on beat_state; Supervisor/PM2 use /tmp/hbd-beat-schedule and PowerShell uses
backend/logs/beat/schedule. Persist these paths if restart continuity across
container/host replacement is required. A local pidfile prevents duplicate
same-path runners; the Redis lease suppresses competing publishers sharing
the same broker database. Use separate broker databases for environments.

Enablement and runtime checks
-----------------------------

HBD_ENABLED_SCRAPER_SCHEDULES is empty by default. To enable a job, first
implement and import/register its actual Celery task, verify its queue's
worker, then set the comma-separated schedule IDs in backend/.env or the
process environment and restart workers/API/Beat. Unknown IDs fail startup.
HBD_SCRAPER_TIMEZONE defaults to Asia/Kolkata; UTC is also supported.

All four task names in the brief are absent from backend/tasks on this
baseline. Existing per-platform scraper tasks are not substitutes for the
missing aggregate tasks. Even explicit opt-in cannot activate an unregistered
task. Future news collection must also include its BG-1.4 scoring gate.

Before each due publication, Beat requires a live worker that BOTH registers
the task and consumes its routed queue. Missing workers, unavailable broker,
missing tasks or lease loss skip that occurrence. The next normal schedule
is retained; there is no automatic catch-up/retry of a skipped occurrence.
Inspection, broker connection and publication use bounded timeouts/retries.
Only the owner renews/releases hbd:beat:lease (60-second expiry). Beat ticks
at most every ten seconds and rechecks ownership after inspection/connect.
The lease is a heartbeat, not evidence that any scraper succeeded. Task
execution still needs idempotency, overlap controls and failure recovery in
the eventual worker implementations. Celery delivery is not exactly-once.

GET /api/schedulers/status distinguishes registered, enabled, requested,
planned_schedule_id and disabled_reason. Both planned_schedule and schedule
are expressed in schedule_timezone (UTC); scraper_timezone is Asia/Kolkata.
Beat health is healthy/offline/unavailable from the live lease. Existing
last_run fields track manual triggers; scheduled execution history is not
added by this change. Manual trigger authorization/behavior is preserved.

Verification
------------

Local verification uses an isolated Python 3.13.18 environment with the same
dependency list as ingestion-tests.yml, Celery 5.7.0, and PostgreSQL 18
binaries. No company database, actual scraper, external feed or production
Beat process is started. The PostgreSQL runners create their own disposable
loopback clusters and remove them after stopping their owned servers.

Commands from the repository root (substitute the isolated interpreter)::

  python -m unittest discover -s backend/tests -p 'test_celery*.py' -v
  python -m unittest discover -s backend/tests -p 'test_mapping*.py' -q
  python -m unittest discover -s backend/tests -p 'test_ingestion*.py' -q
  python backend/tests/run_mapping_postgres.py --postgres-bin <owned-test-binaries>
  python backend/tests/run_ingestion_postgres.py --postgres-bin <owned-test-binaries>
  git diff --check

Local results are recorded in the accompanying verification JSON. Remote
CI must be checked against the exact pushed head in GitHub Actions.
The SQLite ingestion suite skips ten PostgreSQL-only cases; the PostgreSQL
ingestion suite executes all of them. Expected error logs exercise rollback,
authorization denial and persisted worker failure. Queue tests execute four
real synthetic workers, proving lightweight and legacy delivery while heavy
work blocks. Schedule tests verify IST/day boundaries after serialization,
disabled persisted entries, worker/queue co-location and actual Beat-to-worker
delivery using the memory transport. Redis lease outcomes are mocked in the
offline suite; live Redis/production failure recovery remains an operator
verification item.

Operational completion boundary
-------------------------------

BG-1.1 routing and BG-1.2 schedule/runner code can be regression verified.
Live execution of the four planned scrapers cannot be certified while their
task implementations are absent. Keep them disabled. This handover does not
claim those separate worker assignments, live server verification or
production acceptance are complete. Do not open a PR until the user's
verification requirement is satisfied.
