"""Explicitly install the PostgreSQL Product Master v2 schema and backfill rows."""
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))
from app import app
from extensions import db
from sqlalchemy import inspect
from sqlalchemy import text
from services.product_master_service import backfill_legacy_rows


def _reject_duplicate_keys(connection, inspector):
    duplicate_checks = (
        (
            "product_identity_master",
            "identity_key IS NOT NULL",
            "identity_key",
            "Product master identity keys are duplicated.",
        ),
        (
            "product_master_offer",
            "TRUE",
            "platform, source_id",
            "Marketplace source links are duplicated.",
        ),
        (
            "product_master_offer",
            "source_row_id IS NOT NULL",
            "source_row_id",
            "Legacy source-row links are duplicated.",
        ),
        (
            "product_match_review",
            "status = 'PENDING'",
            "platform, source_id",
            "Pending review source IDs are duplicated.",
        ),
    )
    for table, predicate, columns, message in duplicate_checks:
        if not inspector.has_table(table, schema="public"):
            continue
        available = {
            column["name"]
            for column in inspector.get_columns(table, schema="public")
        }
        column_names = [name.strip() for name in columns.split(",")]
        if not set(column_names).issubset(available):
            continue
        row = connection.execute(
            text(
                f"""
                SELECT 1
                FROM public.{table}
                WHERE {predicate}
                GROUP BY {columns}
                HAVING COUNT(*) > 1
                LIMIT 1
                """
            )
        ).first()
        if row:
            raise RuntimeError(
                message + " Resolve duplicates before applying the migration."
            )


def _split_sql_statements(sql):
    """Split SQL at statement terminators, ignoring semicolons in strings."""
    statements = []
    start = 0
    in_string = False
    index = 0
    while index < len(sql):
        char = sql[index]
        if char == "'":
            if in_string and index + 1 < len(sql) and sql[index + 1] == "'":
                index += 2
                continue
            in_string = not in_string
        elif char == ";" and not in_string:
            statement = sql[start:index].strip()
            if statement:
                statements.append(statement)
            start = index + 1
        index += 1
    tail = sql[start:].strip()
    if tail:
        statements.append(tail)
    return statements


def install_schema(refresh_representatives=True):
    """Apply the additive canonical tables and indexes without backfilling."""
    ddl_path = BACKEND_DIR / "sql" / "product_master_v2.sql"
    with app.app_context():
        if db.engine.dialect.name != "postgresql":
            raise RuntimeError(
                "Product Master v2 migration currently requires PostgreSQL."
            )
        inspector = inspect(db.engine)
        if not inspector.has_table("product_master", schema="public"):
            raise RuntimeError(
                "The existing public.product_master source table was not found."
            )
        if not inspector.has_table("product_category_master", schema="public"):
            raise RuntimeError(
                "The existing public.product_category_master table was not found."
            )

        with db.engine.connect() as connection:
            _reject_duplicate_keys(connection, inspector)

        statements = _split_sql_statements(ddl_path.read_text(encoding="utf-8"))
        if not refresh_representatives:
            statements = [
                statement
                for statement in statements
                if not statement.lstrip().upper().startswith("WITH SCORED AS")
            ]
        with db.engine.begin() as connection:
            for statement in statements:
                connection.exec_driver_sql(statement)
        return True


def migrate():
    install_schema()
    with app.app_context():

        totals = {"created": 0, "linked": 0, "review": 0, "skipped": 0}
        after_id = 0
        while True:
            result = backfill_legacy_rows(batch_size=1000, after_id=after_id)
            for name, count in result["counts"].items():
                totals[name] = totals.get(name, 0) + count
            if not result["has_more"]:
                break
            after_id = result["next_after_id"]
        return totals


if __name__ == "__main__":
    migrate()
