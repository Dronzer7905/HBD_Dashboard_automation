-- Phase: Live CityHangAround Preflight State, Async Sync Jobs & Target Reconciliation Archives
-- Safe & idempotent on testpostgrey.

CREATE SCHEMA IF NOT EXISTS gold_mart;

CREATE TABLE IF NOT EXISTS gold_mart.sync_target_state (
    target_signature VARCHAR(32) PRIMARY KEY,
    target_label VARCHAR(255) NOT NULL,
    env_tier VARCHAR(32) NOT NULL DEFAULT 'LIVE',
    host VARCHAR(255),
    port INT,
    db_name VARCHAR(128),
    last_preflight_at TIMESTAMPTZ,
    preflight_passed BOOLEAN NOT NULL DEFAULT FALSE,
    repair_required BOOLEAN NOT NULL DEFAULT TRUE,
    preflight_report_json JSONB,
    last_repaired_at TIMESTAMPTZ,
    last_reconciled_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS gold_mart.sync_jobs (
    job_id VARCHAR(64) PRIMARY KEY,
    job_type VARCHAR(40) NOT NULL CHECK (
        job_type IN (
            'REPAIR_CHA_PREREQS',
            'LISTINGS',
            'CATALOG_PRODUCTS',
            'AFFILIATE_PRODUCTS'
        )
    ),
    target_signature VARCHAR(32) NOT NULL,
    target_label VARCHAR(255),
    status VARCHAR(32) NOT NULL DEFAULT 'QUEUED' CHECK (
        status IN (
            'QUEUED',
            'RUNNING',
            'STOPPING',
            'STOPPED',
            'COMPLETED',
            'COMPLETED_WITH_ERRORS',
            'FAILED'
        )
    ),
    requested_limit INT NOT NULL DEFAULT 0,
    chunk_size INT NOT NULL DEFAULT 100,
    total_candidates INT NOT NULL DEFAULT 0,
    processed INT NOT NULL DEFAULT 0,
    synced INT NOT NULL DEFAULT 0,
    failed INT NOT NULL DEFAULT 0,
    skipped INT NOT NULL DEFAULT 0,
    catalog_promoted INT NOT NULL DEFAULT 0,
    progress_pct NUMERIC(5, 2) NOT NULL DEFAULT 0,
    current_phase VARCHAR(255),
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
    last_message TEXT,
    error_summary JSONB,
    metrics_json JSONB,
    started_by VARCHAR(150),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_gm_sync_jobs_status_created
    ON gold_mart.sync_jobs (status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_gm_sync_jobs_target
    ON gold_mart.sync_jobs (target_signature, created_at DESC);

CREATE TABLE IF NOT EXISTS gold_mart.synced_pages_archive (
    archive_id BIGSERIAL PRIMARY KEY,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    archived_from_target VARCHAR(32),
    archive_reason VARCHAR(80),
    sync_id BIGINT,
    source_id BIGINT,
    cha_page_id BIGINT,
    title VARCHAR(255),
    item_slug VARCHAR(255),
    category_id INT,
    city_id INT,
    area_id INT,
    user_id BIGINT
);

CREATE TABLE IF NOT EXISTS gold_mart.synced_catalog_items_archive (
    archive_id BIGSERIAL PRIMARY KEY,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    archived_from_target VARCHAR(32),
    archive_reason VARCHAR(80),
    sync_id BIGINT,
    source_product_id BIGINT,
    cha_catalog_item_id BIGINT,
    type VARCHAR(50),
    name_key VARCHAR(255),
    slug VARCHAR(280),
    category_id BIGINT,
    subcategory_id BIGINT
);

CREATE TABLE IF NOT EXISTS gold_mart.synced_affiliate_products_archive (
    archive_id BIGSERIAL PRIMARY KEY,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    archived_from_target VARCHAR(32),
    archive_reason VARCHAR(80),
    sync_id BIGINT,
    offer_id BIGINT,
    master_id BIGINT,
    source VARCHAR(50),
    source_product_id VARCHAR(100),
    cha_affiliate_id BIGINT,
    cha_catalog_item_id BIGINT,
    product_category_id BIGINT,
    stage VARCHAR(30)
);
