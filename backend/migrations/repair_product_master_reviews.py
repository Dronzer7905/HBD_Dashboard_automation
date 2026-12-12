"""Dry-run by default script to inspect and repair malformed product_match_review.candidates rows."""

import argparse
import sys
from pathlib import Path

from sqlalchemy import text

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app import app
from extensions import db


def repair_reviews(apply=False):
    with app.app_context():
        malformed_count = db.session.execute(
            text(
                """
                SELECT COUNT(*)
                FROM public.product_match_review
                WHERE jsonb_typeof(candidates) <> 'array'
                """
            )
        ).scalar() or 0
        uncategorized_count = db.session.execute(
            text(
                """
                SELECT COUNT(*)
                FROM public.product_identity_master
                WHERE product_category_id IS NULL
                """
            )
        ).scalar() or 0
        print(f"Malformed product_match_review.candidates rows: {malformed_count}")
        print(f"Uncategorized product_identity_master rows: {uncategorized_count}")
        if not apply:
            print("Dry-run complete. Pass --apply to repair malformed review candidates.")
            return

        updated = db.session.execute(
            text(
                """
                UPDATE public.product_match_review
                SET candidates = '[]'::jsonb,
                    updated_at = CURRENT_TIMESTAMP
                WHERE jsonb_typeof(candidates) <> 'array'
                """
            )
        ).rowcount
        db.session.commit()
        print(f"Repaired {updated} review rows.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Apply repair to database")
    args = parser.parse_args()
    repair_reviews(apply=args.apply)
