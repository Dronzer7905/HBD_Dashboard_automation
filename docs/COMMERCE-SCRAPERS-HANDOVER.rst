Commerce scraper scheduling and admin controls
=============================================

Scope and working copy
----------------------

Work started 6 December 2026, Asia/Kolkata. This implements shared controls
for the eight existing product collectors. News, controversy scoring, dining,
Drive/S3 sync, shared vertical-table writes and product-master integration are
outside this change. There is no automatic source schema installation.

The working copy is C:/Users/offic/.codex/worktrees/hbd-commerce-automation,
branch bhargav/commerce-scraper-automation. The implementation base is
origin/main 55e9d3e.
The unmerged scheduler/runner changes from 0f8e249 are reused as uncommitted
dependencies. See the dated delivery notes below for current commit and PR
state.

Verified source contracts
-------------------------

The user supplied a metadata-only report from testpostgrey as team_dev on
6 December. These are existing public-schema sources, distinct from the
shared silver_clean.retail_quick_commerce_skus vertical:

==========  =====================  ====================
Platform    Source table           Managed identity
==========  =====================  ====================
Amazon      amazon_products        asin
Blinkit     blinkit                product_id
Zepto       zepto                  sku_id
DMart       dmart_products         ASIN
BigBasket   bigbasket              sku_id
Flipkart    flipkart_products_new  product_id
IndiaMART   indiamart_products     asin
JioMart     jiomart_products       sku_id
==========  =====================  ====================

JioMart uses jiomart_products, not the older jio_mart_products shape.
BigBasket's actual source has sku_id/product_name/selling_price rather than
the older ORM's product/sale_price columns. Zepto uses product_description.
Amazon reviews and boughtInLastMonth are text. The schema-only synthetic
fixture is backend/tests/fixtures/commerce_sources.json; it contains no
business rows or credentials.

All eight sources permit SELECT/INSERT/UPDATE in the supplied report; the
reported source sequences permit USAGE and UPDATE. Runtime readiness checks
verify the database name, configured tables, required fields and worker-role
privileges again. Readiness is metadata compatibility, not a live scraping
success certificate. The admin API caches successful metadata checks for
60 seconds and failures for 10 seconds; an isolated child starts fresh.

Most sources lack a unique natural-product-key constraint. Managed writes
take a PostgreSQL transaction advisory lock per source table and look up
identities once per batch. Existing ambiguous identities fail explicitly.
No duplicate records are deleted or silently combined. Other writers, such
as independent manual CSV import jobs, must cooperate with that lock or a
DBA-owned unique constraint to share the replay guarantee. No index or
constraint is added to company tables by the application.

Execution and persistence
-------------------------

The flow is admin/Beat -> stable run reservation -> Celery quick_commerce
queue -> owner/capacity lease -> isolated collector -> source transaction
-> progress/checkpoint -> confirmed process shutdown -> terminal run state.

The collectors reuse the existing extraction engines with explicit reflected
PostgreSQL sinks. They do not call the old MySQL writers, source-schema
installers, product-master sync, central category auto-mapping or brand
creation. Existing category/brand IDs are not invented from external IDs.
Missing incoming optional values preserve existing values. Native source
column types are retained; unsupported barcode/location fields are not
fabricated. Source writes commit in batches of at most 100. PostgreSQL
deadlock/serialization/lock-timeout failures have bounded retries.

BigBasket writes each collected page to PostgreSQL; manual CSV merge is not
required for managed runs. Amazon updates existing ASIN records rather than
only skipping them. Flipkart keeps run-specific seed state outside the
tracked categories.csv and revisits previously completed seeds on a fresh
run. Zepto uses the engine present in this repository, not the missing
zepto_engine import used by the old adapter. JioMart's managed path reuses
API parsing without importing its legacy MySQL database module.

Queued publication and execution are distinct. A lost broker acknowledgement
retains the same run ID; the dispatcher republishes that ID. Duplicate
delivery cannot take a second execution lease. The maximum simultaneous
managed runs defaults to one, independently of Celery's worker concurrency.
The queue wait defaults to 18 hours so a slow predecessor does not expire
every later staggered run. It is bounded by HBD_COMMERCE_QUEUE_SECONDS.

The owner lease lasts 90 seconds and is renewed every five seconds. A child
checks the lease and parent heartbeat before persistence, including a forced
check before commit. A separate watchdog stops an orphan before lease-based
recovery can start a replacement. Lost workers can recover the same run up
to three execution attempts, preserving checkpoints and already saved rows.
HTTP transient failures have bounded retries/backoff; denied access is not
bypassed. Document/API requests are paced with a 2.0-2.5 second interval;
unneeded image/font/media browser requests are blocked.

Stop requests are cooperative first. The worker stops new work and allows
the current transaction/resource cleanup to finish. After the grace period
it terminates its owned process tree. A forced stop preserves prior commits,
not an in-flight uncommitted batch. A zero process exit code without the
child's completion report is a failure. Empty results, partial results,
timeout, interruption and failure remain distinct from completed writes.

Redis progress and PostgreSQL commits are separate systems. A failure between
a source commit and its monitoring update can leave counts incomplete;
there is no cross-system exactly-once claim. Retrying updates existing source
identities. Run history retains at most 100 indexed runs per platform and
run records expire after 30 days. Operator logs rotate at 2 MiB with two
backups; the UI exposes safe phase/reason text, not raw database errors.

Location and resume boundaries
------------------------------

The verified source shapes do not contain delivery-pincode price keys.
Blinkit, Zepto and DMart therefore accept one configured pincode per run.
They store a current source snapshot, not multiple concurrent city prices.
JioMart's existing source request configuration is Mumbai 400001. BigBasket
retains its existing source's location behaviour; a live check must confirm
availability/pricing for the intended collection scope.

Automatic worker-loss recovery reuses the same run and checkpoint directory.
An explicit resume request can reuse matching interrupted/failed scope state
for collectors that expose resume settings. It never uses another query or
location's progress. Some engines replay a category after interruption;
source identity checks prevent creating another managed duplicate.

Redis completion checkpoints are authoritative for managed DMart/Zepto runs.
Attempt-specific cache files cannot mark a failed PostgreSQL write as saved;
an incomplete category is replayed safely instead of skipped because a local
CSV/JSONL completion marker exists.

Admin screen and APIs
---------------------

Open /dashboard/ingest/scraper-schedules. The existing four-placeholder screen
is replaced with eight live source cards. There are no fabricated scheduled
states while the API is offline. Draft settings survive polling and a run-now
action. Each scraper has Run now, Enable/Edit schedule, Pause schedule and
Stop current run. Pause all disables future schedules, not active work.
Progress shows actual reported stages and committed write counts; an unknown
total does not produce a fake percentage. Status is polled every ten seconds.

All controls require a valid JWT, a current user and membership in the
existing SCHEDULER_OPERATOR_IDS allowlist. Mutations require header Bearer
authentication. Empty allowlists deny access. The old HTTP start routes and
four existing product Celery task names now enter the same managed path.
Legacy run polling accepts the managed 32-character run ID.

API paths, under /api::

    GET  /commerce/scrapers
    PUT  /commerce/scrapers/<platform>/schedule
    POST /commerce/scrapers/<platform>/run
    POST /commerce/scrapers/<platform>/stop
    POST /commerce/scrapers/pause-all

Schedule JSON uses enabled (boolean), time (HH:MM, IST), days (Monday=0
through Sunday=6) and arguments (platform-specific allowlisted settings).
Manual run JSON is {"arguments": {...}}. No client can select a task name,
table, script, process ID or filesystem path. Unknown arguments are rejected.
Overlapping enabled start times on the same weekdays are rejected.

Default daily start times are Amazon 02:00, Blinkit 02:30, Zepto 03:00,
DMart 03:30, BigBasket 04:00, Flipkart 04:30, IndiaMART 05:00 and JioMart
05:30, all IST. Every schedule defaults to disabled. Long runs wait behind
the capacity limit; staggered start times alone do not guarantee no overlap.
A due minute is published once per schedule occurrence; there is no surprise
catch-up of schedules missed while the dispatcher was down.

Deployment preparation and live verification
-------------------------------------------

backend/.env.example documents the source mappings and settings without
credentials. Set the approved PostgreSQL connection locally, database
testpostgrey, SCHEDULER_OPERATOR_IDS and the explicit source mapping JSON.
Keep HBD_COMMERCE_ENABLED=false while preparing the deployment. Background
workers and the API must use the same Redis broker, which must persist data
and must not evict scheduler/control keys. Compose now uses a Redis data
volume, AOF every-second persistence and noeviction. Do not start this Compose
stack against an existing deployment without normal deployment review.

Use exactly one process-manager family: Supervisor, Compose, PM2, or the
PowerShell launcher. Run one leased Beat process, a default worker for the
control tick and a quick_commerce worker for collection. The shared commerce
checkpoint volume must survive worker replacement. No process-manager command
is executed automatically by this code change. Beat's control tick is every
20 seconds; it does no collection when execution is disabled.

The backend container build installs Chromium and its OS dependencies. Native
hosts need the environment's Playwright Chromium installation before live
browser collection. Use separate Redis databases per deployment/environment.

For a controlled live check, confirm one pincode and representative source
query/category with the operator; configure a small page/category limit.
After enabling execution, run one source at a time, verify actual saved rows,
repeat for update/replay behaviour, verify one scheduled occurrence and stop
behaviour, and inspect the terminal reason and counts. Then pause all schedules,
stop any active run, and return execution to disabled for handover. Those live
checks have not been represented by the synthetic test results.

Verification commands
---------------------

Run with an isolated Python interpreter containing the CI test packages::

    python -m unittest discover -s backend/tests -p 'test_commerce*.py' -v
    python -m unittest discover -s backend/tests -p 'test_celery*.py' -v
    python -m unittest discover -s backend/tests -p 'test_ingestion*.py' -q
    python backend/tests/run_ingestion_postgres.py --postgres-bin <owned PostgreSQL binaries> --test-pattern 'test_commerce*.py'
    cd frontend
    npm test
    npm run build

The PostgreSQL runner initializes a new disposable loopback cluster, creates
synthetic tables, verifies ownership before use and stops/removes only that
owned cluster. It never uses company credentials or the pgAdmin connection.
Local verification includes the actual memory-transport Celery worker,
owned child-process shutdown, API authorization, failed publication recovery,
IST calendar conversion, concurrent source upserts and batch rollback.

No company database writes, migrations, external scraping runs, remote
deployment, commits or PRs are implied by these offline/local checks.

Status update — 12 December 2026
--------------------------------

The feature worktree remains based on 55e9d3e. The remote Staging branch is
present at 60adbaf and descends from that base. This update does not claim a
live scrape or database write. The local ignored backend/.env has the database
name and local secrets, but DB_HOST, DB_USER and DB_PASSWORD are empty and the
operator allowlist is empty. The API/worker/database integration therefore
still requires local connection setup before an operator can test a run.

The recorded 47 commerce, 23 Celery, 46 ingestion PostgreSQL, 30 mapping
PostgreSQL, 84 SQLite mapping and 15 frontend test passes are the 6 December
local results. The browser preview used synthetic API responses. They do not
prove real marketplace access, live Redis/worker readiness or successful writes
to testpostgrey. All schedules remain configured disabled by default.

Code publication — 12 December 2026
----------------------------------

Implementation commit: 6083841 (feat: add managed commerce scraper operations).
Staging synchronization merge: 517c888 (merge: sync commerce feature with Staging).
Pull request #51 is open from bhargav/commerce-scraper-automation into Staging:
https://github.com/honeybee-digital/HBD_Dashboard_automation/pull/51

The feature branch is pushed. This publication does not change the live
verification status above; testpostgrey writes and live source collection are
still pending local database connection setup. Do not enable schedules before
that bounded live verification is completed.
