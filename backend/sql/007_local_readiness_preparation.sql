-- Local Product & Listing Preparation Schema (testpostgrey ONLY - ZERO CityHangaround writes)
CREATE SCHEMA IF NOT EXISTS gold_mart;

DROP VIEW IF EXISTS gold_mart.listing_master_clean;
DROP VIEW IF EXISTS gold_mart.listing_master_missing_contacts;

CREATE TABLE IF NOT EXISTS gold_mart.listing_master (
    master_listing_id BIGSERIAL PRIMARY KEY,
    dedup_key TEXT NOT NULL UNIQUE,
    business_name TEXT NOT NULL,
    cleaned_phone VARCHAR(30),
    secondary_phone VARCHAR(30),
    email VARCHAR(255),
    website_url TEXT,
    cleaned_address TEXT,
    pincode VARCHAR(20),
    area VARCHAR(255),
    city VARCHAR(255),
    state VARCHAR(255),
    cha_country_id INT NOT NULL DEFAULT 101,
    cha_city_id BIGINT,
    cha_state_id BIGINT,
    cha_area_id BIGINT,
    cha_location_id BIGINT,
    location_status VARCHAR(40) NOT NULL DEFAULT 'LOC_INCOMPLETE' CHECK (
        location_status IN (
            'LOC_VERIFIED_COMPLETE',
            'LOC_MISSING_AREA',
            'LOC_CONFLICT_BLOCKED',
            'LOC_INCOMPLETE'
        )
    ),
    pin_status VARCHAR(30) NOT NULL DEFAULT 'PIN_MISSING' CHECK (
        pin_status IN (
            'PIN_VERIFIED',
            'PIN_UNVERIFIED',
            'PIN_MISSING',
            'PIN_CONFLICT_BLOCKED'
        )
    ),
    location_conflict_reason TEXT,
    latitude NUMERIC(10, 7),
    longitude NUMERIC(10, 7),
    has_valid_geo BOOLEAN NOT NULL DEFAULT FALSE,
    raw_category TEXT,
    cleaned_category TEXT,
    cha_category_id BIGINT,
    cha_category_name VARCHAR(255),
    business_domain VARCHAR(60),
    is_retail BOOLEAN NOT NULL DEFAULT FALSE,
    source_pools VARCHAR(40) NOT NULL,
    primary_source_table VARCHAR(30) NOT NULL,
    primary_source_id BIGINT NOT NULL,
    merged_row_count INT NOT NULL DEFAULT 1,
    contact_segment VARCHAR(40) NOT NULL CHECK (
        contact_segment IN (
            'CLEAN_FULL_CONTACT',
            'PHONE_ONLY_MISSING_ADDR',
            'ADDR_ONLY_MISSING_PHONE',
            'MISSING_BOTH'
        )
    ),
    category_status VARCHAR(40) NOT NULL CHECK (
        category_status IN (
            'CHA_MAPPED',
            'UNMAPPED_VALID_CAT',
            'MISSING_OR_NOISE'
        )
    ),
    readiness_status VARCHAR(40) NOT NULL CHECK (
        readiness_status IN (
            'SYNC_READY_FULL',
            'ENRICH_CONTACTS_NEEDED',
            'ENRICH_LOCATION_NEEDED',
            'MAP_CATEGORY_NEEDED',
            'NEEDS_BOTH',
            'NOISE_SKIP'
        )
    ),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE gold_mart.listing_master
    ADD COLUMN IF NOT EXISTS cha_country_id INT NOT NULL DEFAULT 101,
    ADD COLUMN IF NOT EXISTS cha_area_id BIGINT,
    ADD COLUMN IF NOT EXISTS cha_location_id BIGINT,
    ADD COLUMN IF NOT EXISTS location_status VARCHAR(40) NOT NULL DEFAULT 'LOC_INCOMPLETE',
    ADD COLUMN IF NOT EXISTS pin_status VARCHAR(30) NOT NULL DEFAULT 'PIN_MISSING',
    ADD COLUMN IF NOT EXISTS location_conflict_reason TEXT;

ALTER TABLE gold_mart.listing_master DROP CONSTRAINT IF EXISTS listing_master_readiness_status_check;
ALTER TABLE gold_mart.listing_master ADD CONSTRAINT listing_master_readiness_status_check CHECK (
    readiness_status IN (
        'SYNC_READY_FULL',
        'ENRICH_CONTACTS_NEEDED',
        'ENRICH_LOCATION_NEEDED',
        'MAP_CATEGORY_NEEDED',
        'NEEDS_BOTH',
        'NOISE_SKIP'
    )
);

CREATE INDEX IF NOT EXISTS idx_gm_lm_segments
    ON gold_mart.listing_master (contact_segment, category_status, readiness_status);
CREATE INDEX IF NOT EXISTS idx_gm_lm_loc_status
    ON gold_mart.listing_master (location_status, pin_status, readiness_status);
CREATE INDEX IF NOT EXISTS idx_gm_lm_cha_area
    ON gold_mart.listing_master (cha_area_id, cha_location_id);
CREATE INDEX IF NOT EXISTS idx_gm_lm_readiness_id
    ON gold_mart.listing_master (readiness_status, master_listing_id);
CREATE INDEX IF NOT EXISTS idx_gm_lm_city
    ON gold_mart.listing_master (LOWER(city));
CREATE INDEX IF NOT EXISTS idx_gm_lm_cha_cat
    ON gold_mart.listing_master (cha_category_id);

CREATE OR REPLACE VIEW gold_mart.listing_master_clean AS
SELECT *
FROM gold_mart.listing_master
WHERE contact_segment = 'CLEAN_FULL_CONTACT';

CREATE OR REPLACE VIEW gold_mart.listing_master_missing_contacts AS
SELECT *
FROM gold_mart.listing_master
WHERE contact_segment <> 'CLEAN_FULL_CONTACT';

CREATE TABLE IF NOT EXISTS gold_mart.product_master_prep (
    product_id BIGINT PRIMARY KEY,
    marketplace_name VARCHAR(80) NOT NULL,
    asin VARCHAR(100),
    product_name TEXT NOT NULL,
    brand VARCHAR(255),
    price NUMERIC(12, 2),
    img_url TEXT,
    product_category_id INT,
    pcm_category_path TEXT,
    cha_product_category_id BIGINT,
    cha_product_category_name VARCHAR(255),
    affiliate_status VARCHAR(30) NOT NULL DEFAULT 'PENDING',
    quality_segment VARCHAR(40) NOT NULL CHECK (
        quality_segment IN (
            'CLEAN_COMPLETE',
            'MISSING_IMAGE_ONLY',
            'MISSING_OR_ZERO_PRICE',
            'MISSING_MULTIPLE'
        )
    ),
    category_status VARCHAR(40) NOT NULL CHECK (
        category_status IN (
            'CHA_MAPPED',
            'PCM_ONLY',
            'UNMAPPED'
        )
    ),
    readiness_status VARCHAR(40) NOT NULL CHECK (
        readiness_status IN (
            'SYNC_READY_FULL',
            'READY_NO_IMAGE',
            'MAP_CATEGORY_NEEDED',
            'FIX_PRICE_OR_DATA'
        )
    ),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_gm_pmp_market_ready
    ON gold_mart.product_master_prep (marketplace_name, readiness_status, product_id);
CREATE INDEX IF NOT EXISTS idx_gm_pmp_qual_cat
    ON gold_mart.product_master_prep (quality_segment, category_status);
CREATE INDEX IF NOT EXISTS idx_gm_pmp_aff
    ON gold_mart.product_master_prep (affiliate_status);

CREATE TABLE IF NOT EXISTS gold_mart.readiness_matrix_snapshot (
    snapshot_id SERIAL PRIMARY KEY,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    local_only BOOLEAN NOT NULL DEFAULT TRUE,
    payload JSONB NOT NULL
);
