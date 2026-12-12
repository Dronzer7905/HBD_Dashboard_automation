"""Load a repeatable 50-row Product Master sample from existing site feeds.

Source records are read from product_master; reruns reuse their legacy row IDs.
The sample is split across all eight supported marketplaces.
"""
from collections import Counter
import json
import re

from flask import Flask
from sqlalchemy import inspect, text

from config import Config
from extensions import db
from services.product_identity import reliable_identity, variant_facts
from services.product_master_service import accept_offer
from migrations.product_master_v2 import install_schema


PLATFORMS = [
    ("Amazon", 7),
    ("Flipkart", 7),
    ("Zepto", 6),
    ("Blinkit", 6),
    ("DMart", 6),
    ("BigBasket", 6),
    ("IndiaMART", 6),
    ("JioMart", 6),
]
FEATURED_SOURCE_ROWS = {
    "Blinkit": [1957833, 1957416],  # Kissan Mixed Fruit Jam, 700 g and 500 g
    "DMart": [3047428, 3047427],
    "JioMart": [3073339],
}


def load_demo_sample():
    app = Flask(__name__)
    app.config.from_object(Config)
    db.init_app(app)
    totals = Counter()

    with app.app_context():
        if db.engine.dialect.name != "postgresql":
            raise RuntimeError("The website-feed demo loader requires PostgreSQL.")
        install_schema(refresh_representatives=False)
        inspector = inspect(db.engine)
        for table in ("product_master", "product_identity_master", "product_master_offer", "product_category_master"):
            if not inspector.has_table(table, schema="public"):
                raise RuntimeError(f"Required table public.{table} is missing. Apply Product Master v2 migration first.")

        columns = {
            column["name"]
            for column in inspector.get_columns("product_master", schema="public")
        }
        required = {"id", "marketplace_name", "product_name"}
        if required - columns:
            raise RuntimeError("product_master is missing its source identifier or product title column.")

        category_ids = set(
            db.session.execute(
                text("SELECT id FROM product_category_master")
            ).scalars().all()
        )
        optional = (
            "asin", "source_id", "brand", "manufacturer", "model", "size",
            "pack_count", "color", "barcode", "gtin", "ean", "upc", "variants",
            "product_category_id", "product_url", "img_url", "price", "list_price",
            "availability", "created_at", "updated_at",
        )
        projection_sql = ", ".join(
            f"p.{name}" if name in columns else f"NULL AS {name}"
            for name in ["id", "marketplace_name", "product_name", *optional]
        )
        all_rows = db.session.execute(
            text(
                "WITH ranked AS (SELECT " + projection_sql
                + ", ROW_NUMBER() OVER (PARTITION BY p.marketplace_name ORDER BY p.id DESC) AS sample_rank "
                + "FROM product_master p WHERE p.marketplace_name = ANY(:platforms) "
                + "AND p.product_name IS NOT NULL) "
                + "SELECT * FROM ranked WHERE sample_rank <= 200 "
                + "ORDER BY marketplace_name, sample_rank"
            ),
            {"platforms": [name for name, _ in PLATFORMS]},
        ).mappings().all()
        rows_by_platform = {platform: [] for platform, _ in PLATFORMS}
        for row in all_rows:
            rows_by_platform[row["marketplace_name"]].append(row)
        featured_ids = [row_id for ids in FEATURED_SOURCE_ROWS.values() for row_id in ids]
        featured_rows = db.session.execute(
            text("SELECT " + projection_sql + " FROM product_master p WHERE p.id = ANY(:ids)"),
            {"ids": featured_ids},
        ).mappings().all()
        existing_ids = {int(row["id"]) for row in all_rows}
        for row in featured_rows:
            if int(row["id"]) not in existing_ids:
                rows_by_platform[row["marketplace_name"]].append(row)

        def make_record(row, platform):
            category_id = row["product_category_id"]
            if category_id not in category_ids:
                category_id = None
            brand = row["brand"]
            if str(brand or "").strip().lower() in {"", "n/a", "na", "unknown", "none"}:
                brand = row["manufacturer"]
            if str(brand or "").strip().lower() in {"", "n/a", "na", "unknown", "none"}:
                brand = None
            raw_variant = row["variants"]
            if isinstance(raw_variant, str):
                try:
                    raw_variant = json.loads(raw_variant)
                except (TypeError, ValueError):
                    pass
            variant = dict(raw_variant) if isinstance(raw_variant, dict) else {}
            if isinstance(raw_variant, str) and raw_variant.strip().lower() not in {"", "n/a", "na", "none", "null"}:
                variant.setdefault("size", raw_variant.strip())
                pack_counts = re.findall(r"(\d+)\s*(?:pcs?|pieces?)\b", raw_variant, re.I)
                if pack_counts:
                    variant.setdefault("pack_count", str(sum(map(int, pack_counts))))
            variant.update({
                key: row[key]
                for key in ("model", "size", "pack_count", "color", "barcode", "gtin", "ean", "upc")
                if row[key] not in (None, "") and key not in variant
            })
            facts = variant_facts(row["product_name"], variant)
            variant.update({key: value for key, value in facts.items() if value and key not in variant})
            return {
                "platform": platform,
                "source_id": row["source_id"] or row["asin"] or f"legacy-row:{row['id']}",
                "source_row_id": int(row["id"]),
                "source_product_id": row["asin"],
                "product_name": row["product_name"],
                "brand": brand,
                "variant": variant,
                "barcode": row["barcode"] or row["gtin"] or row["ean"] or row["upc"],
                "product_category_id": category_id,
                "source_url": row["product_url"],
                "image_url": row["img_url"],
                "price": row["price"],
                "list_price": row["list_price"],
                "availability": row["availability"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        selected = []
        for platform, quota in PLATFORMS:
            featured_ids_for_platform = set(FEATURED_SOURCE_ROWS.get(platform, []))
            featured_records = [
                make_record(row, platform)
                for row in rows_by_platform[platform]
                if int(row["id"]) in featured_ids_for_platform
            ]
            remaining = quota - len(featured_records)
            reliable = []
            fallback = []
            for row in rows_by_platform[platform]:
                if int(row["id"]) in featured_ids_for_platform:
                    continue
                record = make_record(row, platform)
                fallback.append(record)
                if reliable_identity(record):
                    reliable.append(record)
                if len(fallback) >= remaining and len(reliable) >= remaining:
                    break
            eligible = featured_records + reliable[:remaining]
            if len(eligible) < quota:
                eligible.extend(
                    item for item in fallback
                    if item not in eligible
                )
                eligible = eligible[:quota]
            if len(eligible) < quota:
                raise RuntimeError(
                    f"{platform} has only {len(eligible)} source rows with brand and variant evidence; {quota} are needed. No sample rows were loaded."
                )
            selected.extend(eligible)
            print(f"Selected {len(eligible)} source rows from {platform}.", flush=True)

        for index, record in enumerate(selected, 1):
            result = accept_offer(record)
            action = result.get("action", "review")
            totals[action] += 1
            totals[f"platform:{record['platform']}"] += 1
            if result.get("master_id") is not None:
                totals[f"master:{int(result['master_id'])}"] += 1
            if index % 10 == 0:
                print(f"Processed {index} of 50 rows.", flush=True)
        totals["source_rows"] = len(selected)
        sample_master_ids = sorted(
            int(key.split(":", 1)[1])
            for key in totals
            if key.startswith("master:")
        )
        linked_masters = len(sample_master_ids)
        multi_offer_masters = 0
        for master_id in sample_master_ids:
            offer_count = db.session.execute(
                text("SELECT COUNT(*) FROM product_master_offer WHERE master_id=:master_id"),
                {"master_id": master_id},
            ).scalar_one()
            multi_offer_masters += int(offer_count > 1)
        print("Product Master 50-row sample:")
        print(f"  Website source rows processed: {totals['source_rows']}")
        print(f"  Marketplace offers linked: {sum(totals[k] for k in ('created', 'existing_source_link', 'reliable_identity_key', 'brand_name_and_compatible_variant', 'distinct_variant', 'linked_to_selected_master'))}")
        print(f"  Master records created: {totals['created']}")
        print(f"  Canonical master IDs represented: {linked_masters}")
        print(f"  Masters with multiple marketplace offers: {multi_offer_masters}")
        print(f"  Master IDs: {', '.join(map(str, sample_master_ids))}")
        print(f"  Sent to review: {totals['review']}")
        for platform, _ in PLATFORMS:
            print(f"  {platform}: {totals[f'platform:{platform}']}")
        featured_groups = db.session.execute(
            text(
                """
                SELECT m.master_id, m.product_name, m.size,
                       m.representative_reason,
                       COUNT(o.offer_id) AS offer_count,
                       string_agg(o.platform_name, ', ' ORDER BY o.platform_name) AS platforms
                FROM product_identity_master m
                JOIN product_master_offer o ON o.master_id = m.master_id
                WHERE o.source_row_id = ANY(:source_row_ids)
                GROUP BY m.master_id
                ORDER BY m.size, m.master_id
                """
            ),
            {
                "source_row_ids": [
                    row_id
                    for source_rows in FEATURED_SOURCE_ROWS.values()
                    for row_id in source_rows
                ]
            },
        ).mappings().all()
        print("  Featured variant groups:")
        for group in featured_groups:
            print(
                f"    master {group['master_id']}: {group['product_name']} "
                f"({group['size'] or 'size not recorded'}), {group['offer_count']} offers "
                f"[{group['platforms']}]; representative reason: "
                f"{group['representative_reason']}"
            )
        return dict(totals)


if __name__ == "__main__":
    load_demo_sample()
