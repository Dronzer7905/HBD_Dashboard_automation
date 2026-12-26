"""Read-only CHA Category Source & Mapping Provenance Report (GH #76).

Explains where each CityHangaround category was sourced
(``public.pagecategories``, ``public.page_product_categories`` mirrored in
``ref_cha.*``) and how HBD categories mapped across
``ref_cha.product_category_crosswalk`` and ``public.hbd_cha_category_alignment``,
including where a better CHA category was picked over HBD's original label
and how many affiliate products are synced per CHA category.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import csv
import datetime
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

from psycopg2.extras import RealDictCursor

from services.affiliate_cha_sync import _get_dash_conn

EXACT_MATCH_TYPES = {"EXACT_LEAF", "ALIGNMENT_TABLE", "MANUAL", "AUTO"}
PICKED_CHA_MATCH_TYPES = {
    "PARENT_EXACT",
    "PARENT_SYNONYM",
    "PARENT_SINGULAR",
    "SYNONYM_LEAF",
    "SINGULAR_LEAF",
    "HINDI_TRANSLATED",
}


def _norm(value: Any) -> str:
    text = str(value or "").strip().lower().replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", text)).strip()


def classify_alignment_status(
    alignment_status: Optional[str],
    match_type: Optional[str],
    hbd_label: Optional[str],
    cha_name: Optional[str],
    cha_id: Optional[int],
) -> str:
    """Classify provenance status as ``matched``, ``picked_cha``, or ``unmapped``."""
    if cha_id is None or str(alignment_status or "").strip().lower() == "unmapped":
        return "unmapped"

    mt_upper = str(match_type or "").strip().upper()
    if mt_upper in PICKED_CHA_MATCH_TYPES:
        return "picked_cha"

    if hbd_label and cha_name and _norm(hbd_label) != _norm(cha_name):
        return "picked_cha"

    if mt_upper in EXACT_MATCH_TYPES or str(alignment_status or "").strip().lower() == "matched":
        return "matched"

    return "matched"


def summarize_lineage_rows(
    crosswalk_rows: List[Dict[str, Any]],
    alignment_rows: Optional[List[Dict[str, Any]]] = None,
    synced_counts_by_cat: Optional[Dict[int, int]] = None,
) -> Dict[str, Any]:
    """Aggregate crosswalk + alignment rows into per-CHA-category provenance."""
    alignment_by_hbd: Dict[int, Dict[str, Any]] = {}
    for row in alignment_rows or []:
        hbd_id = row.get("hbd_product_category_id")
        if hbd_id is not None:
            alignment_by_hbd[int(hbd_id)] = row

    synced_map = {int(k): int(v) for k, v in (synced_counts_by_cat or {}).items() if k is not None}

    status_totals: Counter = Counter()
    match_type_totals: Counter = Counter()
    grouped: Dict[Any, Dict[str, Any]] = {}

    for row in crosswalk_rows:
        pcm_id = row.get("pcm_id")
        align = alignment_by_hbd.get(int(pcm_id)) if pcm_id is not None else None
        cha_id = row.get("cha_product_category_id") or (align.get("cha_product_category_id") if align else None)
        cha_name = row.get("cha_product_category_name") or row.get("ppc_name") or ""
        hbd_label = row.get("pcm_leaf_name") or ""
        match_type = row.get("match_type") or (align.get("match_type") if align else None) or "UNKNOWN"
        align_status_raw = align.get("alignment_status") if align else ("matched" if cha_id else "unmapped")

        provenance_status = classify_alignment_status(
            alignment_status=align_status_raw,
            match_type=match_type,
            hbd_label=hbd_label,
            cha_name=cha_name,
            cha_id=cha_id,
        )

        status_totals[provenance_status] += 1
        match_type_totals[str(match_type)] += 1

        source_tables = ["ref_cha.product_category_crosswalk"]
        if row.get("ppc_name"):
            source_tables.append("ref_cha.page_product_categories")
        if align:
            source_tables.append("public.hbd_cha_category_alignment")

        key = int(cha_id) if cha_id is not None else f"UNMAPPED:{pcm_id}"
        if key not in grouped:
            grouped[key] = {
                "cha_product_category_id": int(cha_id) if cha_id is not None else None,
                "cha_category_name": cha_name or None,
                "cha_parent_id": row.get("ppc_parent_id"),
                "cha_slug": row.get("ppc_slug"),
                "source_tables": sorted(set(source_tables)),
                "alignment_status": provenance_status,
                "match_types": set(),
                "hbd_categories_mapped": 0,
                "sample_hbd_labels": [],
                "synced_affiliate_count": synced_map.get(int(cha_id), 0) if cha_id is not None else 0,
            }

        entry = grouped[key]
        entry["source_tables"] = sorted(set(entry["source_tables"]) | set(source_tables))
        entry["match_types"].add(str(match_type))
        entry["hbd_categories_mapped"] += 1
        if provenance_status == "picked_cha" and entry["alignment_status"] == "matched":
            entry["alignment_status"] = "picked_cha"
        if hbd_label and len(entry["sample_hbd_labels"]) < 5 and hbd_label not in entry["sample_hbd_labels"]:
            entry["sample_hbd_labels"].append(hbd_label)

    categories = []
    for entry in grouped.values():
        entry["match_types"] = sorted(entry["match_types"])
        categories.append(entry)

    categories.sort(
        key=lambda x: (-x["synced_affiliate_count"], -x["hbd_categories_mapped"], str(x["cha_category_name"] or ""))
    )

    return {
        "total_hbd_categories": len(crosswalk_rows),
        "distinct_cha_categories_used": sum(1 for c in categories if c["cha_product_category_id"] is not None),
        "status_counts": dict(status_totals),
        "match_type_counts": dict(match_type_totals),
        "total_synced_affiliate_products": sum(synced_map.values()),
        "categories": categories,
    }


def _fetch_lineage_inputs(dash_conn) -> Dict[str, Any]:
    """Run read-only SELECTs against DASH_URL to gather crosswalk, alignment, and sync counts."""
    with dash_conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT
                pcc.pcm_id,
                pcc.marketplace_name,
                pcc.pcm_leaf_name,
                pcc.pcm_category_path,
                pcc.cha_product_category_id,
                pcc.cha_product_category_name,
                pcc.cha_root_category_id,
                pcc.cha_subcategory_id,
                pcc.confidence_score,
                pcc.match_type,
                ppc.name AS ppc_name,
                ppc.parent_id AS ppc_parent_id,
                ppc.slug AS ppc_slug
            FROM ref_cha.product_category_crosswalk pcc
            LEFT JOIN ref_cha.page_product_categories ppc
              ON ppc.id = pcc.cha_product_category_id
            ORDER BY pcc.pcm_id ASC
            """
        )
        crosswalk_rows = [dict(r) for r in cur.fetchall()]

        cur.execute(
            """
            SELECT
                hbd_product_category_id,
                cha_product_category_id,
                alignment_status,
                match_type,
                confidence_score,
                reviewed_by,
                notes
            FROM public.hbd_cha_category_alignment
            """
        )
        alignment_rows = [dict(r) for r in cur.fetchall()]

        cur.execute(
            """
            SELECT product_category_id, COUNT(*) AS cnt
            FROM gold_mart.synced_affiliate_products
            WHERE stage = 'SYNCED'
            GROUP BY product_category_id
            """
        )
        synced_counts = {int(r["product_category_id"]): int(r["cnt"]) for r in cur.fetchall()}

        cur.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM ref_cha.page_product_categories) AS ref_cha_page_product_categories,
                (SELECT COUNT(*) FROM ref_cha.pagecategories) AS ref_cha_pagecategories,
                (SELECT COUNT(*) FROM public.product_category_master) AS hbd_product_category_master,
                (SELECT COUNT(*) FROM ref_cha.product_category_crosswalk) AS ref_cha_crosswalk,
                (SELECT COUNT(*) FROM public.hbd_cha_category_alignment) AS hbd_cha_alignment,
                (SELECT COUNT(*) FROM gold_mart.synced_affiliate_products WHERE stage = 'SYNCED') AS synced_affiliate_products
            """
        )
        table_counts = dict(cur.fetchone() or {})

    return {
        "crosswalk_rows": crosswalk_rows,
        "alignment_rows": alignment_rows,
        "synced_counts": synced_counts,
        "table_counts": table_counts,
    }


def export_lineage_report(report: Dict[str, Any], export_dir: str) -> Dict[str, str]:
    """Write JSON and CSV lineage report artifacts to ``export_dir``."""
    out_dir = Path(export_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
    json_path = out_dir / f"cha_category_lineage_report_{ts}.json"
    csv_path = out_dir / f"cha_category_lineage_report_{ts}.csv"

    json_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    fieldnames = [
        "cha_product_category_id",
        "cha_category_name",
        "cha_parent_id",
        "cha_slug",
        "alignment_status",
        "match_types",
        "hbd_categories_mapped",
        "synced_affiliate_count",
        "source_tables",
        "sample_hbd_labels",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in report.get("categories", []):
            writer.writerow(
                {
                    "cha_product_category_id": row.get("cha_product_category_id"),
                    "cha_category_name": row.get("cha_category_name"),
                    "cha_parent_id": row.get("cha_parent_id"),
                    "cha_slug": row.get("cha_slug"),
                    "alignment_status": row.get("alignment_status"),
                    "match_types": "|".join(row.get("match_types") or []),
                    "hbd_categories_mapped": row.get("hbd_categories_mapped"),
                    "synced_affiliate_count": row.get("synced_affiliate_count"),
                    "source_tables": "|".join(row.get("source_tables") or []),
                    "sample_hbd_labels": " | ".join(row.get("sample_hbd_labels") or []),
                }
            )

    return {"json_path": str(json_path), "csv_path": str(csv_path)}


def build_category_lineage_report(
    dash_conn=None,
    export_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate the read-only CHA Category Source & Mapping Provenance Report."""
    own_conn = dash_conn is None
    conn = dash_conn or _get_dash_conn()
    try:
        inputs = _fetch_lineage_inputs(conn)
    finally:
        if own_conn:
            conn.close()

    summary = summarize_lineage_rows(
        crosswalk_rows=inputs["crosswalk_rows"],
        alignment_rows=inputs["alignment_rows"],
        synced_counts_by_cat=inputs["synced_counts"],
    )

    report = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "read_only": True,
        "storage_locations": {
            "cha_source_product_categories": "CHA_URL.public.page_product_categories (mirrored to DASH_URL.ref_cha.page_product_categories)",
            "cha_source_page_categories": "CHA_URL.public.pagecategories (mirrored to DASH_URL.ref_cha.pagecategories)",
            "hbd_master_categories": "DASH_URL.public.product_category_master",
            "active_affiliate_crosswalk": "DASH_URL.ref_cha.product_category_crosswalk (joined by affiliate_cha_sync on pcm_id)",
            "alignment_review_table": "DASH_URL.public.hbd_cha_category_alignment (+ hbd_cha_category_alignment_history)",
            "synced_affiliate_ledger": "DASH_URL.gold_mart.synced_affiliate_products & CHA_URL.public.affiliate_products",
        },
        "table_counts": inputs["table_counts"],
        **summary,
    }

    if export_dir:
        report["exports"] = export_lineage_report(report, export_dir)

    return report
