import json
from pathlib import Path

from services.product_identity import match_record, choose_representative


def test_product_identity_fixtures():
    fixtures = json.loads((Path(__file__).parent / "fixtures/product_identity_cases.json").read_text(encoding="utf-8"))
    for case in fixtures:
        candidate = dict(case["candidate"])
        candidate["variant_facts"] = None
        _, _, confidence = match_record(case["incoming"], [candidate])
        assert confidence == case["expected"], case["case"]


def test_representative_prefers_variant_accuracy_before_completeness_and_freshness():
    minimal_accurate = {"platform": "A", "source_id": "1", "barcode_match": True, "size": "200ml", "last_seen_at": "2025-01-01"}
    complete_newer = {"platform": "B", "source_id": "2", "title": "A fine title", "image_url": "image", "brand": "Brand", "last_seen_at": "2026-01-01"}
    chosen, reason = choose_representative([complete_newer, minimal_accurate])
    assert chosen["source_id"] == "1"
    assert reason.startswith("variant_accuracy=")


def test_representative_tie_break_is_stable():
    offers = [{"platform": "B", "source_id": "2", "title": "x"}, {"platform": "A", "source_id": "1", "title": "x"}]
    chosen1, _ = choose_representative(offers)
    chosen2, _ = choose_representative(list(reversed(offers)))
    assert (chosen1["platform"], chosen1["source_id"]) == (chosen2["platform"], chosen2["source_id"])
