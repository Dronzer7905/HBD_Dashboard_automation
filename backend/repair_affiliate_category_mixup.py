"""Fix flawed category crosswalk rows and repair corrupted affiliate_products mappings.

Root cause fixed:
- affiliate_cha_sync.py previously joined synced_catalog_items on source_product_id = master_id,
  colliding product_master_prep.product_id with product_identity_master.master_id and overwriting
  product categories (e.g., Shoes -> Jewellery, Electronics -> Watches, Pets -> Shoes).
- This script fixes the confirmed flawed crosswalk rules and repairs every mismatched
  affiliate_products & synced_affiliate_products row across cityhangaround and testpostgrey.
"""

from __future__ import annotations

import argparse
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import psycopg2
from psycopg2.extras import RealDictCursor

from services.affiliate_cha_sync import compute_affiliate_checksum

CHA_URL = (
    os.getenv("CHA_URL")
    or "postgresql://postgres:Vhk6mbGZnXA7sczJOlFINsUqU6ura5gV50U1kjgtS5VoeSOxw2iRhmXQM23IHVD4@127.0.0.1:15433/cityhangaround?sslmode=disable"
)
DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DASH_URL.startswith("postgresql+psycopg2://"):
    DASH_URL = DASH_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

# (pcm_id, cha_product_category_id, cha_product_category_name)
CROSSWALK_FIXES: List[Tuple[int, int, str]] = [
    # Jewellery wrongly mapped to Arts Crafts and Sewing (23877)
    (3531, 23898, "Jewellery"),
    (3540, 23898, "Jewellery"),
    (3541, 23898, "Jewellery"),
    (3542, 23898, "Jewellery"),
    (3543, 23898, "Jewellery"),
    (3544, 23898, "Jewellery"),
    (3548, 23898, "Jewellery"),
    (3549, 23898, "Jewellery"),
    (3550, 23898, "Jewellery"),
    # Garment / Clothing wrongly mapped to Electronics / Office Supplies
    (1594, 23887, "Clothing and Accessories"),
    (2571, 23887, "Clothing and Accessories"),
    # Drinks & Snacks wrongly mapped to Fresh Produce (24418)
    (1803, 24386, "Beverages"),
    (1807, 24386, "Beverages"),
    (1834, 24424, "Snack Foods"),
    (1836, 24424, "Snack Foods"),
    (2231, 24424, "Snack Foods"),
    (2233, 24424, "Snack Foods"),
    # Multi-target split fixes
    (4249, 47701, "Gloves"),
    (1571, 27238, "Small Kitchen Appliances"),
    (2581, 27238, "Small Kitchen Appliances"),
    (1578, 23876, "Appliances"),
    (2579, 23876, "Appliances"),
    (2575, 27916, "Trimmers and Groomers"),
    (4513, 27916, "Trimmers and Groomers"),
    (2562, 23896, "Home and Kitchen"),
    (2890, 24509, "Bath"),
]

# Generic uncategorizable labels that must never map to specific categories
CROSSWALK_DELETE_PCM_IDS = [1459, 3970, 5155]


import unicodedata


def _name_key(val: Any) -> str:
    norm = unicodedata.normalize("NFKC", str(val or "")).lower()
    cleaned = re.sub(r"[^\w\s]+", " ", norm).replace("_", " ")
    return re.sub(r"\s+", " ", cleaned).strip()[:200] or "product"


def _slugify(val: Any, suffix_id: Any) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", str(val or "").lower()).strip("-")
    base = cleaned[:180] if cleaned else "product"
    return f"{base}-{suffix_id}"


def _ensure_matching_catalog_item(
    cha_cur,
    dash_cur,
    title: str,
    master_id: Optional[int],
    cat_id: int,
    brand: Optional[str],
    image_url: Optional[str],
    price: Optional[float],
    mrp: Optional[float],
    used_slugs: set,
) -> Tuple[int, bool]:
    nk = _name_key(title)
    cha_cur.execute(
        "SELECT id, category_id FROM public.catalog_items WHERE type = 'Product' AND name_key = %s LIMIT 1",
        (nk,),
    )
    found = cha_cur.fetchone()
    if found:
        cid = int(found["id"])
        if found["category_id"] != cat_id:
            cha_cur.execute(
                "UPDATE public.catalog_items SET category_id = %s, updated_at = NOW() WHERE id = %s",
                (cat_id, cid),
            )
        return cid, False

    slug = _slugify(title, master_id or "aff")
    idx = 2
    while slug in used_slugs:
        slug = f"{_slugify(title, master_id or 'aff')[:240]}-{idx}"
        idx += 1
    used_slugs.add(slug)

    cha_cur.execute(
        """
        INSERT INTO public.catalog_items (
            type, name, slug, name_key, category_id, subcategory_id,
            brand, thumbnail_image, source_product_id, listings_count,
            min_price, max_price, mrp, status, created_at, updated_at
        )
        VALUES ('Product', %s, %s, %s, %s, NULL, %s, %s, %s, 0, %s, %s, %s, 'Active', NOW(), NOW())
        RETURNING id
        """,
        (title[:255], slug, nk, cat_id, brand, image_url, master_id, price, price, mrp),
    )
    cid = int(cha_cur.fetchone()["id"])
    dash_cur.execute(
        """
        INSERT INTO gold_mart.synced_catalog_items (
            source_product_id, cha_catalog_item_id, type, name_key, slug,
            category_id, subcategory_id, status, last_synced_at
        )
        VALUES (%s, %s, 'Product', %s, %s, %s, NULL, 'Active', NOW())
        ON CONFLICT (type, name_key) DO UPDATE SET
            cha_catalog_item_id = EXCLUDED.cha_catalog_item_id,
            category_id = EXCLUDED.category_id,
            last_synced_at = NOW()
        """,
        (master_id, cid, nk, slug, cat_id),
    )
    return cid, True


def run_repair(apply: bool = False) -> Dict[str, Any]:
    cha = psycopg2.connect(CHA_URL, connect_timeout=10)
    dash = psycopg2.connect(DASH_URL, connect_timeout=10)
    cha.autocommit = False
    dash.autocommit = False

    try:
        with dash.cursor(cursor_factory=RealDictCursor) as dcur, cha.cursor(cursor_factory=RealDictCursor) as ccur:
            # 1. Crosswalk fixes
            cw_updated = 0
            for pcm_id, cha_cat_id, cha_cat_name in CROSSWALK_FIXES:
                dcur.execute(
                    """
                    SELECT cha_product_category_id FROM ref_cha.product_category_crosswalk WHERE pcm_id = %s
                    """,
                    (pcm_id,),
                )
                row = dcur.fetchone()
                if row and row["cha_product_category_id"] != cha_cat_id:
                    cw_updated += 1
                    if apply:
                        dcur.execute(
                            """
                            UPDATE ref_cha.product_category_crosswalk
                            SET cha_product_category_id = %s,
                                cha_product_category_name = %s
                            WHERE pcm_id = %s
                            """,
                            (cha_cat_id, cha_cat_name, pcm_id),
                        )

            dcur.execute(
                "SELECT COUNT(*) AS cnt FROM ref_cha.product_category_crosswalk WHERE pcm_id = ANY(%s)",
                (CROSSWALK_DELETE_PCM_IDS,),
            )
            cw_deleted = int(dcur.fetchone()["cnt"])
            if apply and cw_deleted > 0:
                dcur.execute(
                    "DELETE FROM ref_cha.product_category_crosswalk WHERE pcm_id = ANY(%s)",
                    (CROSSWALK_DELETE_PCM_IDS,),
                )

            # 2. Load true category mapping for all synced Amazon affiliate rows
            dcur.execute(
                """
                SELECT sap.sync_id, sap.offer_id, sap.master_id, sap.source_product_id,
                       sap.cha_affiliate_id, sap.cha_catalog_item_id,
                       sap.product_category_id AS sap_cat_id, sap.category_name AS sap_cat_name,
                       COALESCE(NULLIF(TRIM(pmo.title), ''), NULLIF(TRIM(pim.product_name), '')) AS true_title,
                       pmo.brand, pmo.image_url, pmo.price, pmo.list_price,
                       pcc.cha_product_category_id AS true_cat_id,
                       COALESCE(ppc.name, pcc.cha_product_category_name) AS true_cat_name
                FROM gold_mart.synced_affiliate_products sap
                JOIN public.product_identity_master pim ON pim.master_id = sap.master_id
                LEFT JOIN public.product_master_offer pmo ON pmo.offer_id = sap.offer_id
                LEFT JOIN ref_cha.product_category_crosswalk pcc ON pcc.pcm_id = pim.product_category_id
                LEFT JOIN ref_cha.page_product_categories ppc ON ppc.id = pcc.cha_product_category_id
                WHERE LOWER(sap.source) = 'amazon'
                ORDER BY sap.sync_id
                """
            )
            sap_rows = [dict(r) for r in dcur.fetchall()]
            sap_by_aff_id = {int(r["cha_affiliate_id"]): r for r in sap_rows if r.get("cha_affiliate_id")}
            sap_by_src_pid = {str(r["source_product_id"]): r for r in sap_rows if r.get("source_product_id")}

            ccur.execute(
                """
                SELECT ap.id, ap.catalog_product_id, ap.source, ap.source_product_id,
                       ap.product_name, ap.product_category_id, ap.category_name,
                       ap.affiliate_url, ap.status, ap.offer_price, ap.mrp,
                       ci.name AS ci_name, ci.name_key AS ci_name_key, ci.category_id AS ci_cat_id
                FROM public.affiliate_products ap
                LEFT JOIN public.catalog_items ci ON ci.id = ap.catalog_product_id
                WHERE LOWER(ap.source) = 'amazon'
                ORDER BY ap.id
                """
            )
            cha_ap_rows = [dict(r) for r in ccur.fetchall()]

            used_slugs: set = set()
            if apply:
                ccur.execute("SELECT setval('public.catalog_items_id_seq', COALESCE((SELECT MAX(id) FROM public.catalog_items), 0) + 1, false)")
                ccur.execute("SELECT slug FROM public.catalog_items WHERE slug IS NOT NULL")
                used_slugs = {r["slug"] for r in ccur.fetchall()}

            repaired_ap = 0
            promoted_ci = 0
            cat_changed = 0
            ci_changed = 0
            skipped_no_true_cat = 0

            for ap in cha_ap_rows:
                sap = sap_by_aff_id.get(int(ap["id"])) or sap_by_src_pid.get(str(ap["source_product_id"]))
                if not sap:
                    continue
                true_cat_id = sap.get("true_cat_id")
                true_cat_name = sap.get("true_cat_name")
                if not true_cat_id or not true_cat_name:
                    skipped_no_true_cat += 1
                    continue

                true_title = (ap.get("product_name") or sap.get("true_title") or "").strip()
                expected_nk = _name_key(true_title)
                current_ci_nk = _name_key(ap.get("ci_name") or "")
                needs_ci_fix = (ap.get("catalog_product_id") is None) or (expected_nk != current_ci_nk) or (ap.get("ci_cat_id") != true_cat_id)
                needs_cat_fix = (ap.get("product_category_id") != true_cat_id) or (ap.get("category_name") != true_cat_name)

                if not needs_ci_fix and not needs_cat_fix:
                    continue

                repaired_ap += 1
                if needs_cat_fix:
                    cat_changed += 1
                if needs_ci_fix:
                    ci_changed += 1

                if apply:
                    new_ci_id = ap["catalog_product_id"]
                    if needs_ci_fix:
                        new_ci_id, was_created = _ensure_matching_catalog_item(
                            ccur,
                            dcur,
                            true_title,
                            sap.get("master_id"),
                            int(true_cat_id),
                            sap.get("brand"),
                            sap.get("image_url"),
                            float(sap["price"]) if sap.get("price") is not None else None,
                            float(sap["list_price"]) if sap.get("list_price") is not None else None,
                            used_slugs,
                        )
                        if was_created:
                            promoted_ci += 1

                    ccur.execute(
                        """
                        UPDATE public.affiliate_products
                        SET catalog_product_id = %s,
                            product_category_id = %s,
                            category_name = %s,
                            updated_at = NOW()
                        WHERE id = %s
                        """,
                        (int(new_ci_id), int(true_cat_id), true_cat_name, int(ap["id"])),
                    )

                    new_cs = compute_affiliate_checksum({
                        "affiliate_url": ap.get("affiliate_url"),
                        "status": ap.get("status") or "Active",
                        "offer_price": ap.get("offer_price"),
                        "mrp": ap.get("mrp"),
                        "product_category_id": int(true_cat_id),
                    })
                    dcur.execute(
                        """
                        UPDATE gold_mart.synced_affiliate_products
                        SET cha_catalog_item_id = %s,
                            product_category_id = %s,
                            category_name = %s,
                            detail_checksum = %s,
                            updated_at = NOW()
                        WHERE sync_id = %s
                        """,
                        (int(new_ci_id), int(true_cat_id), true_cat_name, new_cs, int(sap["sync_id"])),
                    )

            if apply:
                cha.commit()
                dash.commit()
            else:
                cha.rollback()
                dash.rollback()

            return {
                "apply": apply,
                "crosswalk_updated": cw_updated,
                "crosswalk_deleted_generic": cw_deleted,
                "cha_amazon_rows_scanned": len(cha_ap_rows),
                "affiliate_rows_repaired": repaired_ap,
                "category_changed": cat_changed,
                "catalog_item_relinked": ci_changed,
                "catalog_items_promoted": promoted_ci,
                "skipped_no_true_cat": skipped_no_true_cat,
            }
    finally:
        cha.close()
        dash.close()


if __name__ == "__main__":
    import json
    parser = argparse.ArgumentParser(description="Repair flawed crosswalk mappings & corrupted affiliate_products.")
    parser.add_argument("--apply", action="store_true", help="Persist repairs (default is dry-run).")
    args = parser.parse_args()
    print(json.dumps(run_repair(apply=args.apply), indent=2))
