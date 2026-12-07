"""Backfill product_identity_master and product_master_offer from legacy rows."""
from app import app
from services.product_master_service import backfill_legacy_rows


if __name__ == "__main__":
    with app.app_context():
        after_id = 0
        totals = {"created": 0, "linked": 0, "review": 0, "skipped": 0}
        while True:
            result = backfill_legacy_rows(batch_size=1000, after_id=after_id)
            for name, count in result["counts"].items():
                totals[name] = totals.get(name, 0) + count
            if not result["has_more"]:
                break
            after_id = result["next_after_id"]
        print(f"Product Master v2 backfill complete: {totals}")
