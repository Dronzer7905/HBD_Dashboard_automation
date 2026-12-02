"""Conservative product identity and representative-offer helpers."""

import hashlib
import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation

UNIT_RE = re.compile(
    r"\b(\d+(?:[.,]\d+)?)\s*(kilograms?|kgs?|kg|grams?|gms?|g|mg|"
    r"lit(?:er|re)s?|l|millilit(?:er|re)s?|ml|cm|mm|inches|inch|in)\b",
    re.I,
)
PACK_RE = re.compile(
    r"\b(?:pack\s*(?:of)?|set\s*(?:of)?|x)\s*[:\-]?\s*(\d+)\b"
    r"|\b(\d+)\s*(?:packs?|pcs?|pieces?|count)\b",
    re.I,
)
COLOR_RE = re.compile(
    r"\b(red|blue|green|black|white|yellow|pink|purple|grey|gray|brown|orange)\b",
    re.I,
)
WORD_RE = re.compile(r"[a-z0-9]+")


def normalize(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = value.encode("ascii", "ignore").decode("ascii").lower()
    return " ".join(WORD_RE.findall(value))


def _quantity(value, unit):
    try:
        amount = Decimal(value.replace(",", "."))
    except InvalidOperation:
        return ""
    unit = unit.lower()
    if unit.startswith(("kilogram", "kg")):
        amount *= 1000
        unit = "g"
    elif unit.startswith(("gram", "gm")) or unit == "g":
        unit = "g"
    elif unit.startswith(("liter", "litre")) or unit == "l":
        amount *= 1000
        unit = "ml"
    elif unit.startswith(("milliliter", "millilitre")) or unit == "ml":
        unit = "ml"
    elif unit in ("inch", "inches"):
        unit = "in"
    return f"{amount.normalize():f}{unit}"


def _normalize_size(value):
    match = UNIT_RE.search(str(value or ""))
    if match:
        return _quantity(match.group(1), match.group(2))
    return normalize(value)


def variant_facts(name="", variant=None):
    variant = variant or {}
    title = str(name or "")

    size = _normalize_size(variant.get("size"))
    match = UNIT_RE.search(title)
    if not size and match:
        size = _quantity(match.group(1), match.group(2))

    pack = normalize(variant.get("pack_count"))
    if pack:
        pack_match = re.search(r"\d+", pack)
        pack = pack_match.group(0) if pack_match else pack
    match = PACK_RE.search(title)
    if not pack and match:
        pack = match.group(1) or match.group(2)

    color = normalize(variant.get("color"))
    match = COLOR_RE.search(title)
    if not color and match:
        color = normalize(match.group(1))

    model = normalize(variant.get("model"))
    return {
        "size": size,
        "pack_count": pack,
        "color": color,
        "model": model,
    }


def base_name(value):
    value = UNIT_RE.sub(" ", str(value or ""))
    value = PACK_RE.sub(" ", value)
    value = COLOR_RE.sub(" ", value)
    return normalize(value)


def validate_barcode(value):
    barcode = re.sub(r"\D", "", str(value or ""))
    if len(barcode) not in (8, 12, 13, 14) or barcode == "0" * len(barcode):
        return None
    weighted_sum = sum(
        int(digit) * (3 if (len(barcode) - index) % 2 == 0 else 1)
        for index, digit in enumerate(barcode[:-1])
    )
    if (10 - weighted_sum % 10) % 10 != int(barcode[-1]):
        return None
    return barcode


def reliable_identity(record):
    """Return a stable key only when barcode or brand/name/variant evidence exists."""
    barcode = validate_barcode(record.get("barcode"))
    if barcode:
        return f"barcode:{barcode}"

    facts = variant_facts(record.get("product_name"), record.get("variant"))
    brand = normalize(record.get("brand"))
    name = base_name(record.get("product_name"))
    if not brand or not name or not any(facts.values()):
        return None

    identity = json.dumps(
        [brand, name, facts["model"], facts["size"], facts["pack_count"], facts["color"]],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return "variant:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _candidate_facts(candidate):
    explicit = dict(candidate.get("variant") or {})
    explicit.update({
        key: candidate.get(key)
        for key in ("size", "pack_count", "color", "model")
        if candidate.get(key)
    })
    return variant_facts(candidate.get("product_name"), explicit)


def match_record(incoming, candidates):
    """Return (candidate, reason, confidence); names alone never auto-match."""
    platform = normalize(incoming.get("platform"))
    source_id = str(incoming.get("source_id") or "").strip()
    for candidate in candidates:
        if (
            normalize(candidate.get("platform")) == platform
            and str(candidate.get("source_id") or "").strip() == source_id
        ):
            return candidate, "existing_source_link", "confident"

    key = reliable_identity(incoming)
    incoming_facts = variant_facts(
        incoming.get("product_name"), incoming.get("variant")
    )
    incoming_brand = normalize(incoming.get("brand"))
    incoming_name = base_name(incoming.get("product_name"))

    for candidate in candidates:
        candidate_key = candidate.get("identity_key")
        candidate_barcode = validate_barcode(candidate.get("barcode"))
        incoming_barcode = validate_barcode(incoming.get("barcode"))
        candidate_facts = _candidate_facts(candidate)
        if (
            incoming_barcode
            and candidate_barcode
            and incoming_barcode != candidate_barcode
        ):
            continue
        if any(
            incoming_facts[field]
            and candidate_facts[field]
            and incoming_facts[field] != candidate_facts[field]
            for field in incoming_facts
        ):
            continue
        if key and candidate_key == key:
            return candidate, "reliable_identity_key", "confident"

    possible = []
    for candidate in candidates:
        candidate_facts = _candidate_facts(candidate)
        candidate_brand = normalize(candidate.get("brand"))
        candidate_name = base_name(candidate.get("product_name"))
        same_brand = bool(incoming_brand and incoming_brand == candidate_brand)
        same_name = bool(incoming_name and incoming_name == candidate_name)
        if same_name and (not incoming_brand or not candidate_brand or same_brand):
            possible.append(candidate)

    barcode_conflict = False
    variant_conflicts = []
    for candidate in possible:
        candidate_facts = _candidate_facts(candidate)
        same_brand = bool(
            incoming_brand
            and incoming_brand == normalize(candidate.get("brand"))
        )
        incoming_barcode = validate_barcode(incoming.get("barcode"))
        candidate_barcode = validate_barcode(candidate.get("barcode"))
        candidate_barcode_conflict = bool(
            incoming_barcode
            and candidate_barcode
            and incoming_barcode != candidate_barcode
        )
        barcode_conflict = barcode_conflict or candidate_barcode_conflict
        variant_conflict = any(
            incoming_facts[field]
            and candidate_facts[field]
            and incoming_facts[field] != candidate_facts[field]
            for field in incoming_facts
        )
        variant_conflicts.append(variant_conflict)
        if (
            not candidate_barcode_conflict
            and not variant_conflict
            and same_brand
            and any(incoming_facts.values())
            and any(candidate_facts.values())
        ):
            return candidate, "brand_name_and_compatible_variant", "confident"

    if possible:
        if (
            all(variant_conflicts)
            and all(candidate.get("identity_key") for candidate in possible)
            and any(incoming_facts.values())
            and not barcode_conflict
        ):
            return None, "distinct_variant", "create"
        return None, "conflicting_or_incomplete_variant_evidence", "review"
    if not key:
        return None, "missing_brand_or_variant_evidence", "review"
    return None, "no_confident_match", "create"


def representative_rank(offer):
    """Rank variant accuracy, display completeness, freshness, then stable source."""
    accuracy = int(bool(offer.get("barcode_match"))) * 4 + sum(
        bool(value)
        for value in (
            offer.get("size"),
            offer.get("pack_count"),
            offer.get("color"),
            offer.get("model"),
        )
    )
    completeness = sum(
        bool(offer.get(field)) for field in ("title", "image_url", "brand")
    )
    return (
        accuracy,
        completeness,
        str(offer.get("last_seen_at") or ""),
        normalize(offer.get("platform")),
        str(offer.get("source_id") or ""),
    )


def choose_representative(offers):
    if not offers:
        return None, "no_offers"
    best = max(offers, key=representative_rank)
    rank = representative_rank(best)
    reason = (
        f"variant_accuracy={rank[0]}; display_completeness={rank[1]}; "
        f"freshness={rank[2] or 'unknown'}"
    )
    return best, reason
