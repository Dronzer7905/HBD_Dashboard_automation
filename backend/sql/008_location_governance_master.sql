-- Location Governance, Zero-Duplicate All-India Master & NA Audit Schema (testpostgrey ONLY)
CREATE SCHEMA IF NOT EXISTS ref_cha;
CREATE SCHEMA IF NOT EXISTS gold_mart;

CREATE TABLE IF NOT EXISTS ref_cha.locations (
    id BIGINT PRIMARY KEY,
    parent_id BIGINT,
    location_type VARCHAR(30) NOT NULL,
    name TEXT NOT NULL,
    short_name TEXT,
    slug TEXT,
    postal_code VARCHAR(20),
    latitude NUMERIC(10, 7),
    longitude NUMERIC(10, 7),
    status VARCHAR(30)
);
CREATE INDEX IF NOT EXISTS idx_refcha_loc_type_parent
    ON ref_cha.locations (location_type, parent_id);
CREATE INDEX IF NOT EXISTS idx_refcha_loc_name_l
    ON ref_cha.locations (LOWER(name));

CREATE TABLE IF NOT EXISTS ref_cha.location_migration_map (
    id BIGINT PRIMARY KEY,
    source_table VARCHAR(60) NOT NULL,
    source_id BIGINT NOT NULL,
    location_id BIGINT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_refcha_locmig_src
    ON ref_cha.location_migration_map (source_table, source_id);

CREATE TABLE IF NOT EXISTS ref_cha.india_state_aliases (
    alias_key VARCHAR(120) PRIMARY KEY,
    canonical_state VARCHAR(120) NOT NULL,
    state_code VARCHAR(10),
    cha_state_id INT,
    is_ut BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS ref_cha.india_city_aliases (
    alias_id BIGSERIAL PRIMARY KEY,
    cha_state_id INT NOT NULL,
    alias_city_key VARCHAR(200) NOT NULL,
    canonical_city_name VARCHAR(200) NOT NULL,
    cha_city_id BIGINT,
    source_reason VARCHAR(60) NOT NULL DEFAULT 'CANONICAL',
    UNIQUE (cha_state_id, alias_city_key)
);
CREATE INDEX IF NOT EXISTS idx_refcha_city_alias_key
    ON ref_cha.india_city_aliases (alias_city_key);

CREATE TABLE IF NOT EXISTS ref_cha.india_post_pincodes (
    id BIGSERIAL PRIMARY KEY,
    pincode CHAR(6) NOT NULL,
    office_name VARCHAR(255) NOT NULL,
    area_clean VARCHAR(255) NOT NULL,
    branch_type VARCHAR(40),
    delivery_status VARCHAR(40),
    taluk VARCHAR(150),
    district VARCHAR(150) NOT NULL,
    state_name VARCHAR(120) NOT NULL,
    cha_state_id INT,
    cha_city_id BIGINT,
    latitude NUMERIC(10, 7),
    longitude NUMERIC(10, 7),
    source_name VARCHAR(60) NOT NULL DEFAULT 'indiapins_2026_02',
    UNIQUE (pincode, office_name, district, state_name)
);
CREATE INDEX IF NOT EXISTS idx_refcha_ipp_pin
    ON ref_cha.india_post_pincodes (pincode);
CREATE INDEX IF NOT EXISTS idx_refcha_ipp_state_dist
    ON ref_cha.india_post_pincodes (cha_state_id, LOWER(district));
CREATE INDEX IF NOT EXISTS idx_refcha_ipp_area
    ON ref_cha.india_post_pincodes (LOWER(area_clean));

CREATE TABLE IF NOT EXISTS ref_cha.location_master_canonical (
    canonical_loc_id BIGSERIAL PRIMARY KEY,
    country_id INT NOT NULL DEFAULT 101,
    country_name VARCHAR(60) NOT NULL DEFAULT 'India',
    cha_state_id INT,
    state_name VARCHAR(120) NOT NULL,
    state_code VARCHAR(10),
    cha_city_id BIGINT,
    city_name VARCHAR(200) NOT NULL,
    district_name VARCHAR(200),
    cha_area_id BIGINT,
    cha_location_id BIGINT,
    area_name VARCHAR(255) NOT NULL,
    verified_pincode CHAR(6),
    latitude NUMERIC(10, 7),
    longitude NUMERIC(10, 7),
    source_provenance VARCHAR(80) NOT NULL,
    is_cha_backed BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (state_name, city_name, area_name)
);
CREATE INDEX IF NOT EXISTS idx_refcha_lmc_lookup
    ON ref_cha.location_master_canonical (LOWER(state_name), LOWER(city_name), LOWER(area_name));
CREATE INDEX IF NOT EXISTS idx_refcha_lmc_cha_ids
    ON ref_cha.location_master_canonical (cha_state_id, cha_city_id, cha_area_id);
CREATE INDEX IF NOT EXISTS idx_refcha_lmc_pin
    ON ref_cha.location_master_canonical (verified_pincode);

CREATE TABLE IF NOT EXISTS gold_mart.location_audit_issues (
    issue_id BIGSERIAL PRIMARY KEY,
    external_source_row_id BIGINT,
    source_db VARCHAR(40) NOT NULL,
    source_table VARCHAR(80) NOT NULL,
    raw_area TEXT,
    raw_city TEXT,
    raw_state TEXT,
    raw_pincode VARCHAR(30),
    sample_listing_name TEXT,
    record_count INT NOT NULL DEFAULT 1,
    mismatch_type VARCHAR(60) NOT NULL,
    flagged_reason TEXT,
    suggested_state VARCHAR(120),
    suggested_city VARCHAR(200),
    suggested_area VARCHAR(255),
    suggested_pincode VARCHAR(20),
    suggested_cha_state_id INT,
    suggested_cha_city_id BIGINT,
    suggested_cha_area_id BIGINT,
    verification_status VARCHAR(60),
    verification_reference TEXT,
    verification_notes TEXT,
    pincode_review VARCHAR(60),
    reviewer_note TEXT,
    resolution_status VARCHAR(40) NOT NULL DEFAULT 'PENDING_REVIEW' CHECK (
        resolution_status IN (
            'PENDING_REVIEW',
            'AUTO_APPLIED_SAFE',
            'APPROVED_FIX',
            'REQUIRES_ADDRESS_EVIDENCE',
            'VALID_VERIFIED',
            'IGNORED'
        )
    ),
    resolved_by VARCHAR(120),
    resolved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_gm_lai_status_type
    ON gold_mart.location_audit_issues (resolution_status, mismatch_type);
CREATE INDEX IF NOT EXISTS idx_gm_lai_source
    ON gold_mart.location_audit_issues (source_db, source_table);
CREATE INDEX IF NOT EXISTS idx_gm_lai_raw_geo
    ON gold_mart.location_audit_issues (LOWER(COALESCE(raw_city, '')), LOWER(COALESCE(raw_state, '')));

CREATE TABLE IF NOT EXISTS gold_mart.na_audit_snapshots (
    snapshot_id BIGSERIAL PRIMARY KEY,
    scanned_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    scope VARCHAR(40) NOT NULL,
    total_na_hits INT NOT NULL DEFAULT 0,
    details_json JSONB NOT NULL DEFAULT '{}'::jsonb
);
