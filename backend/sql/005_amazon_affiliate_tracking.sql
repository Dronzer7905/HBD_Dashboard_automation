
-- Amazon Affiliate Link Conversion and Tracking

ALTER TABLE public.amazon_products
    ADD COLUMN IF NOT EXISTS affiliate_status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    ADD COLUMN IF NOT EXISTS affiliate_tag VARCHAR(64),
    ADD COLUMN IF NOT EXISTS affiliate_url TEXT,
    ADD COLUMN IF NOT EXISTS affiliate_updated_at TIMESTAMPTZ;

ALTER TABLE public.product_master_offer
    ADD COLUMN IF NOT EXISTS affiliate_status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    ADD COLUMN IF NOT EXISTS affiliate_tag VARCHAR(64),
    ADD COLUMN IF NOT EXISTS affiliate_url TEXT,
    ADD COLUMN IF NOT EXISTS affiliate_updated_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_amazon_products_affiliate_pending
    ON public.amazon_products (affiliate_status)
    WHERE affiliate_status = 'PENDING';

CREATE INDEX IF NOT EXISTS idx_product_master_offer_affiliate_pending
    ON public.product_master_offer (affiliate_status)
    WHERE affiliate_status = 'PENDING';
