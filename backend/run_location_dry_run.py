import argparse
import os
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

from services.location_hierarchy_audit import auto_fix_location_mismatches


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def get_dashboard_url():
    url = os.getenv("DASH_URL")
    if url:
        return url

    required = ["DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"]
    missing = [key for key in required if not os.getenv(key)]

    if missing:
        raise RuntimeError(
            "Missing Dashboard DB settings: " + ", ".join(missing)
        )

    user = quote_plus(os.environ["DB_USER"])
    password = quote_plus(os.environ["DB_PASSWORD"])
    host = os.environ["DB_HOST"]
    port = os.environ["DB_PORT"]
    database = os.environ["DB_NAME"]

    return (
        f"postgresql+psycopg://{user}:{password}"
        f"@{host}:{port}/{database}"
    )


def parse_args():
    parser = argparse.ArgumentParser(
        description="Location hierarchy audit (read-only by default)."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only mode, zero DB writes (this is the default).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply fixes to the Dashboard DB. Not used for Task #44.",
    )
    parser.add_argument("--min-confidence", type=float, default=0.90)
    parser.add_argument("--batch-size", type=int, default=10000)
    parser.add_argument("--after-id", type=int, default=0)

    args = parser.parse_args()

    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run cannot be used together")

    return args


def main():
    args = parse_args()
    dry_run = not args.apply

    cha_url = os.getenv("CHA_URL")
    if not cha_url:
        raise RuntimeError("CHA_URL is missing from backend/.env")

    dashboard_url = get_dashboard_url()

    cha_engine = create_engine(cha_url, pool_pre_ping=True)
    dashboard_engine = create_engine(
        dashboard_url,
        pool_pre_ping=True,
    )

    try:
        # Confirm both DB connections before starting.
        with cha_engine.connect() as conn:
            print("CHA DB:", conn.execute(
                text("SELECT current_database()")
            ).scalar())

        with dashboard_engine.connect() as conn:
            print("Dashboard DB:", conn.execute(
                text("SELECT current_database()")
            ).scalar())

        print(
            f"\ndry_run={dry_run} | min_confidence={args.min_confidence} "
            f"| batch_size={args.batch_size} | after_id={args.after_id}"
        )

        if dry_run:
            print("READ-ONLY MODE: no database updates will be performed.\n")
        else:
            print("WARNING: --apply given, Dashboard DB WILL be updated.\n")

        result = auto_fix_location_mismatches(
            dashboard_engine=dashboard_engine,
            cha_engine=cha_engine,
            dry_run=dry_run,
            min_confidence=args.min_confidence,
            batch_size=args.batch_size,
            after_id=args.after_id,
        )

        print("\n========== RUN RESULT ==========")
        for key, value in result.items():
            print(f"{key}: {value}")

        print("\nRUN FINISHED.")

    finally:
        dashboard_engine.dispose()
        cha_engine.dispose()


if __name__ == "__main__":
    main()