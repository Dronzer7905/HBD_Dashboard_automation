Pipeline monitoring and guided ingestion handover
=================================================

Updated 27 November 2026, Asia/Calcutta. Scope: BG-1.13 and BG-1.8 through BG-1.10.

Delivery status
---------------

I implemented the ingestion APIs and verified them using synthetic integration
tests. My team lead confirmed that company database access was revoked after a
network change. My earlier connection attempt was rejected by Cloudflare before
PostgreSQL authentication. I have not changed company schemas, records, grants,
scrapers or deployments. The team confirmed that the previous BG-1.11 ZIP was
installed; I have not independently reverified its live operation.

My primary integration branch remains lead/phase1-nav-reorganization. The original
ingestion implementation was merged through PR 31. This review follow-up builds
on the latest lead branch (f503767 when verified on 27 November) and contains only
the DBA installation script, scheduler setup example, related tests and handover.
I preserved the existing API behavior, mapping configuration and frontend files.

I completed the two operational requests from the 26 November review and
reverified the changes on 27 November. I am delivering this follow-up from
HBD_BG_1_13 on bhargav/BG-1.13-guided-ingestion through a separate non-draft PR.
Company installation, live schema verification and deployment remain pending.

API contract
------------

All endpoints require the existing JWT. Mutations require header Bearer auth.
Upload and batch reads/writes require an existing public.users ID. Users can only
start/read their own uploads and batches; another owner's IDs return 404.
Scheduler mutations additionally require SCHEDULER_OPERATOR_IDS membership
(comma-separated existing user IDs; empty by default). No new public auth bypass.

POST /api/ingest/upload
~~~~~~~~~~~~~~~~~~~~~~

multipart/form-data, exactly one ``file`` field. UTF-8 CSV (optional BOM), TSV,
or XLSX; default file limit 100 MiB, workbook expanded size limit 512 MiB.
XLS must be converted to XLSX. Preview reads the first sheet or first five
nonblank data rows lazily and retains strings, phone leading zeroes and headers.
Headers must be unique, nonblank, at most 255 characters, and at most 200 columns.
Malformed row widths can be previewed and are quarantined by the worker.

HTTP 201 example::

    {
      "status":"success", "file_id":"<32 lower-case hex characters>",
      "filename":"stores.csv", "headers":["Store","Phone"],
      "sample_rows":[["Fresh Mart","001234"]],
      "size_bytes":42, "supported_target_fields":["business_name","phone"]
    }

supported_target_fields contains the complete allowlist in actual responses.
Only opaque server IDs leave the API. File paths are never accepted or returned.
The server manifest records the owner, extension, headers and SHA-256. File IDs,
resolved paths and ownership are checked; the worker verifies the hash before
ingesting. Failed upload parsing removes its staged file and manifest.

POST /api/ingest/start-batch
~~~~~~~~~~~~~~~~~~~~~~~~~~

JSON object, maximum 16 KiB::

    {"file_id":"<upload ID>", "category_type":"Retail",
     "column_mapping":{"Store":"business_name","Phone":"phone"}}

Mapping direction is uploaded header -> standard field; an empty target skips
a header. A business_name mapping is required, unknown headers/targets and
duplicate targets are rejected. Optional targets: phone, email, address, city,
state, country, pincode, category, latitude, longitude. Archetypes: dining, retail,
services, healthcare, tourism, itineraries, hotels and play-areas (case-insensitive).

HTTP 202: ``{"status":"started","batch_id":"<ID>","task_id":"<UUID>"}``.
The tracker is committed before publishing tasks.bulk_ingest.stream_chunked_ingest
to heavy_ingestion. Publication failure is an explicit 503/broker_unavailable
and persisted QUEUE_FAILED, never successful ingestion. Retry the canonical
request with the SAME file_id and mapping: one unique tracker is retained,
completed/processing batches are returned, queued/failed batches can be
republished safely. Changed settings for the same upload return 409.

Repeated QUEUED requests may deliver the same batch more than once. Database row
locks, (batch_id,row_number) uniqueness and atomic chunk checkpoints prevent
duplicate committed records. There is no automatic outbox dispatcher: if the web
process dies after committing the tracker but before publishing, repeat the
canonical request. Progress may remain queued until that retry.

The worker first streams a counting pass, then imports chunks of up to 2,500
nonblank logical rows. Counter changes, accepted rows, quarantine rows and the
checkpoint commit together. Committed chunks survive failure; retry reopens the
unchanged file and skips the committed prefix. Blank-name, invalid/nonfinite/
out-of-range coordinates, incomplete coordinate pairs, long/NUL fields and
wrong-width rows are quarantined with a reason. Zero coordinates are valid.
Unreadable CSV structure or file/DB failure fails the batch. This task stages
bronze records; it does not run unverified silver/gold cleaning or category sync.

POST /api/ingest/start
~~~~~~~~~~~~~~~~~~~~~

Compatibility route for the current Anusha branch: multipart ``file``,
``archetype`` (or category_type), and JSON-string ``column_mapping``. It uses
the same validation and worker. Canonical upload + start-batch is preferred for
retry idempotency: repeating multipart start creates a new upload identity.

GET /api/ingest/batch-progress/<batch_id>
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Returns batch_id, task_id, status, total_rows, processed_rows, valid_count,
quarantine_count, progress_pct, error_message and timestamps. The initial total
is null until counting finishes. Counters come from committed database state,
not web-process memory or a short-lived Celery result. Lowercase statuses:
queued, queue_failed, processing, failed, completed. Completed empty files report
100%; unfinished/failed batches never report 100%. ``imported`` (= valid_count),
``total`` and ``percent`` aliases support the current wizard.

GET /api/ingest/quarantine-records/<batch_id>
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Owner-scoped rows with row_number, raw_data and error_reason. Query parameters:
limit (default 50, maximum 200), after_row (default 0). Returns records and
next_after_row, null at the end. No offset scan or unbounded response.

GET /api/pipeline-status
~~~~~~~~~~~~~~~~~~~~~~~

Returns raw_ingest, tier1_clean, geo_mapped, catalog_mapped and live_ready,
plus stages [{key,count,available,error,source}], updated_at and health metrics:
database pool size/checked-out/overflow, Redis queue depths, responding workers.
total_staged_businesses is the existing frontend's raw-ingest alias.

Each stage uses an exact count and an independent read-only PostgreSQL transaction
with a configurable statement timeout. Missing/slow sources return null with an
explicit reason. The endpoint remains HTTP 200/degraded when individual sources
are unavailable, preserving usable counts. It never substitutes demo values or
zero for unavailable metrics. Stage counts are independent observations, not
mutually exclusive buckets or a guaranteed common transaction snapshot.

Default sources: bronze_staging.raw_businesses and silver_clean.tier1_master_clean.
Geo, catalog and live-ready defaults are UNCONFIGURED until their real readiness
definitions are verified. Coordinates alone are not proof of location mapping;
category text alone is not proof of catalog attachment. Configure all sources
after the team lead identifies the appropriate tables or views.

PIPELINE_STAGE_SOURCES is a server-controlled JSON object, for example::

    {"raw_ingest":{"schema":"bronze_staging","table":"raw_businesses"},
     "tier1_clean":{"schema":"silver_clean","table":"tier1_master_clean"},
     "geo_mapped":{"schema":"silver_clean","table":"<verified geo view>"},
     "catalog_mapped":{"schema":"silver_clean","table":"<verified catalog view>"},
     "live_ready":{"schema":"gold_mart","table":"<verified ready view>"}}

Replace placeholders with verified SQL identifiers. A source optionally supports
``column`` with either ``equals`` (bound scalar) or ``not_null:true``. Complex
joins/cohort unions belong in DBA-owned views. Client SQL is not accepted. Raw
defaults only count raw_businesses, not all older Drive/source tables; a verified
union view is required if the dashboard's staged cohort includes those records.

GET /api/schedulers/status
~~~~~~~~~~~~~~~~~~~~~~~~~

Returns schedulers keyed by aliases, task_name, registered, enabled, healthy,
status, configured schedule and last manual-trigger task/result metadata. Also
reports Redis queue depths, responding worker names/count, timezone and Beat
health ``unknown``: schedule configuration is not a Beat heartbeat. No assertion
that Beat is running is made. Expired/missing task results are UNKNOWN_OR_QUEUED.
Celery result TTL remains the existing 1,200 seconds; the last-trigger pointer
lasts 24 hours. Beat-triggered historical runs are not captured by that pointer.

POST /api/schedulers/trigger/<task_name>
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Also accepts /api/schedulers/<task_name>/trigger. Empty body or
``{"kwargs":{...}}`` (maximum 16 KiB). Known aliases and exact allowlisted task
names only; no arbitrary Celery task execution. HTTP 202 means queued, not
completed. Explicit 503 for broker/configuration/unregistered tasks. A failure
to save monitoring AFTER confirmed publishing returns queued with
monitoring_available=false, avoiding a misleading failure and duplicate trigger.

Implemented scraper aliases: amazon, dmart, indiamart, blinkit. Amazon and
IndiaMART accept search_term and pages (1..20); DMart accepts search_term, mode,
pincodes and max_categories (1..100); Blinkit accepts pincode, mode,
max_categories and resume. Client-supplied scraper task IDs are rejected.
Existing refresh/cleaner Beat entry names are also allowlisted.

Planned frontend aliases news, quick-commerce, zomato and gdrive are visible,
but their BG-1.3..1.7 task implementations are absent in the current repository.
They remain not_implemented/503 until the real workers are supplied; this PR
does not fabricate them or dispatch unknown tasks. Existing scraper functions
may swallow their own internal exceptions: Celery SUCCESS only proves that the
worker function returned, not that a desired number of scraper rows was saved.

Frontend integration notes
--------------------------

Anusha's rondaanusha1-art-feature branch and the lead integration branch were inspected. Its wizard's
multipart start URL, mapping direction, archetype field and progress aliases are
supported; the requested two-step upload/start-batch flow is also available.
Scheduler trigger URL aliases are supported. XLS is deliberately unsupported;
the current wizard's 1 GB client limit must match the server's configured limit.

The lead branch's PipelineStatus.jsx and ScraperScheduler.jsx shells call bare
fetch without the shared Axios Bearer interceptor. Use the existing authenticated api.get('/pipeline-status') or send
the Bearer token explicitly. No auth bypass was introduced to compensate for it.
CommandCenter is currently a static shell. Scheduler pause/resume/log-history
buttons are outside these requested endpoints and still require their later
backend/UI work. No frontend files or other contributor branches were changed.

Deployment prerequisites and configuration
-----------------------------------------

I verified the bronze contract below locally; I still need to compare it with
company metadata once access returns. I provide the DBA-run installer at
backend/sql/bg113/001_create_bronze_staging.sql. I have not added an application
startup create_all hook or automatic migration. Core metadata remains independent
of Flask db.metadata. Start-batch checks tables, types, NOT NULLs, text widths,
unique keys and batch FKs before publishing; a missing/incompatible contract
returns 503/schema_not_ready. I leave company installation and schema reconciliation
with the DBA. The installer does not automatically alter existing relations.

* bronze_staging.raw_ingest_batches: batch_id varchar(32) PK; file_id varchar(32)
  NOT NULL UNIQUE; owner_id varchar(64), category_type varchar(40), column_mapping
  JSON, status varchar(20), task_id varchar(36), created_at/updated_at timestamptz,
  all NOT NULL; total_rows BIGINT nullable; processed_rows/valid_count/
  quarantine_count BIGINT NOT NULL; error_message TEXT nullable. Counters are
  nonnegative, processed_rows=valid_count+quarantine_count, total_rows (if known)
  cannot be below processed_rows. I initialize counters in the application; the
  supplied DDL also defaults all three counters to zero.
* bronze_staging.raw_businesses: generated BIGINT id PK; batch_id varchar(32)
  NOT NULL FK batches.batch_id; row_number BIGINT NOT NULL; raw_data JSON NOT NULL;
  category_type varchar(40), business_name varchar(255), both NOT NULL;
  phone/email/address/city/state/country/pincode/category TEXT nullable;
  latitude/longitude double precision nullable. UNIQUE(batch_id,row_number).
* bronze_staging.quarantine_records: generated BIGINT id PK; batch_id varchar(32)
  NOT NULL FK batches.batch_id; row_number BIGINT NOT NULL; raw_data JSON NOT NULL;
  error_reason TEXT NOT NULL. UNIQUE(batch_id,row_number).

My runtime declarations are in services/ingestion_store.py. I use the actual
DBA SQL to create the owned PostgreSQL test fixtures. Required runtime privileges are schema USAGE, SELECT
on users and the bronze tables, INSERT/UPDATE on batches, INSERT on raw/quarantine,
and sequence USAGE for generated child IDs, plus SELECT on configured metric views.

DBA installation and verification
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

I prepared one transactional script for the bronze_staging schema and all three
tables. It includes 11 named PK/UNIQUE/FK/counter constraints, six supporting
PK/UNIQUE indexes, BIGINT identity IDs for child records and zero counter defaults.
I retain JSON (rather than JSONB) to match the runtime declarations. The script
does not grant privileges, create roles, modify public/silver/gold tables or
delete/rewrite existing rows.

After access is restored and the DBA confirms the approved non-production target,
I use these session settings in the same fresh SQL connection as the installer::

    SELECT set_config('bg113.environment', 'staging', false);
    SELECT set_config('bg113.target_database', 'testpostgrey', false);
    SELECT set_config('bg113.confirm_write', 'I_CONFIRM_NON_PRODUCTION', false);

For a local database, I set environment to local and target_database to that
exact local database name. Missing confirmation, production environment values
or a database-name mismatch cause the script to fail before any schema creation.

In pgAdmin/DBeaver, I run the complete contents of
backend/sql/bg113/001_create_bronze_staging.sql after the three settings above.
In psql, starting from the repository root with approved libpq authentication,
the equivalent workflow is::

    \set ON_ERROR_STOP on
    SELECT set_config('bg113.environment', 'staging', false);
    SELECT set_config('bg113.target_database', 'testpostgrey', false);
    SELECT set_config('bg113.confirm_write', 'I_CONFIRM_NON_PRODUCTION', false);
    \i backend/sql/bg113/001_create_bronze_staging.sql

I expect the verification result followed by a successful COMMIT. On any error,
I execute ROLLBACK and inspect the mismatch before retrying the complete script.
I do not continue individual installation statements after an error. Compatible
reruns preserve rows, identity sequences and checkpoints. The installer requires
the supplied column types/order/nullability, named constraints, identity generation
and defaults; differing existing layouts require DBA review. It also rejects
unexpected constraints, unique indexes, custom triggers or row-security policies.
Verification runs before commit, so a mismatch rolls back newly created objects
as well. I have tested these paths only in owned disposable PostgreSQL databases.

Read-only CLI once approved libpq PG*/PGSERVICE auth is available::

    python backend/scripts/inspect_ingestion_schema.py --expected-database testpostgrey

The CLI loads no app/.env, requires the exact expected database, sets read-only
defaults and short timeouts on every connection, and reads metadata only. A
compatible result is NOT proof of live API, role privileges, feature flags or
frontend deployment. Recheck BG-1.11 separately with its existing operator CLI.

Configuration (same values on API and worker):

* INGESTION_UPLOAD_DIR: shared persistent staging directory. Compose uses the
  existing uploads volume at /app/tmp/uploads/staging for both containers. Default
  without configuration is OS temp/hbd-ingestion/staging, appropriate for local
  development. Other deployments must configure persistent shared storage.
* INGESTION_MAX_UPLOAD_BYTES: 104857600 default. Align the reverse proxy/client
  request limits. These limits apply to the new upload routes only.
* INGESTION_CHUNK_SIZE: 2500 maximum/default; INGESTION_CHUNK_COOLDOWN: 0.25 seconds.
* SCHEDULER_OPERATOR_IDS: comma-separated approved existing users.id values.
  I document setup in backend/.env.example and the section below; empty denies
  scheduler triggers in every environment.
* PIPELINE_STAGE_SOURCES: JSON above; PIPELINE_QUERY_TIMEOUT_MS: 2000 default,
  constrained to 100..10000 ms in the monitoring query.
* CELERY_BROKER_URL / CELERY_RESULT_BACKEND: existing Redis configuration.

Scheduler operator setup for local development/staging
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

I merge the relevant entries from backend/.env.example into my existing
backend/.env. The example supplements the database/JWT/Celery settings; it is
not a complete credential file. I keep the real .env and credentials out of Git.

I identify the numeric users.id for my approved local/staging login account and
place it in SCHEDULER_OPERATOR_IDS. These are user IDs, not emails, JWT strings,
database role names or Celery task IDs. For example, only after confirming that
users 1 and 2 are approved existing accounts, I configure::

    SCHEDULER_OPERATOR_IDS=1,2

I restart the API after changing backend/.env so Config reloads the value, then
send scheduler POST requests with the Bearer JWT for one of those accounts.
I check GET /api/schedulers/status for a registered task before triggering it.
The configured account must still exist in public.users.

I retain the same explicit allowlist in local development and staging; I have
not added a non-production authorization bypass. An empty/mismatched allowlist
returns 403/forbidden. Missing/invalid Bearer auth (including cookie-only POSTs)
returns 401. An allowlisted account calling a planned but unimplemented task can
receive 503/task_unavailable; that is a separate worker availability issue.

Bulk routing is registered in celery_app.py. Existing launchers now consume
celery,heavy_ingestion; existing schedules remain intact. Separate heavy-only
workers can be deployed for capacity isolation (BG-1.1 infrastructure work).
Staged files/manifests are retained for retries; this PR supplies no automatic
retention/deletion job. The operator must define retention/disk quotas before
large-scale usage. Do not delete files for queued/processing/retryable batches.

Verification
------------

Commands, run from repository root using the existing virtualenv interpreter::

    python -m unittest discover -s backend/tests -p 'test_mapping*.py' -q
    python -m unittest discover -s backend/tests -p 'test_ingestion*.py' -q
    python backend/tests/run_mapping_postgres.py --postgres-bin <existing PG bin>
    python backend/tests/run_ingestion_postgres.py --postgres-bin <existing PG bin>

The runners create owned temporary clusters on random loopback ports and remove
them/auth files after shutdown. No .env, company DSN, company data or existing
PostgreSQL service is used. Linux non-root and Windows are supported. SQLite
tests forbid Python socket connections. Actual Celery worker tests use the
memory transport, serialization and a solo worker (not eager execution); no
Redis service or external scraper is contacted. CI runs these same four suites
with synthetic data and no company secrets.

On 25 November I verified mapping with 79 SQLite + 27 PostgreSQL tests, and
ingestion with 35 SQLite passes + 37 PostgreSQL passes. The two PostgreSQL-only
cases skipped in SQLite passed in PostgreSQL: 178 passing executions overall.

For the 26 November operational review, I added actual-SQL tests for installation,
safe reruns, preserved records/checkpoints/sequences, write guards, rollback after
schema mismatches, missing/weakened constraints, unexpected uniqueness and actual
counter/FK/replay enforcement. The existing PostgreSQL ingestion and real Celery
worker tests now use the supplied DBA script rather than ORM-created bronze tables.
I also verify that an empty scheduler allowlist denies access and explicitly
configuring an approved account enables its trigger request.

My 27 November revalidation results:

* SQLite/API/worker suite: 36 passed; 10 PostgreSQL-only cases skipped.
* Owned PostgreSQL/API/worker/DDL suite: 46 passed; zero skips.
* Total: 82 passing executions, zero failures/errors. All 10 SQLite skips are
  exercised successfully by the PostgreSQL suite.
* Python compilation and tracked/new-file whitespace checks passed.

I tested the actual script with PostgreSQL 18.7 on Windows in a temporary owned
cluster; its server and temporary authentication files were removed afterward.
The follow-up PR records the remote CI result for its published commit.

I have not reverified company schemas or run external scrapers/live Redis for
this review. Full legacy app startup and browser integration remain unverified;
the AST tests execute the real app auth hook/blueprint registrations. Expected
negative-case logs contain sanitized rollback/task errors.
