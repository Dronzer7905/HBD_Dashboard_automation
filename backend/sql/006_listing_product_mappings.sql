-- Track L (GH #49): Listing-level product & product-category mappings
CREATE TABLE IF NOT EXISTS category_mapping.listing_product_mappings (
    id BIGSERIAL PRIMARY KEY,
    listing_id BIGINT NOT NULL,
    product_category_id INT REFERENCES public.product_category_master(id) ON DELETE RESTRICT,
    product_id BIGINT,
    granularity VARCHAR(30) NOT NULL CHECK (granularity IN ('PRODUCT_CATEGORY', 'PRODUCT')),
    match_source VARCHAR(40) NOT NULL DEFAULT 'MANUAL_OVERRIDE',
    confidence_score NUMERIC(5, 4) NOT NULL DEFAULT 1.0000,
    status VARCHAR(30) NOT NULL DEFAULT 'APPROVED' CHECK (status IN ('APPROVED', 'REJECTED', 'PENDING')),
    notes TEXT,
    approved_by_user_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_lpm_target CHECK (
        (granularity = 'PRODUCT_CATEGORY' AND product_category_id IS NOT NULL)
        OR (granularity = 'PRODUCT' AND product_id IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_lpm_listing_status
    ON category_mapping.listing_product_mappings (listing_id, status);

CREATE UNIQUE INDEX IF NOT EXISTS uq_lpm_listing_cat
    ON category_mapping.listing_product_mappings (listing_id, product_category_id)
    WHERE granularity = 'PRODUCT_CATEGORY';

CREATE UNIQUE INDEX IF NOT EXISTS uq_lpm_listing_prod
    ON category_mapping.listing_product_mappings (listing_id, product_id)
    WHERE granularity = 'PRODUCT';
