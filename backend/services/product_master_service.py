"""Persistence helpers for canonical product variants and marketplace offers."""

import json
import logging
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import inspect, text

from extensions import db
from services.product_identity import (
    base_name,
    choose_representative,
    match_record,
    normalize,
    reliable_identity,
    validate_barcode,
    variant_facts,
)

logger = logging.getLogger(__name__)
PLATFORM_NAMES = {
    "amazon": "Amazon",
    "bigbasket": "BigBasket",
    "blinkit": "Blinkit",
    "dmart": "DMart",
    "flipkart": "Flipkart",
    "indiamart": "IndiaMART",
    "jiomart": "JioMart",
    "zepto": "Zepto",
}



def _require_supported_database():
    if db.engine.dialect.name not in {"postgresql", "sqlite"}:
        raise RuntimeError(
            "Product Master v2 currently supports PostgreSQL and SQLite."
        )


def _timestamp(value):
    if isinstance(value, datetime):
        return value
    if value:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return parsed
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _decimal(value):
    if value in (None, ""):
        return None
    try:
        result = Decimal(
            re.sub(r"[^\d,.\-]", "", str(value)).replace(",", "")
        )
    except InvalidOperation as error:
        raise ValueError(f"Invalid price value: {value}") from error
    if not result.is_finite():
        raise ValueError(f"Invalid price value: {value}")
    return format(result, "f")


def _json_expression(param="value"):
    return f"CAST(:{param} AS JSONB)" if db.engine.dialect.name == "postgresql" else f":{param}"


def _variant_payload(record):
    """Normalize the inconsistent variant payloads emitted by the eight feeds."""
    payload = record.get("variant") or record.get("variants") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            raw_payload = payload.strip()
            payload = {}
            if raw_payload.lower() not in {"", "n/a", "na", "none", "null", "unknown"}:
                if re.search(
                    r"\d\s*(?:kilograms?|kgs?|kg|grams?|gms?|g|mg|lit(?:er|re)s?|l|millilit(?:er|re)s?|ml)\b",
                    raw_payload,
                    re.I,
                ):
                    payload["size"] = raw_payload
                count = re.search(
                    r"\bpack\s*(?:of)?\s*(\d+)\b|\b(\d+)\s*(?:packs?|pcs?|pieces?|count)\b|\b(\d+)\s*x\s*\d+\s*(?:kg|g|ml|l)\b",
                    raw_payload,
                    re.I,
                )
                if count:
                    payload["pack_count"] = next(value for value in count.groups() if value)
    if isinstance(payload, list):
        payload = next((item for item in payload if isinstance(item, dict)), {})
    payload = dict(payload) if isinstance(payload, dict) else {}
    for key, value in list(payload.items()):
        if isinstance(value, str) and value.strip().lower() in {"", "n/a", "na", "none", "null", "unknown"}:
            payload.pop(key, None)
    aliases = {
        "model": ("model", "model_number", "model_no", "model_name"),
        "size": ("size", "quantity", "net_quantity", "unit_quantity", "volume", "weight"),
        "pack_count": ("pack_count", "pack", "count", "number_of_items", "units_per_pack"),
        "color": ("color", "colour"),
    }
    for field, names in aliases.items():
        if payload.get(field) in (None, ""):
            value = next((payload[name] for name in names if payload.get(name) not in (None, "")), None)
            if value is not None:
                payload[field] = value
        if payload.get(field) in (None, ""):
            value = next((record[name] for name in names if record.get(name) not in (None, "")), None)
            if isinstance(value, str) and value.strip().lower() in {"n/a", "na", "none", "null", "unknown"}:
                value = None
            if value is not None:
                payload[field] = value
    if payload.get("pack_count") in (None, ""):
        raw = str(payload.get("size") or "")
        pack_items = re.findall(r"(\d+)\s*(?:pcs?|pieces?)\b", raw, re.I)
        if pack_items:
            payload["pack_count"] = str(sum(map(int, pack_items)))
    return payload


def _source(record):
    incoming_platform = str(record.get("platform") or "").strip()
    platform_key = normalize(incoming_platform).replace(" ", "")
    platform_name = PLATFORM_NAMES.get(platform_key, incoming_platform)
    platform = platform_name
    source_id = str(record.get("source_id") or "").strip()
    if not platform or not source_id:
        raise ValueError("Both platform and source_id are required.")

    variant = _variant_payload(record)
    for field in ("model", "size", "pack_count", "color"):
        if field not in variant and record.get(field) not in (None, ""):
            variant[field] = record[field]
    normalized = dict(record)
    normalized["platform"] = platform
    normalized["platform_name"] = platform_name[:100]
    normalized["source_id"] = source_id[:255]
    normalized["source_product_id"] = str(
        record.get("source_product_id") or record.get("asin") or record.get("sku_id") or ""
    ).strip()[:255] or None
    normalized["variant"] = variant
    barcode_value = record.get("barcode") or record.get("gtin") or record.get("ean") or record.get("upc")
    if not barcode_value:
        barcode_value = next(
            (variant[name] for name in ("barcode", "gtin", "ean", "upc") if variant.get(name)),
            None,
        )
    normalized["barcode"] = validate_barcode(barcode_value)
    normalized["variant_facts"] = variant_facts(
        record.get("product_name"), variant
    )
    normalized["identity_key"] = reliable_identity(normalized)
    normalized["last_seen_at"] = _timestamp(
        record.get("last_seen_at") or record.get("updated_at") or record.get("created_at")
    )
    normalized["price"] = _decimal(record.get("price"))
    normalized["list_price"] = _decimal(record.get("list_price"))
    return normalized


def _candidate_rows(record, limit=101):
    identity_key = record.get("identity_key")
    name = base_name(record.get("product_name"))
    tokens = name.split()
    title_pattern = "%" + "%".join(tokens) + "%" if tokens else ""
    params = {
        "identity_key": identity_key,
        "brand": str(record.get("brand") or "").strip(),
        "title_pattern": title_pattern,
        "limit": limit,
    }
    if db.engine.dialect.name == "postgresql":
        name_match = "m.product_name ILIKE :title_pattern"
    else:
        name_match = "LOWER(m.product_name) LIKE LOWER(:title_pattern)"
    rows = db.session.execute(
        text(
            f"""
            SELECT m.master_id, m.product_name, m.brand, m.model, m.size,
                   m.pack_count, m.color, m.barcode, m.identity_key
            FROM product_identity_master m
            WHERE (:identity_key IS NOT NULL AND m.identity_key = :identity_key)
               OR (
                   :title_pattern <> ''
                   AND {name_match}
                   AND (
                       :brand = ''
                       OR LOWER(COALESCE(m.brand, '')) = LOWER(:brand)
                   )
               )
            ORDER BY m.master_id
            LIMIT :limit
            """
        ),
        params,
    ).mappings().all()
    return [dict(row) for row in rows]


def _candidate_summary(candidate):
    return {
        key: candidate.get(key)
        for key in (
            "master_id",
            "product_name",
            "brand",
            "model",
            "size",
            "pack_count",
            "color",
            "barcode",
        )
    }


def _queue_review(record, reason, candidates=None):
    payload = json.dumps(record, default=str)
    candidate_payload = json.dumps(
        [_candidate_summary(item) for item in (candidates or [])],
        default=str,
    )
    source_expr = _json_expression("source_payload")
    candidates_expr = _json_expression("candidates")
    existing = None
    if record.get("source_row_id") is not None:
        existing = db.session.execute(
            text(
                "SELECT review_id FROM product_match_review "
                "WHERE status='PENDING' AND "
                "((platform=:platform AND source_id=:source_id) "
                "OR source_row_id=:source_row_id) "
                "ORDER BY CASE WHEN platform=:platform AND source_id=:source_id THEN 0 ELSE 1 END, "
                "review_id DESC LIMIT 1"
            ),
            {
                "platform": record["platform"],
                "source_id": record["source_id"],
                "source_row_id": record["source_row_id"],
            },
        ).mappings().first()
    if existing:
        review_id = int(existing["review_id"])
        db.session.execute(
            text(
                "UPDATE product_match_review SET source_id=:source_id, "
                "source_row_id=:source_row_id, proposed_master_id=:proposed_master_id, "
                "reason=:reason, source_payload=" + source_expr + ", candidates="
                + candidates_expr + ", updated_at=CURRENT_TIMESTAMP "
                "WHERE review_id=:review_id"
            ),
            {
                "source_id": record["source_id"],
                "source_row_id": record.get("source_row_id"),
                "proposed_master_id": candidates[0]["master_id"] if candidates else None,
                "reason": reason[:255],
                "source_payload": payload,
                "candidates": candidate_payload,
                "review_id": review_id,
            },
        )
        return {
            "action": "review",
            "review_id": review_id,
            "reason": reason,
            "candidates": [_candidate_summary(item) for item in (candidates or [])],
        }
    review_id = db.session.execute(
        text(
            f"""
            INSERT INTO product_match_review
                (platform, source_id, source_row_id, proposed_master_id,
                 reason, source_payload, candidates, status)
            VALUES
                (:platform, :source_id, :source_row_id, :proposed_master_id,
                 :reason, {source_expr}, {candidates_expr}, 'PENDING')
            ON CONFLICT DO NOTHING
            RETURNING review_id
            """
        ),
        {
            "platform": record["platform"],
            "source_id": record["source_id"],
            "source_row_id": record.get("source_row_id"),
            "proposed_master_id": candidates[0]["master_id"] if candidates else None,
            "reason": reason[:255],
            "source_payload": payload,
            "candidates": candidate_payload,
        },
    ).scalar_one_or_none()
    if review_id is None:
        existing = db.session.execute(
            text(
                "SELECT review_id FROM product_match_review "
                "WHERE status='PENDING' AND "
                "((platform=:platform AND source_id=:source_id) "
                "OR (:source_row_id IS NOT NULL AND source_row_id=:source_row_id)) "
                "ORDER BY CASE WHEN platform=:platform AND source_id=:source_id THEN 0 ELSE 1 END "
                "LIMIT 1"
            ),
            {
                "platform": record["platform"],
                "source_id": record["source_id"],
                "source_row_id": record.get("source_row_id"),
            },
        ).mappings().first()
        if not existing:
            raise RuntimeError("A conflicting pending review could not be located.")
        review_id = int(existing["review_id"])
        db.session.execute(
            text(
                "UPDATE product_match_review SET source_id=:source_id, "
                "source_row_id=:source_row_id, proposed_master_id=:proposed_master_id, "
                "reason=:reason, source_payload=" + source_expr + ", candidates="
                + candidates_expr + ", updated_at=CURRENT_TIMESTAMP "
                "WHERE review_id=:review_id"
            ),
            {
                "source_id": record["source_id"],
                "source_row_id": record.get("source_row_id"),
                "proposed_master_id": candidates[0]["master_id"] if candidates else None,
                "reason": reason[:255],
                "source_payload": payload,
                "candidates": candidate_payload,
                "review_id": review_id,
            },
        )
    return {
        "action": "review",
        "review_id": int(review_id),
        "reason": reason,
        "candidates": [_candidate_summary(item) for item in (candidates or [])],
    }


def _master_facts(master):
    return {
        "master_id": master["master_id"],
        "product_name": master["product_name"],
        "brand": master["brand"],
        "model": master["model"],
        "size": master["size"],
        "pack_count": master["pack_count"],
        "color": master["color"],
        "barcode": master["barcode"],
        "identity_key": master["identity_key"],
    }


def _compatible_with_master(record, master):
    incoming_facts = record["variant_facts"]
    master_facts = variant_facts(
        master.get("product_name"),
        {
            "model": master.get("model"),
            "size": master.get("size"),
            "pack_count": master.get("pack_count"),
            "color": master.get("color"),
        },
    )
    if (
        record.get("barcode")
        and master.get("barcode")
        and record["barcode"] != validate_barcode(master["barcode"])
    ):
        return False
    if record.get("brand") and master.get("brand"):
        if normalize(record["brand"]) != normalize(master["brand"]):
            return False
    if any(
        incoming_facts[field]
        and master_facts[field]
        and incoming_facts[field] != master_facts[field]
        for field in incoming_facts
    ):
        return False
    return bool(record.get("barcode") or any(incoming_facts.values()))


def _merge_variant_masters(master_ids, canonical_id, record):
    """Consolidate old source-linked duplicates after reliable variant evidence arrives."""
    facts = record["variant_facts"]
    db.session.execute(
        text(
            "UPDATE product_identity_master SET "
            "product_name=COALESCE(NULLIF(product_name,''), :product_name), "
            "brand=COALESCE(NULLIF(brand,''), :brand), "
            "model=COALESCE(NULLIF(model,''), :model), "
            "size=COALESCE(NULLIF(size,''), :size), "
            "pack_count=COALESCE(NULLIF(pack_count,''), :pack_count), "
            "color=COALESCE(NULLIF(color,''), :color), "
            "barcode=COALESCE(NULLIF(barcode,''), :barcode), "
            "product_category_id=COALESCE(product_category_id, :product_category_id), "
            "updated_at=CURRENT_TIMESTAMP WHERE master_id=:master_id"
        ),
        {
            "product_name": record.get("product_name"),
            "brand": record.get("brand"),
            "model": facts["model"] or None,
            "size": facts["size"] or None,
            "pack_count": facts["pack_count"] or None,
            "color": facts["color"] or None,
            "barcode": record.get("barcode"),
            "product_category_id": record.get("product_category_id"),
            "master_id": canonical_id,
        },
    )
    for duplicate_id in sorted(set(master_ids) - {canonical_id}):
        duplicate = db.session.execute(
            text(
                "SELECT identity_key FROM product_identity_master "
                "WHERE master_id=:master_id"
            ),
            {"master_id": duplicate_id},
        ).mappings().first()
        if not duplicate:
            continue
        canonical_key = db.session.execute(
            text("SELECT identity_key FROM product_identity_master WHERE master_id=:master_id"),
            {"master_id": canonical_id},
        ).scalar()
        if duplicate["identity_key"] and canonical_key and duplicate["identity_key"] != canonical_key:
            continue
        if duplicate["identity_key"] and not canonical_key:
            if record.get("identity_key") != duplicate["identity_key"]:
                continue
            db.session.execute(
                text("UPDATE product_identity_master SET identity_key=NULL WHERE master_id=:master_id"),
                {"master_id": duplicate_id},
            )
            db.session.execute(
                text("UPDATE product_identity_master SET identity_key=:identity_key WHERE master_id=:master_id"),
                {"identity_key": duplicate["identity_key"], "master_id": canonical_id},
            )
        db.session.execute(
            text("UPDATE product_master_offer SET master_id=:canonical_id WHERE master_id=:duplicate_id"),
            {"canonical_id": canonical_id, "duplicate_id": duplicate_id},
        )
        db.session.execute(
            text("DELETE FROM product_identity_master WHERE master_id=:master_id"),
            {"master_id": duplicate_id},
        )
    if record.get("identity_key"):
        db.session.execute(
            text(
                "UPDATE product_identity_master SET identity_key=:identity_key "
                "WHERE master_id=:master_id AND identity_key IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM product_identity_master other "
                "WHERE other.identity_key=:identity_key)"
            ),
            {"identity_key": record["identity_key"], "master_id": canonical_id},
        )


def _insert_master(record):
    facts = record["variant_facts"]
    result = db.session.execute(
        text(
            """
            INSERT INTO product_identity_master
                (product_name, brand, model, size, pack_count, color, barcode,
                 identity_key, product_category_id)
            VALUES
                (:product_name, :brand, :model, :size, :pack_count, :color,
                 :barcode, :identity_key, :product_category_id)
            ON CONFLICT (identity_key) DO NOTHING
            RETURNING master_id
            """
        ),
        {
            "product_name": record.get("product_name"),
            "brand": record.get("brand"),
            "model": facts["model"] or None,
            "size": facts["size"] or None,
            "pack_count": facts["pack_count"] or None,
            "color": facts["color"] or None,
            "barcode": record.get("barcode"),
            "identity_key": record["identity_key"],
            "product_category_id": record.get("product_category_id"),
        },
    )
    master_id = result.scalar_one_or_none()
    if master_id is not None:
        return int(master_id), True
    existing_id = db.session.execute(
        text(
            "SELECT master_id FROM product_identity_master "
            "WHERE identity_key = :identity_key"
        ),
        {"identity_key": record["identity_key"]},
    ).scalar_one()
    return int(existing_id), False


def _offer_values(record, master_id):
    facts = record["variant_facts"]
    return {
        "master_id": master_id,
        "platform": record["platform"],
        "platform_name": record["platform_name"],
        "source_id": record["source_id"],
        "source_product_id": record.get("source_product_id"),
        "source_row_id": record.get("source_row_id"),
        "title": record.get("product_name"),
        "brand": record.get("brand"),
        "model": facts["model"] or None,
        "size": facts["size"] or None,
        "pack_count": facts["pack_count"] or None,
        "color": facts["color"] or None,
        "barcode": record.get("barcode"),
        "source_url": record.get("source_url"),
        "image_url": record.get("image_url"),
        "price": record.get("price"),
        "list_price": record.get("list_price"),
        "availability": record.get("availability"),
        "last_seen_at": record["last_seen_at"],
    }


def _insert_offer(record, master_id):
    values = _offer_values(record, master_id)
    result = db.session.execute(
        text(
            """
            INSERT INTO product_master_offer
                (master_id, platform, platform_name, source_id, source_product_id,
                 source_row_id, title, brand, model, size, pack_count, color,
                 barcode, source_url, image_url, price, list_price, availability,
                 last_seen_at)
            VALUES
                (:master_id, :platform, :platform_name, :source_id,
                 :source_product_id, :source_row_id, :title, :brand, :model,
                 :size, :pack_count, :color, :barcode, :source_url, :image_url,
                 :price, :list_price, :availability, :last_seen_at)
            ON CONFLICT DO NOTHING
            RETURNING offer_id
            """
        ),
        values,
    )
    offer_id = result.scalar_one_or_none()
    if offer_id is not None:
        return int(offer_id), True

    existing = db.session.execute(
        text(
            "SELECT offer_id, master_id FROM product_master_offer "
            "WHERE (platform = :platform AND source_id = :source_id) "
            "OR (:source_row_id IS NOT NULL AND source_row_id = :source_row_id) "
            "ORDER BY CASE WHEN platform = :platform AND source_id = :source_id THEN 0 ELSE 1 END "
            "LIMIT 1"
        ),
        {
            "platform": record["platform"],
            "source_id": record["source_id"],
            "source_row_id": record.get("source_row_id"),
        },
    ).mappings().one()
    if int(existing["master_id"]) != master_id:
        return int(existing["offer_id"]), False

    db.session.execute(
        text(
            """
            UPDATE product_master_offer
            SET platform_name = :platform_name,
                source_id = :source_id,
                source_product_id = :source_product_id,
                title = :title, brand = :brand, model = :model, size = :size,
                pack_count = :pack_count, color = :color, barcode = :barcode,
                source_url = :source_url, image_url = :image_url, price = :price,
                list_price = :list_price, availability = :availability,
                last_seen_at = :last_seen_at, updated_at = CURRENT_TIMESTAMP
            WHERE offer_id = :offer_id
            """
        ),
        {**values, "offer_id": existing["offer_id"]},
    )
    return int(existing["offer_id"]), True


def _delete_empty_master(master_id):
    db.session.execute(
        text(
            """
            DELETE FROM product_identity_master m
            WHERE m.master_id = :master_id
              AND NOT EXISTS (
                  SELECT 1 FROM product_master_offer o
                  WHERE o.master_id = m.master_id
              )
            """
        ),
        {"master_id": master_id},
    )


def _set_representative(master_id, category_id=None):
    offers = db.session.execute(
        text(
            """
            SELECT o.offer_id, o.platform_name AS platform, o.source_id, o.title,
                   o.brand, o.model, o.size, o.pack_count, o.color, o.image_url,
                   o.last_seen_at,
                   (m.barcode IS NOT NULL AND o.barcode = m.barcode) AS barcode_match
            FROM product_master_offer o
            JOIN product_identity_master m ON m.master_id = o.master_id
            WHERE o.master_id = :master_id
            """
        ),
        {"master_id": master_id},
    ).mappings().all()
    representative, reason = choose_representative(
        [dict(offer) for offer in offers]
    )
    if representative:
        db.session.execute(
            text(
                """
                UPDATE product_identity_master
                SET representative_offer_id = :offer_id,
                    representative_reason = :reason,
                    product_category_id = COALESCE(product_category_id, :category_id),
                    updated_at = CURRENT_TIMESTAMP
                WHERE master_id = :master_id
                """
            ),
            {
                "offer_id": representative["offer_id"],
                "reason": reason,
                "category_id": category_id,
                "master_id": master_id,
            },
        )
    return representative, reason


def _validate_category_id(category_id):
    if category_id in (None, ""):
        return None
    try:
        category_id = int(category_id)
    except (TypeError, ValueError) as error:
        raise ValueError("product_category_id must be an HBD category ID.") from error
    exists = db.session.execute(
        text("SELECT 1 FROM product_category_master WHERE id = :category_id"),
        {"category_id": category_id},
    ).scalar()
    if not exists:
        raise ValueError("The selected product_category_master category does not exist.")
    return category_id


def accept_offer(record, master_id=None):
    """Match or create one master and link a marketplace offer transactionally."""
    _require_supported_database()
    if not isinstance(record, dict):
        raise ValueError("Offer data must be a JSON object.")

    source = _source(record)
    if source.get("product_category_id") not in (None, ""):
        source["product_category_id"] = _validate_category_id(
            source["product_category_id"]
        )
    existing = db.session.execute(
        text(
            """
            SELECT o.offer_id, o.master_id, m.product_name, m.brand, m.model,
                   m.size, m.pack_count, m.color, m.barcode, m.identity_key
            FROM product_master_offer o
            JOIN product_identity_master m ON m.master_id = o.master_id
            WHERE (o.platform = :platform AND o.source_id = :source_id)
               OR (:source_row_id IS NOT NULL AND o.source_row_id = :source_row_id)
            """
        ),
        {
            "platform": source["platform"],
            "source_id": source["source_id"],
            "source_row_id": source.get("source_row_id"),
        },
    ).mappings().first()
    if existing:
        existing_master = _master_facts(existing)
        if not _compatible_with_master(source, existing_master):
            result = _queue_review(
                source,
                "The source identifier is already linked, but its product evidence changed.",
                [existing_master],
            )
            db.session.commit()
            return result
        existing_master_id = int(existing["master_id"])
        matching_master_ids = {existing_master_id}
        if source.get("identity_key"):
            for candidate_master in _candidate_rows(source):
                candidate_id = int(candidate_master["master_id"])
                if candidate_id == existing_master_id:
                    continue
                _, _, candidate_confidence = match_record(source, [candidate_master])
                if candidate_confidence == "confident" and _compatible_with_master(source, candidate_master):
                    matching_master_ids.add(candidate_id)
        target_master_id = min(matching_master_ids)
        if len(matching_master_ids) > 1:
            _merge_variant_masters(matching_master_ids, target_master_id, source)
        offer_id, linked = _insert_offer(source, target_master_id)
        representative, reason = _set_representative(
            target_master_id, source.get("product_category_id")
        )
        db.session.commit()
        return {
            "master_id": target_master_id,
            "offer_id": offer_id,
            "action": "existing_source_link" if linked else "review",
            "representative_offer_id": (
                int(representative["offer_id"]) if representative else None
            ),
            "representative_reason": reason,
        }

    candidates = _candidate_rows(source)
    if len(candidates) >= 101:
        result = _queue_review(
            source,
            "Too many similar products were found for a safe automatic match.",
            candidates[:10],
        )
        db.session.commit()
        return result

    candidate, reason, confidence = match_record(source, candidates)
    if master_id is not None:
        try:
            selected_id = int(master_id)
        except (TypeError, ValueError) as error:
            raise ValueError("master_id must be a valid product master ID.") from error
        selected = next(
            (item for item in candidates if int(item["master_id"]) == selected_id),
            None,
        )
        if selected is None:
            selected = db.session.execute(
                text(
                    """
                    SELECT master_id, product_name, brand, model, size,
                           pack_count, color, barcode, identity_key
                    FROM product_identity_master
                    WHERE master_id = :master_id
                    """
                ),
                {"master_id": selected_id},
            ).mappings().first()
        if not selected:
            raise LookupError("Selected product master was not found.")
        selected = dict(selected)
        if not _compatible_with_master(source, selected):
            raise ValueError("The selected master conflicts with the incoming product variant.")
        candidate = selected
        reason = "linked_to_selected_master"
        confidence = "confident"

    if candidate and master_id is None and source.get("identity_key"):
        matching_master_ids = {int(candidate["master_id"])}
        for candidate_master in candidates:
            candidate_id = int(candidate_master["master_id"])
            if candidate_id in matching_master_ids:
                continue
            _, _, candidate_confidence = match_record(source, [candidate_master])
            if candidate_confidence == "confident" and _compatible_with_master(source, candidate_master):
                matching_master_ids.add(candidate_id)
        if len(matching_master_ids) > 1:
            canonical_id = min(matching_master_ids)
            _merge_variant_masters(matching_master_ids, canonical_id, source)
            candidate = {**candidate, "master_id": canonical_id}

    if confidence == "review":
        result = _queue_review(source, reason, candidates[:10])
        db.session.commit()
        return result
    if confidence == "create" and not source.get("identity_key"):
        result = _queue_review(
            source,
            "Brand and explicit variant evidence or a validated barcode are required.",
            candidates[:10],
        )
        db.session.commit()
        return result

    created_master = False
    if candidate:
        target_master_id = int(candidate["master_id"])
    else:
        target_master_id, created_master = _insert_master(source)
        target = db.session.execute(
            text(
                """
                SELECT master_id, product_name, brand, model, size, pack_count,
                       color, barcode, identity_key
                FROM product_identity_master
                WHERE master_id = :master_id
                """
            ),
            {"master_id": target_master_id},
        ).mappings().one()
        if not _compatible_with_master(source, dict(target)):
            result = _queue_review(
                source,
                "A concurrent import created a conflicting variant identity.",
                [dict(target)],
            )
            db.session.commit()
            return result

    offer_id, linked = _insert_offer(source, target_master_id)
    if not linked:
        if created_master:
            _delete_empty_master(target_master_id)
        result = _queue_review(
            source,
            "The source identifier was concurrently linked to another product.",
            candidates[:10],
        )
        db.session.commit()
        return result

    representative, representative_reason = _set_representative(
        target_master_id, source.get("product_category_id")
    )
    db.session.commit()
    return {
        "master_id": target_master_id,
        "offer_id": offer_id,
        "action": "created" if created_master else reason,
        "representative_offer_id": (
            int(representative["offer_id"]) if representative else None
        ),
        "representative_reason": representative_reason,
    }


def backfill_legacy_rows(batch_size=500, after_id=0):
    """Backfill one stable page from legacy rows; safe to resume using next_after_id."""
    _require_supported_database()
    batch_size = max(1, min(int(batch_size), 1000))
    after_id = max(0, int(after_id))
    available = {
        column["name"]
        for column in inspect(db.engine).get_columns(
            "product_master", schema="public"
            if db.engine.dialect.name == "postgresql"
            else None,
        )
    }
    required = {"id", "marketplace_name", "product_name"}
    missing = required - available
    if missing:
        raise RuntimeError(
            "The legacy product_master table is missing required columns: "
            + ", ".join(sorted(missing))
        )

    optional_columns = (
        "asin",
        "source_id",
        "brand",
        "manufacturer",
        "model",
        "size",
        "pack_count",
        "color",
        "barcode",
        "gtin",
        "ean",
        "upc",
        "variants",
        "product_category_id",
        "product_url",
        "img_url",
        "price",
        "list_price",
        "availability",
        "created_at",
        "updated_at",
    )
    selected_columns = [
        "p.id",
        "p.marketplace_name",
        "p.product_name",
    ]
    selected_columns.extend(
        f"p.{name}" if name in available else f"NULL AS {name}"
        for name in optional_columns
    )
    rows = db.session.execute(
        text(
            "SELECT "
            + ", ".join(selected_columns)
            + """
            FROM product_master p
            WHERE p.id > :after_id
            ORDER BY p.id
            LIMIT :batch_size
            """
        ),
        {"after_id": after_id, "batch_size": batch_size},
    ).mappings().all()

    counts = {"created": 0, "linked": 0, "review": 0, "skipped": 0}
    for row in rows:
        legacy_id = int(row["id"])
        existing_offer = db.session.execute(
            text(
                "SELECT offer_id, platform, source_id FROM product_master_offer "
                "WHERE source_row_id = :source_row_id"
            ),
            {"source_row_id": legacy_id},
        ).mappings().first()

        platform_name = str(row["marketplace_name"] or "unknown").strip()
        brand = row["brand"] or row["manufacturer"]
        record = _source(
            {
                "platform": platform_name,
                "source_id": row["source_id"] or row["asin"] or f"legacy-row:{legacy_id}",
                "source_product_id": row["asin"],
                "asin": row["asin"],
                "product_name": row["product_name"],
                "brand": brand,
                "model": row["model"],
                "size": row["size"],
                "pack_count": row["pack_count"],
                "color": row["color"],
                "barcode": row["barcode"] or row["gtin"] or row["ean"] or row["upc"],
                "variants": row["variants"],
                "product_category_id": row["product_category_id"],
                "source_url": row["product_url"],
                "image_url": row["img_url"],
                "price": row["price"],
                "list_price": row["list_price"],
                "availability": row["availability"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "source_row_id": legacy_id,
            }
        )

        if existing_offer:
            if existing_offer["source_id"] != record["source_id"]:
                duplicate_source = db.session.execute(
                    text(
                        "SELECT 1 FROM product_master_offer "
                        "WHERE platform=:platform AND source_id=:source_id "
                        "AND offer_id<>:offer_id"
                    ),
                    {
                        "platform": record["platform"],
                        "source_id": record["source_id"],
                        "offer_id": existing_offer["offer_id"],
                    },
                ).scalar()
                if not duplicate_source:
                    db.session.execute(
                        text(
                            "UPDATE product_master_offer SET source_id=:source_id, "
                            "source_product_id=COALESCE(:source_product_id, source_product_id), "
                            "updated_at=CURRENT_TIMESTAMP WHERE offer_id=:offer_id"
                        ),
                        {
                            "source_id": record["source_id"],
                            "source_product_id": record.get("source_product_id"),
                            "offer_id": existing_offer["offer_id"],
                        },
                    )
            counts["skipped"] += 1
            continue

        candidates = _candidate_rows(record)
        candidate, reason, confidence = match_record(record, candidates)
        if confidence == "review":
            result = _queue_review(record, reason, candidates[:10])
            counts["review"] += 1
            logger.info(
                "Legacy product row %s sent to Product Master review %s",
                legacy_id,
                result["review_id"],
            )
            continue
        if confidence == "create" and not record.get("identity_key"):
            _queue_review(
                record,
                "Brand and explicit variant evidence or a validated barcode are required.",
                candidates[:10],
            )
            counts["review"] += 1
            continue

        created_master = False
        if candidate:
            target_master_id = int(candidate["master_id"])
        else:
            target_master_id, created_master = _insert_master(record)
        offer_id, linked = _insert_offer(record, target_master_id)
        if not linked:
            if created_master:
                _delete_empty_master(target_master_id)
            counts["review"] += 1
            _queue_review(
                record,
                "The source identifier is already linked to another product.",
                candidates[:10],
            )
            continue
        _set_representative(target_master_id, record.get("product_category_id"))
        counts["created" if created_master else "linked"] += 1

    db.session.commit()
    next_after_id = int(rows[-1]["id"]) if rows else after_id
    return {
        "processed": len(rows),
        "next_after_id": next_after_id,
        "has_more": len(rows) == batch_size,
        "counts": counts,
    }
