# Live CityHangAround Deployment & Sync Runbook

Follow these steps when deploying the HBD Dashboard (`dashboard.cityhangaround.com`) to sync against **Main Live CityHangAround**.

---

## 1. Server Environment Variables (Panel / Docker / `.env`)

Set these environment variables on the deployed Dashboard container / server (OS env vars take precedence over `backend/.env`):

```env
# Main Live CityHangAround PostgreSQL (target DB)
CHA_URL=postgresql://<USER>:<URL_ENCODED_PASSWORD>@<LIVE_CHA_HOST>:<PORT>/<LIVE_CHA_DB>
CHA_ENV_LABEL=LIVE

# Prepared Dashboard PostgreSQL (testpostgrey)
DATABASE_URL=postgresql+psycopg2://team_dev:<URL_ENCODED_PASSWORD>@<DASH_HOST>:<PORT>/testpostgrey
DASH_URL=postgresql://team_dev:<URL_ENCODED_PASSWORD>@<DASH_HOST>:<PORT>/testpostgrey

# Production security: require logged-in JWT + APPROVE_SYNC_BATCH on POST sync routes
SYNC_ALLOW_LOCAL_BYPASS=false
JWT_SECRET_KEY=<YOUR_EXISTING_JWT_SECRET>

# Background workers (Supervisord runs celery-worker + beat + gunicorn + nginx)
CELERY_BROKER_URL=redis://127.0.0.1:6379/0
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/0
REDIS_URL=redis://127.0.0.1:6379/2
```

> **Note:** If the password contains `@`, URL-encode it as `%40` (our `services/db_dsn.py` also auto-normalizes raw `@`, but `%40` is cleanest).

---

## 2. Database Migration & Service Restart (SSH / Panel)

After pulling and rebuilding/redeploying the container:

1. Verify Supervisord services inside the container (`flask-api`, `celery-worker`, `nginx`):
   ```bash
   supervisorctl status
   ```
2. Apply the new sync jobs & target-state schema idempotently on `testpostgrey`:
   ```bash
   cd /app/backend
   psql "$DASH_URL" -f sql/009_sync_jobs_and_target_state.sql
   ```
3. Confirm `CHA_URL` points to Main Live CHA (never `127.0.0.1:15433` staging):
   ```bash
   python -c "from services.db_dsn import get_cha_url, describe_target; print(describe_target(get_cha_url()))"
   ```

---

## 3. Mandatory Pre-Sync Two-Step Gate on Live CHA

Even if `0` affiliate products exist on Live CHA or Live CHA still lacks earlier staging location fixes:

1. Open **`/dashboard/admin/sync-control`** (sign in first so JWT is active).
2. Confirm the top banner displays **`TARGET: LIVE (<LIVE_CHA_HOST>:.../...)`** and **`CHA ONLINE`**.
3. Click **`1. Check Target CHA (Preflight)`** (or run over SSH):
   ```bash
   cd /app/backend
   python -c "import json; from services.cha_live_preflight_service import run_cha_preflight; print(json.dumps(run_cha_preflight(), indent=2))"
   ```
4. If Preflight shows missing `location_migration_map` rows, missing `page_category_product_category` bridges, `0` live affiliate products, or staging tracking drift:
   - Click **`2. Repair Locations, Bridges & Reconcile`** and type **`APPROVE_SYNC_BATCH`** (or via SSH):
   ```bash
   cd /app/backend
   python -c "import json; from services.cha_live_preflight_service import repair_and_reconcile_live_cha; print(json.dumps(repair_and_reconcile_live_cha(apply=True), default=str, indent=2))"
   ```
   - This safely:
     - Backfills missing `cities`/`areas` into Live CHA `public.locations` + `public.location_migration_map`
     - Inserts verified `(page_category_id, product_category_id)` bridges into Live CHA `public.page_category_product_category`
     - Archives staging-only tracking IDs in `testpostgrey` so Live CHA `affiliate_products = 0` & `catalog_items` are never skipped
     - Refreshes `ref_cha` mirrors and unlocks the 3 click-to-sync lanes.

---

## 4. Canary Batch -> Verify -> Full Transfer

Run one small canary batch per lane from **Sync Control Center** (each executes asynchronously in `gold_mart.sync_jobs` with a live progress bar and Stop button):

1. **Listings (`public.pages`)**: Select **`200 (Canary)`** → `Sync Listings` → verify on live website under `cityhangaround@gmail.com` (`user_id = 1`), zero `NA`, clean `item_slug`, complete `state/city/area/location`.
2. **Catalog Products (`public.catalog_items`)**: Select **`500 (Canary)`** → `Sync Catalog` → verify website **"Already on CityHangAround" Suggested Search** strictly matches the business category.
3. **Affiliate Products (`public.affiliate_products`)**: Click **`Dry-Run`** first, then select **`50 (Canary)`** → `Sync Affiliates` → verifies `tracking_id = gadgetrevi0cc-21` and automatic creation of any missing parent `public.catalog_items` rows on Live CHA.
4. Once canary rows look clean on the live website, scale batch sizes up (`10,000` / `50,000` / `All Ready`) directly from the UI.
