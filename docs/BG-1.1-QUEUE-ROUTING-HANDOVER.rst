BG-1.1 Queue Routing and Worker Isolation
=========================================

Author and task owner: Bhargav Sonawane
Prepared: 1 December 2026
Status: locally implemented and tested; publication authorized; integration and deployment pending.

Scope and baseline
------------------

I implemented BG-1.1 only in this work block. I did not implement BG-1.2,
change cron timing/timezones, add Beat, or extend scheduler retry/run accounting.

* Repository: honeybee-digital/HBD_Dashboard_automation.
* Branch: bhargav/BG-1.1-queue-routing.
* Base commit: d396d70e437c032c957a98b054bf4ac9ef847efc.
* Base branch verified from the live remote: lead/phase1-integrated-ingestion-mapping.
* Worktree: C:\Users\offic\OneDrive\Desktop\HBD DASHBOARD\HBD_BG_1_1.
* The pre-existing main checkout modification to backend/routes/zepto_routes.py
  remains outside this worktree and was preserved.
* PR #31 is merged; PRs #32 and #33 remain open/unmerged at the API review
  performed in this chat. This block imports no commits from either pending PR.
* PR #32's bronze installer and DDL tests are absent from the reviewed base and
  were not copied into this change. Tests use isolated synthetic schema fixtures.

Problem and resulting behavior
------------------------------

Previously only tasks.bulk_ingest.* routed to heavy_ingestion, and supported
launchers mixed legacy/default and bulk work in a single worker. The required
news, commerce, Drive and cleanup routes were incomplete. Several live task
names also differed from the package patterns given in the company brief.

I added four workload queues and retained celery as a legacy compatibility
queue. New unmatched work goes to default. Four separately launched workers
reserve capacity by queue; heavy_ingestion is not consumed by the news,
commerce or general workers. This isolates worker execution slots; shared host
CPU, network, broker and database capacity still require deployment verification.

Routing contract
----------------

* tasks.news.* -> fast_news.
* tasks.products_task.* -> quick_commerce.
* tasks.gdrive_task.* -> heavy_ingestion.
* tasks.bulk_ingest.* -> heavy_ingestion.
* tasks.cleanup.* -> default.
* Existing tasks.products.* -> quick_commerce.
* Existing tasks.gdrive.process_csv and other tasks.gdrive.* -> heavy_ingestion.
* Exact exception tasks.gdrive.refresh_stats -> default.
* Existing tasks.auto_clean_pipeline.* -> default.
* Unmatched tasks -> default; an explicitly selected legacy celery queue remains
  declared and consumed. No queue is purged, renamed in the broker or migrated.
* Unrelated pre-existing queues and routers are retained. Required routes take
  precedence. Existing explicit publisher queue overrides retain Celery semantics.

Four queues describe workload categories, with a fifth physical queue (celery)
retained for old messages and producers. The default worker consumes both
names until a separately reviewed retirement of legacy producers/backlog.

Worker profiles
---------------

* hbd-fast_news: fast_news only, gevent concurrency 2.
* hbd-quick_commerce: quick_commerce only, gevent concurrency 2.
* hbd-heavy_ingestion: heavy_ingestion only, gevent concurrency 1.
* hbd-default: default,celery, gevent concurrency 2.

These conservative starting values replace the combined PM2/Supervisor worker's
100 greenlets. They are not production sizing measurements. The Windows script
uses one solo slot per worker when gevent is unavailable. Each worker has a
unique hostname. Supervisor escapes the hostname percent sign as %%h.
Worker log filenames include the PID so independent rotating handlers do not
share a file. Queue-depth monitoring covers all four queues and legacy celery,
plus any explicitly configured additional queues.

Task availability
-----------------

I did not add placeholder production tasks. The exact scheduled task names
crawl_local_news_feeds, crawl_quick_commerce_prices, sync_restaurant_menus and
sync_drive_dumps remain absent. A reserved queue consumer does not establish
those collection implementations or make their future schedules operational.
Existing task imports and scraper implementations were preserved. Actual
registration on deployed workers remains a runtime check.

File inventory
--------------

* backend/celery_queues.py: side-effect-free queue declarations, routing and
  monitored queue names shared by publishers, workers and monitoring.
* backend/celery_app.py: applies routing before task imports; guards gevent
  patching by pool; separates log files; counts all configured queue depths.
* backend/services/ingestion_monitoring.py: reports the expanded queue depths.
* backend/start_worker.ps1: one validated foreground worker profile, with
  matching Python interpreter selection and gevent/solo handling.
* backend/start_all.ps1: launches four profiles plus the existing API and Drive
  scanner, using explicit working directories and hidden background processes.
* backend/docker-compose.yml: four worker services with shared staging/env,
  unique names, restart policy and a ten-minute graceful-stop budget.
* backend/ecosystem.config.js: loadable CommonJS PM2 configuration, four worker
  processes, unique names and a ten-minute shutdown budget.
* supervisord.conf: four worker programs, escaped names and shutdown budgets.
* backend/tests/test_celery_queues.py: queue/launcher/worker isolation coverage.
* backend/tests/test_ingestion.py: expanded monitoring contract assertion.
* backend/tests/test_ingestion_worker.py: real bulk worker tests now apply the
  production queue helper instead of duplicating a bulk-only test route.
* .github/workflows/ingestion-tests.yml: runs the queue checks, installs their
  YAML parser, and includes this branch in the existing push filter.
* docs/BG-1.1-QUEUE-ROUTING-HANDOVER.rst: review package and dated work report.

Verification commands and exact results
--------------------------------------

Commands were executed from the worktree root. The local interpreter was
C:\Users\offic\.codex\tmp\hbd-bg1.1-tests\Scripts\python.exe.
The environment used Python 3.12.10, Celery/Kombu 5.7.0, SQLAlchemy 2.1.9,
Flask 3.1.3 and PyYAML 6.0.4. It did not load a company .env or DSN.
The existing CI targets Python 3.13; remote CI has not run for this work block.

1. python -m unittest discover -s backend/tests -p test_celery_queues.py -v

   Result: 13 passed; 0 skipped; 0 failures/errors.

   Coverage includes all required task families; current names and the stats
   exception; default/legacy routing; custom router/queue preservation; direct
   exchange/routing-key declarations; production configuration wiring;
   unchanged legacy schedules/timezone; explicit gevent pool detection;
   backlog counting; Compose/Supervisor/PM2 profiles; and intercepted Windows
   launcher execution for all profiles in both gevent and solo modes.

   The isolation case runs four actual solo Celery worker controllers with
   memory:// transport and cache+memory:// results. While a synthetic heavy
   task waits on an event, synthetic news, commerce, default and legacy celery
   messages complete. This is serialized async worker execution, not eager
   execution. The controllers run in threads inside the test process; this is
   not a real Redis, gevent-pool or deployed process-manager test.

   PM2 configuration was loaded by Node. PowerShell tests intercept Python and
   Start-Process, so they do not launch live scrapers, API servers or workers.

2. python -m unittest discover -s backend/tests -p 'test_ingestion*.py' -q

   Result: 37 discovered; 35 passed; 2 PostgreSQL-only skips; 0 failures/errors.
   Skips: test_postgresql_duplicate_workers_serialize_checkpoints and
   test_postgresql_readonly_inspection_cli. These both passed in the next run.
   Includes actual bulk task/message round trips against synthetic SQLite.

3. python backend/tests/run_ingestion_postgres.py --postgres-bin 'D:\PostgresSQL\bin'

   Result: 37 passed; 0 skipped; 0 failures/errors. This used an owned temporary
   PostgreSQL database on random loopback port 53137, not a company database.
   The runner confirmed server shutdown and removed the cluster/auth files.
   Includes committed checkpoints, duplicate-worker serialization, failure
   persistence, progress/quarantine APIs and actual bulk worker execution.

4. python -m unittest discover -s backend/tests -p 'test_mapping*.py' -q

   Result: 83 discovered; 78 passed; 5 failed; 0 errors. A clean detached
   worktree of d396d70 produced the same five named failures with the same
   assertions and the same environment. Mapping source/tests are unchanged by
   BG-1.1. These are unresolved baseline failures, not a green regression suite:

   * test_auto_eligibility_preserves_existing_assignments.
   * test_concurrent_auto_map_requests_create_one_source_audit.
   * test_auto_bounded_batches_and_cursor.
   * test_auto_repeated_request_does_not_repeat_history.
   * test_manual_approval_never_overwritten_and_bulk_idempotent.

   I did not repair mapping behavior or import PR #33 changes in this block.
   The existing CI's mapping step may fail on this baseline; no passing CI
   claim is made. PostgreSQL mapping tests were not run for this queue change.

5. Python compilation of the six changed Python files: passed. Exact AST
   comparison of base/current beat_schedule: unchanged. git diff --check:
   passed. Launcher tests validate YAML anchors, matching staging mounts,
   Supervisor interpolation and Node loading. Docker/PM2/Supervisor processes
   were not started; Docker CLI is unavailable on this machine.

The suites overlap in purpose and should not be summed as unique lifetime tests.
Expected authorization/failure-case logs do not change the stated test results.

Focused code review and resolutions
-----------------------------------

I reviewed routing precedence, default migration, task names, worker consumption,
launcher argument handling, log ownership, preserved schedules, and ingestion
checkpoint/transaction regressions. There are no new retry, database-session or
idempotency changes in this block.

* Required patterns missed existing task names: resolved with compatibility
  routes, including an exact lightweight stats exception before broad routing.
* Renaming default could strand old messages: resolved by declaring and
  consuming celery alongside default; no destructive broker migration.
* One worker shared heavy/light capacity: resolved by four independent launcher
  profiles and unique node names, checked across all supported launchers.
* The PM2 file used an ES-module export in a conventional .js ecosystem file:
  resolved with CommonJS export and verified by actual Node loading.
* Solo fallback still attempted unconditional gevent patching based on the word
  celery in argv: resolved by checking the explicitly selected pool; verified
  with isolated guard and mocked launcher tests.
* Multiple workers would rotate the same log: resolved by per-process log files.
* Initial launcher-test fixture failures (numeric concurrency arguments and
  PowerShell fixture scope) were corrected; final queue suite passes.
* Five mapping failures remain outside BG-1.1, reproduced on the unchanged base.

Operator instructions for later approved deployment
--------------------------------------------------

No commands in this section were used to start company services in this block.
Choose one deployment method; do not run multiple copies of all profiles.
Install the application's normal dependencies and approved configuration first.
Web/publishers and workers must receive the same routing update and broker URL.

Start all new consumers, warm-stop old combined workers, and inspect the final
queue subscriptions before claiming isolation. Old workers or CLI commands
without -Q can consume every declared queue and defeat capacity separation.
The existing celery-worker process-manager name now represents the general
profile. Additional deployment-specific queues need their own reviewed consumer.

Windows, one foreground worker per terminal, from backend::

    .\start_worker.ps1 -Queue default
    .\start_worker.ps1 -Queue fast_news
    .\start_worker.ps1 -Queue quick_commerce
    .\start_worker.ps1 -Queue heavy_ingestion

start_worker.ps1 without -Queue starts ONLY the default/legacy profile.
start_all.ps1 starts four hidden worker launchers AND the existing live API and
Drive scanner. It reports launch requests/PIDs, not confirmed service health.
It prefers backend/venv/Scripts/python.exe, otherwise Python from the activated
operator environment. Worker logs are backend/logs/celery/celery_DATE_PID.log.

Compose, from backend, after deployment approval::

    docker compose up -d worker worker_news worker_commerce worker_heavy

All workers inherit the same environment and persistent uploads mount. The
worker service is the general profile; worker_heavy consumes only heavy_ingestion.

PM2, from backend with its configured venv present::

    pm2 start ecosystem.config.js --only celery-worker,celery-news-worker,celery-commerce-worker,celery-heavy-worker

Replace/reload any existing processes using the old arguments. The API and
Drive scanner entries remain available but are not included in this command.

Supervisor: install the reviewed root supervisord.conf in the existing deployment
and use that deployment's approved reread/update procedure for the four celery
programs. Hostname placeholders are written %%h for Supervisor interpolation.
Ten-minute graceful-stop budgets need review against actual workload duration.

Using the approved application's Python environment, from backend::

    python -m celery -A celery_app.celery inspect ping
    python -m celery -A celery_app.celery inspect active_queues
    python -m celery -A celery_app.celery inspect registered

Expected worker subscriptions: hbd-default -> default,celery; hbd-fast_news ->
fast_news; hbd-quick_commerce -> quick_commerce; hbd-heavy_ingestion ->
heavy_ingestion. Confirm actual expanded hostnames and no old combined consumer.
Use the process manager's graceful stop or Celery control shutdown targeted at
an inspected node name. Do not purge queues or hard-kill running batches merely
to switch profiles. Legacy celery backlog may include old heavy jobs; new
lightweight queues have separate consumers while that backlog drains.

Pending runtime/deployment checks
---------------------------------

* Install/review this local diff, resolve the baseline CI disposition, and run
  remote checks after an explicitly authorized code publication.
* Validate Compose with the actual operator environment; actual PM2/Supervisor
  startup and full application imports remain unverified.
* Verify live Redis publishing, queue bindings, active_queues and actual worker
  registration. Source declarations and memory-transport tests are separate
  evidence from production execution.
* Verify gevent behavior with the deployed dependency set and size workers for
  actual host/database limits. Process separation is not host resource isolation.
* Verify approved shared staging, internal bronze schema and application-role
  privileges before any company ingestion smoke test.
* Existing missing news/aggregate-commerce/dining/weekly-Drive tasks remain
  prerequisites. BG-1.2 timing, timezone, Beat and scheduling decisions are deferred.

Tracker update
--------------

I updated Task Tracker!E11:G11, linked the report in J11 and added an evidence
note to E11. Implementation
is Completed under the tracker's local implementation/test definition;
integration/verification explicitly says Local only; integration/runtime pending.
BG-1.2 and the broader scheduler assignment remain unchanged. Connector readback
verified values, existing formatting, formulas and adjacent rows. The browser
helper failed to start. I inspected an exported XLSX preview of the changed
row and its neighbors; no clipping was visible. Native Google rendering remains
unverified, and no formatting or dimensions were changed.

Proposed PR title and description
---------------------------------

Title: feat(BG-1.1): isolate Celery workloads and preserve legacy queue delivery

Description:

I completed the BG-1.1 routing configuration and aligned Compose, PowerShell,
PM2 and Supervisor with four isolated worker profiles. New default work uses
``default``, while the general worker also drains legacy ``celery`` messages.
Compatibility routes cover current scraper/Drive names and keep lightweight
stats refresh on the general queue. Monitoring covers every configured queue.

Validation: 13 queue/launcher/actual-memory-worker checks passed; ingestion had
35 SQLite passes with 2 PostgreSQL-only skips, then all 37 PostgreSQL checks
passed in an owned disposable cluster. Five mapping tests fail identically on
the unchanged base. Compilation/whitespace checks passed. Live Redis, deployed
gevent workers and process-manager startup remain pending. BG-1.2 schedules
and timezone are unchanged. No PR has been created.

Work report - 1 December 2026
-----------------------------

I worked only on BG-1.1 tonight. I created an isolated branch from the current
integration commit and preserved my existing checkout changes. I implemented
the required routes, compatibility for current task names, separate worker
profiles, legacy celery consumption and queue-depth visibility.

I verified all 13 focused queue/launcher checks and used actual synthetic Celery
worker execution to show lightweight work completing while heavy work was busy.
I verified ingestion with 35 SQLite passes and two PostgreSQL-only skips, then
37 passing tests in an owned temporary PostgreSQL cluster. I reproduced five
mapping failures on the unchanged base and recorded them without expanding
this change into mapping work.

I reviewed and corrected launcher/pool/logging issues. I prepared this local
review package and operator instructions. At initial report preparation, I had not staged, committed or pushed this
package. The subsequent instruction authorizes publication of this branch after
final review. Publication evidence is recorded in the project report. No PR,
merge or deployment is included in that authorization. Integration and runtime
acceptance remain pending. I did not begin BG-1.2 or decide scheduler timing.

Google Docs report copy
-----------------------

https://docs.google.com/document/d/1rb6CMAEz7qVU0zoSlztTmLT1jm0uyJTg1_pbV7rV4MI

Saved in HBD Project Docs - Bhargav Sonawane. Content, native headings and
bullets were verified through connector readback. Existing sharing was retained.

Final PR-readiness review - 1 December 2026
-----------------------------------------

The BG-1.1 changes are ready for scoped code review. The final review found no
blocking BG-1.1 correctness issue; it corrected an incidental comment-encoding
change. The 13 focused checks were rerun successfully before publication.
The branch is not represented as merge-ready: five mapping regressions were
reproduced on the unchanged integration base, and deployed operation remains
pending. Mapping tests have not been disabled or weakened.
