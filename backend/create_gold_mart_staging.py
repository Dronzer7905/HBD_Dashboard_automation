import psycopg2

import os
DST_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DST_URL.startswith("postgresql+psycopg2://"):
    DST_URL = DST_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

def create_staging_schema():
    print("[1/3] Connecting to testpostgrey...")
    conn = psycopg2.connect(DST_URL)
    conn.autocommit = True
    cur = conn.cursor()

    print("[2/3] Creating gold_mart schema...")
    cur.execute("CREATE SCHEMA IF NOT EXISTS gold_mart;")

    print("[3/3] Creating gold_mart staging tables...")
    
    # 1. staged_pages
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_mart.staged_pages (
            staged_id BIGSERIAL PRIMARY KEY,
            source_id TEXT,
            db_primary_id TEXT,
            title VARCHAR(255) NOT NULL,
            subtitle VARCHAR(255),
            item_slug VARCHAR(255) NOT NULL,
            page_type VARCHAR(50) DEFAULT 'business',
            category_id INT,
            category_name TEXT,
            country_id INT DEFAULT 1,
            state_id INT,
            city_id INT,
            area_id INT,
            address TEXT,
            postal_code VARCHAR(20),
            phone_number VARCHAR(100),
            email VARCHAR(255),
            website VARCHAR(255),
            lat VARCHAR(50),
            lng VARCHAR(50),
            item_status INT DEFAULT 1,
            validation_status VARCHAR(50) DEFAULT 'PENDING',
            validation_notes TEXT,
            sync_status VARCHAR(50) DEFAULT 'PENDING',
            staged_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            synced_at TIMESTAMP WITH TIME ZONE
        );
        CREATE INDEX IF NOT EXISTS idx_staged_pages_src_id ON gold_mart.staged_pages(source_id);
        CREATE INDEX IF NOT EXISTS idx_staged_pages_slug ON gold_mart.staged_pages(item_slug);
        CREATE INDEX IF NOT EXISTS idx_staged_pages_val_status ON gold_mart.staged_pages(validation_status);
        CREATE INDEX IF NOT EXISTS idx_staged_pages_sync_status ON gold_mart.staged_pages(sync_status);
    """)

    # 2. staged_products (with all 24 NOT NULL columns)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_mart.staged_products (
            staged_id BIGSERIAL PRIMARY KEY,
            source_product_id TEXT,
            source_platform VARCHAR(50),
            staged_page_id BIGINT,
            cha_page_id BIGINT,
            category_id INT NOT NULL,
            type VARCHAR(50) DEFAULT 'product',
            title VARCHAR(255) NOT NULL,
            slug VARCHAR(255) NOT NULL,
            thumbnail_image TEXT,
            mrp NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
            price NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
            offer_price NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
            discount_percent NUMERIC(5, 2) DEFAULT 0.00,
            city_id INT,
            area_id INT,
            status VARCHAR(50) DEFAULT 'Active',
            price_type VARCHAR(50) DEFAULT 'fixed',
            availability VARCHAR(50) DEFAULT 'available',
            completion_score INT DEFAULT 80,
            is_featured SMALLINT DEFAULT 0,
            is_recommended SMALLINT DEFAULT 0,
            display_order INT DEFAULT 0,
            validation_status VARCHAR(50) DEFAULT 'PENDING',
            validation_notes TEXT,
            sync_status VARCHAR(50) DEFAULT 'PENDING',
            staged_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            synced_at TIMESTAMP WITH TIME ZONE
        );
        CREATE INDEX IF NOT EXISTS idx_staged_prod_page_id ON gold_mart.staged_products(cha_page_id);
        CREATE INDEX IF NOT EXISTS idx_staged_prod_slug ON gold_mart.staged_products(slug);
        CREATE INDEX IF NOT EXISTS idx_staged_prod_val_status ON gold_mart.staged_products(validation_status);
        CREATE INDEX IF NOT EXISTS idx_staged_prod_sync_status ON gold_mart.staged_products(sync_status);
    """)

    # 3. sync_ledger
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_mart.sync_ledger (
            batch_id BIGSERIAL PRIMARY KEY,
            batch_name VARCHAR(100),
            target_table VARCHAR(100),
            total_staged INT DEFAULT 0,
            total_valid INT DEFAULT 0,
            total_synced INT DEFAULT 0,
            total_failed INT DEFAULT 0,
            last_synced_source_id TEXT,
            status VARCHAR(50) DEFAULT 'STARTED',
            started_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            finished_at TIMESTAMP WITH TIME ZONE,
            summary_json JSONB
        );
    """)

    # 4. sync_error_log (Dead-Letter Queue)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_mart.sync_error_log (
            error_id BIGSERIAL PRIMARY KEY,
            batch_id BIGINT,
            target_table VARCHAR(100),
            source_id TEXT,
            error_code VARCHAR(100),
            error_message TEXT,
            record_payload JSONB,
            occurred_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            resolved BOOLEAN DEFAULT FALSE,
            resolved_at TIMESTAMP WITH TIME ZONE
        );
        CREATE INDEX IF NOT EXISTS idx_err_log_tbl_id ON gold_mart.sync_error_log(target_table, source_id);
    """)

    # 5. staged_catalog_items (for CityHangaround public.catalog_items)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_mart.staged_catalog_items (
            staged_id BIGSERIAL PRIMARY KEY,
            source_product_id BIGINT NOT NULL,
            source_platform VARCHAR(50),
            vertical_name VARCHAR(80),
            type VARCHAR(20) NOT NULL DEFAULT 'Product',
            name VARCHAR(255) NOT NULL,
            slug VARCHAR(280) NOT NULL UNIQUE,
            name_key VARCHAR(255) NOT NULL,
            category_id BIGINT NOT NULL,
            subcategory_id BIGINT,
            brand VARCHAR(150),
            short_description VARCHAR(500),
            description TEXT,
            thumbnail_image TEXT,
            gallery JSONB,
            min_price NUMERIC(12, 2),
            max_price NUMERIC(12, 2),
            mrp NUMERIC(12, 2),
            status VARCHAR(20) NOT NULL DEFAULT 'Active',
            detail_checksum VARCHAR(64),
            validation_status VARCHAR(50) DEFAULT 'PENDING',
            validation_notes TEXT,
            sync_status VARCHAR(50) DEFAULT 'PENDING',
            staged_at TIMESTAMPTZ DEFAULT NOW(),
            synced_at TIMESTAMPTZ,
            CONSTRAINT uq_staged_ci_type_name_key UNIQUE (type, name_key)
        );
        CREATE INDEX IF NOT EXISTS idx_staged_ci_cat ON gold_mart.staged_catalog_items(category_id);
        CREATE INDEX IF NOT EXISTS idx_staged_ci_sync ON gold_mart.staged_catalog_items(sync_status);
        CREATE INDEX IF NOT EXISTS idx_staged_ci_val ON gold_mart.staged_catalog_items(validation_status);
    """)

    # 6. synced_catalog_items (tracks live CityHangaround catalog_items.id)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_mart.synced_catalog_items (
            sync_id BIGSERIAL PRIMARY KEY,
            staged_id BIGINT,
            source_product_id BIGINT,
            cha_catalog_item_id BIGINT UNIQUE,
            type VARCHAR(20) NOT NULL DEFAULT 'Product',
            name_key VARCHAR(255) NOT NULL,
            slug VARCHAR(280) NOT NULL,
            category_id BIGINT,
            subcategory_id BIGINT,
            detail_checksum VARCHAR(64),
            status VARCHAR(20) DEFAULT 'Active',
            last_synced_at TIMESTAMPTZ DEFAULT NOW(),
            CONSTRAINT uq_synced_ci_type_name_key UNIQUE (type, name_key)
        );
    """)

    print("SUCCESS: gold_mart staging tables, ledger, and dead-letter queue created!")
    conn.close()

if __name__ == "__main__":
    create_staging_schema()
